"""Session: persistent connections and streamed response bodies (RFC 9112 sections 6, 7 and 9).

``client.request`` buffers a whole body and opens a connection per call. A :class:`Session` keeps idle
connections for reuse, hands the caller the response as soon as the header section is read, and lets the
caller read the body in pieces, which is what a multi-hundred-megabyte download needs. A connection goes
back to the pool only when its body was read to the end and neither side asked to close it.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json as jsonlib
import ssl
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from types import TracebackType
from typing import Any
from urllib.parse import unquote, urlencode, urlsplit

from .framing import (
    MAX_HEADERS,
    MAX_LINE,
    ClientResponseError,
    HTTPError,
    ServerDisconnectedError,
    check_field,
    content_length,
    decode_field,
    host_and_authority,
    is_chunked,
    parse_chunk_size,
    quote_target,
)

__all__ = ["BodyStream", "ClientTimeout", "Headers", "Session", "StreamResponse"]

_IDEMPOTENT = frozenset({"GET", "HEAD", "PUT", "DELETE", "OPTIONS", "TRACE"})
_BODYLESS_STATUS = frozenset({204, 304})
_STEP = 64 * 1024
_USER_AGENT = "asyncio-http/0.1"
_MAX_IDLE_SECONDS = 15.0


def _buffered(reader: asyncio.StreamReader) -> bytes:
    # StreamReader has no public way to ask what it already holds, and pooling must know.
    return bytes(getattr(reader, "_buffer", b""))


class Headers(Mapping[str, str]):
    """Response header fields: case-insensitive lookup, repeated fields joined with ``", "`` (RFC 9110 5.3).

    ``Location`` is the exception: it is not a list, so the first one is the value (RFC 9110 10.2.2).
    """

    def __init__(self, pairs: list[tuple[str, str]]) -> None:
        self._pairs = list(pairs)

    def __getitem__(self, key: str) -> str:
        lowered = key.lower()
        values = [v for k, v in self._pairs if k.lower() == lowered]
        if not values:
            raise KeyError(key)
        return values[0] if lowered == "location" else ", ".join(values)

    def __iter__(self) -> Iterator[str]:
        seen: set[str] = set()
        for name, _ in self._pairs:
            if name.lower() not in seen:
                seen.add(name.lower())
                yield name

    def __len__(self) -> int:
        return len({k.lower() for k, _ in self._pairs})

    def getall(self, key: str) -> list[str]:
        """Every value of a field, in the order received."""
        lowered = key.lower()
        return [v for k, v in self._pairs if k.lower() == lowered]

    def raw(self) -> list[tuple[str, str]]:
        """The fields as received, repeats and case intact."""
        return list(self._pairs)


@dataclass(frozen=True)
class ClientTimeout:
    """aiohttp's name for the three bounds: ``total`` for the whole request, ``sock_read`` for each wait,
    ``sock_connect`` for opening a connection."""

    total: float | None = None
    sock_read: float | None = None
    sock_connect: float | None = None


@dataclass(eq=False)
class _Conn:
    key: tuple[str, str, int]
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    reused: bool = False
    idle_since: float = 0.0

    def usable(self) -> bool:
        # Bytes nobody asked for must never be read as the next response (RFC 9112 6.3).
        return not (self.reader.at_eof() or self.writer.is_closing() or _buffered(self.reader))

    async def close(self) -> None:
        self.writer.close()
        with contextlib.suppress(OSError, ssl.SSLError):
            await self.writer.wait_closed()


class _NoResponseError(Exception):
    """The peer closed a connection before sending a single byte of a response."""


async def _line(reader: asyncio.StreamReader, *, first: bool = False) -> bytes:
    try:
        line = await reader.readuntil(b"\r\n")
    except asyncio.LimitOverrunError as exc:
        raise HTTPError("line too long") from exc
    except asyncio.IncompleteReadError as exc:
        if first and not exc.partial:
            raise _NoResponseError from exc
        raise HTTPError("connection closed mid-message") from exc
    if len(line) > MAX_LINE:
        raise HTTPError("line too long")
    if any(c in line[:-2] for c in (b"\r", b"\n", b"\0")):
        raise HTTPError("bare CR, LF or NUL in a line")
    return line[:-2]


class BodyStream:
    """A response body, read as it arrives. ``read``, ``readany`` and ``readexactly`` return ``b""`` or raise
    :class:`asyncio.IncompleteReadError` at the end, as :class:`asyncio.StreamReader` does."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        mode: str,
        length: int,
        read_timeout: float | None,
        on_done: Callable[[bool], None],
    ) -> None:
        self._reader = reader
        self._mode = mode  # "empty", "length", "chunked" or "close"
        self._remaining = length
        self._chunk_left = 0
        self._read_timeout = read_timeout
        self._on_done = on_done
        self._eof = mode == "empty"
        self._reusable = mode != "close"
        if self._eof:
            on_done(True)

    def at_eof(self) -> bool:
        return self._eof

    def _finish(self, reusable: bool) -> None:
        if not self._eof:
            self._eof = True
            self._on_done(reusable)

    async def _next(self, limit: int) -> bytes:
        if self._eof or limit <= 0:
            return b""
        async with asyncio.timeout(self._read_timeout):
            return await self._piece(limit)

    async def _piece(self, limit: int) -> bytes:
        reader = self._reader
        if self._mode == "length":
            data = await reader.read(min(limit, self._remaining))
            if not data:
                raise HTTPError("truncated body")
            self._remaining -= len(data)
            if self._remaining == 0:
                self._finish(True)
            return data
        if self._mode == "close":
            data = await reader.read(limit)
            if not data:
                self._finish(False)
            return data
        # chunked
        if self._chunk_left == 0:
            size = parse_chunk_size(await _line(reader))
            if size == 0:
                while await _line(reader):  # trailer section
                    pass
                self._finish(True)
                return b""
            self._chunk_left = size
        data = await reader.read(min(limit, self._chunk_left))
        if not data:
            raise HTTPError("truncated chunk")
        self._chunk_left -= len(data)
        if self._chunk_left == 0:
            if await _line(reader):
                raise HTTPError("chunk not followed by CRLF")
            # A caller that reads exactly its data never asks for the last chunk; take it if it is here.
            if _buffered(reader).startswith(b"0\r\n\r\n"):
                await reader.readexactly(5)
                self._finish(True)
        return data

    async def _settle(self) -> None:
        """Consume a last chunk still in flight, so that the connection can be pooled."""
        if self._eof or self._mode != "chunked" or self._chunk_left:
            return
        with contextlib.suppress(TimeoutError, HTTPError, OSError):
            async with asyncio.timeout(0.1):
                await self._piece(1)

    async def readany(self) -> bytes:
        """Whatever the next read yields, up to 64 KiB; ``b""`` at the end of the body."""
        return await self._next(_STEP)

    async def read(self, n: int = -1) -> bytes:
        """Up to ``n`` bytes (at least one unless the body is over), or the rest of the body for ``-1``."""
        if n >= 0:
            return await self._next(n)
        parts = bytearray()
        while chunk := await self._next(_STEP):
            parts += chunk
        return bytes(parts)

    async def readexactly(self, n: int) -> bytes:
        parts = bytearray()
        while len(parts) < n:
            chunk = await self._next(n - len(parts))
            if not chunk:
                raise asyncio.IncompleteReadError(bytes(parts), n)
            parts += chunk
        return bytes(parts)


class StreamResponse:
    """The status line and header section of a response, and its body as a :class:`BodyStream`."""

    def __init__(
        self,
        status: int,
        reason: str,
        headers: Headers,
        url: str,
        content: BodyStream,
        conn: _Conn,
    ) -> None:
        self.status = status
        self.reason = reason
        self.headers = headers
        self.url = url
        self.content = content
        self._conn = conn

    @property
    def ok(self) -> bool:
        return self.status < 400

    async def read(self) -> bytes:
        """The whole body."""
        return await self.content.read()

    async def text(self, encoding: str | None = None, errors: str = "strict") -> str:
        """The whole body decoded; the charset of ``Content-Type`` unless ``encoding`` is given, else UTF-8."""
        if encoding is None:
            ctype = self.headers.get("content-type", "")
            encoding = "utf-8"
            for part in ctype.split(";")[1:]:
                name, _, value = part.partition("=")
                if name.strip().lower() == "charset" and value.strip():
                    encoding = value.strip().strip('"')
        return (await self.read()).decode(encoding, errors)

    async def json(self) -> object:
        """The whole body parsed as JSON."""
        return jsonlib.loads(await self.text())

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise ClientResponseError(self.status, self.reason, self.url)

    def release(self) -> None:
        """Give the connection up now: pooled if the body was read to the end, closed if not."""
        if not self.content.at_eof():
            self._conn.writer.close()

    close = release


class Session:
    """Connections kept alive across requests (RFC 9112 section 9.3), and streamed responses.

    ``async with Session() as s:`` then ``async with s.request("GET", url) as resp:``. The response is valid
    inside the block; leaving it with the body unread closes that connection instead of pooling it.
    ``timeout`` bounds the whole request, body included; ``read_timeout`` bounds each wait for the peer.
    Redirects are not followed and bodies are not decompressed: the caller decides both.
    """

    def __init__(
        self,
        *,
        ssl_context: ssl.SSLContext | None = None,
        max_idle_per_host: int = 4,
        connect_timeout: float | None = None,
    ) -> None:
        self._ssl = ssl_context
        self._max_idle = max_idle_per_host
        self._connect_timeout = connect_timeout
        self._idle: dict[tuple[str, str, int], list[_Conn]] = {}
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    async def __aenter__(self) -> Session:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def close(self) -> None:
        """Close every idle connection; later requests raise."""
        self._closed = True
        idle, self._idle = self._idle, {}
        for conns in idle.values():
            for conn in conns:
                await conn.close()

    def _ssl_context(self) -> ssl.SSLContext:
        if self._ssl is None:
            self._ssl = ssl.create_default_context()
        return self._ssl

    async def _connect(self, key: tuple[str, str, int], timeout: float | None) -> _Conn:
        scheme, host, port = key
        tls = scheme == "https"
        limit = self._connect_timeout if timeout is None else timeout
        async with asyncio.timeout(limit or None):
            reader, writer = await asyncio.open_connection(
                host,
                port,
                ssl=self._ssl_context() if tls else None,
                # A certificate names no trailing dot. Never "", which would check no name at all.
                server_hostname=(host.rstrip(".") or host) if tls else None,
                happy_eyeballs_delay=0.25,
            )
        return _Conn(key, reader, writer)

    async def _acquire(
        self, key: tuple[str, str, int], *, fresh: bool, connect_timeout: float | None
    ) -> _Conn:
        pool = self._idle.get(key, [])
        if pool and not fresh:
            # Let the loop deliver a close that arrived while the caller was busy.
            await asyncio.sleep(0.001)
        while pool and not fresh:
            conn = pool.pop()
            age = asyncio.get_running_loop().time() - conn.idle_since
            if age < _MAX_IDLE_SECONDS and conn.usable():
                conn.reused = True
                return conn
            await conn.close()
        return await self._connect(key, connect_timeout)

    def _release(self, conn: _Conn, reusable: bool) -> None:
        pool = self._idle.setdefault(conn.key, [])
        if reusable and not self._closed and conn.usable() and len(pool) < self._max_idle:
            conn.reused = False
            conn.idle_since = asyncio.get_running_loop().time()
            pool.append(conn)
        else:
            conn.writer.close()

    @asynccontextmanager
    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, str] | None = None,
        data: bytes | str | None = None,
        json: object = None,
        timeout: float | ClientTimeout | None = None,
        read_timeout: float | None = None,
    ) -> AsyncIterator[StreamResponse]:
        """Send one request and yield the response once its header section has arrived.

        ``data`` is ``bytes`` or ``str`` (sent as UTF-8); ``json`` is serialised and sent with
        ``Content-Type: application/json``. ``timeout`` is seconds or a :class:`ClientTimeout`; a bound of ``0`` means no limit.
        """
        if self._closed:
            raise RuntimeError("the session is closed")
        headers = dict(headers or {})
        if json is not None:
            if data is not None:
                raise ValueError("pass data or json, not both")
            data = jsonlib.dumps(json).encode()
            if "content-type" not in {k.lower() for k in headers}:
                headers["Content-Type"] = "application/json"
        elif isinstance(data, str):
            data = data.encode()
        connect_timeout = None
        if isinstance(timeout, ClientTimeout):
            connect_timeout = timeout.sock_connect
            read_timeout = timeout.sock_read if read_timeout is None else read_timeout
            timeout = timeout.total
        read_timeout = read_timeout or None  # 0 is "no limit", as it is in aiohttp
        async with asyncio.timeout(timeout or None):
            resp = await self._send(
                method.upper(), url, headers, params, data, read_timeout, connect_timeout
            )
            try:
                yield resp
                await resp.content._settle()
            finally:
                resp.release()

    def get(self, url: str, **kwargs: Any) -> AbstractAsyncContextManager[StreamResponse]:
        return self.request("GET", url, **kwargs)

    def head(self, url: str, **kwargs: Any) -> AbstractAsyncContextManager[StreamResponse]:
        return self.request("HEAD", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> AbstractAsyncContextManager[StreamResponse]:
        return self.request("POST", url, **kwargs)

    def put(self, url: str, **kwargs: Any) -> AbstractAsyncContextManager[StreamResponse]:
        return self.request("PUT", url, **kwargs)

    def patch(self, url: str, **kwargs: Any) -> AbstractAsyncContextManager[StreamResponse]:
        return self.request("PATCH", url, **kwargs)

    def delete(self, url: str, **kwargs: Any) -> AbstractAsyncContextManager[StreamResponse]:
        return self.request("DELETE", url, **kwargs)

    def options(self, url: str, **kwargs: Any) -> AbstractAsyncContextManager[StreamResponse]:
        return self.request("OPTIONS", url, **kwargs)

    async def _send(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        params: Mapping[str, str] | None,
        data: bytes | None,
        read_timeout: float | None,
        connect_timeout: float | None,
    ) -> StreamResponse:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            shown = url.replace(parts.netloc, parts.netloc.rsplit("@", 1)[-1])
            raise HTTPError(f"unsupported url: {shown}")
        query = parts.query
        if params:
            extra = urlencode(params)
            query = f"{query}&{extra}" if query else extra
        target = quote_target(parts.path, query)
        host, authority = host_and_authority(parts)
        full_url = f"{parts.scheme}://{authority}{target}"
        port = parts.port or (443 if parts.scheme == "https" else 80)
        key = (parts.scheme, host, port)

        fields: dict[str, str] = {
            "Host": authority,
            "Accept": "*/*",
            "User-Agent": _USER_AGENT,
        }
        lowered = {k.lower() for k in headers}
        if "transfer-encoding" in lowered:
            raise ValueError("Transfer-Encoding is not supported on requests")
        if parts.username is not None and "authorization" not in lowered:
            pair = f"{unquote(parts.username)}:{unquote(parts.password or '')}"
            fields["Authorization"] = "Basic " + base64.b64encode(
                pair.encode(errors="surrogatepass")
            ).decode("ascii")
        if data is not None and "content-type" not in lowered:
            fields["Content-Type"] = "application/octet-stream"
        # Field names are case-insensitive: a caller's field replaces the default however it is spelled.
        fields = {k: v for k, v in fields.items() if k.lower() not in lowered}
        fields.update((k, v) for k, v in headers.items() if k.lower() != "content-length")
        body = data or b""
        if data is not None or method in ("POST", "PUT", "PATCH"):
            fields["Content-Length"] = str(len(body))
        check_field(method, "")
        for name, value in fields.items():
            check_field(name, value)
        head = f"{method} {target} HTTP/1.1\r\n" + "".join(
            f"{k}: {v}\r\n" for k, v in fields.items()
        )
        wire = head.encode("latin-1") + b"\r\n" + body
        request_closes = any(
            k.lower() == "connection" and "close" in v.lower() for k, v in fields.items()
        )

        attempt = 0
        while True:
            conn = await self._acquire(key, fresh=attempt > 0, connect_timeout=connect_timeout)
            try:
                return await self._exchange(
                    conn, method, full_url, wire, request_closes, read_timeout
                )
            except (_NoResponseError, ConnectionError, ssl.SSLError) as exc:
                conn.writer.close()
                if conn.reused and method in _IDEMPOTENT and attempt == 0:
                    attempt += 1  # a pooled connection the server had already closed
                    continue
                if isinstance(exc, _NoResponseError):
                    raise ServerDisconnectedError("connection closed before any response") from exc
                raise
            except BaseException:
                conn.writer.close()
                raise

    async def _exchange(
        self,
        conn: _Conn,
        method: str,
        url: str,
        wire: bytes,
        request_closes: bool,
        read_timeout: float | None,
    ) -> StreamResponse:
        reader = conn.reader
        conn.writer.write(wire)
        await conn.writer.drain()
        async with asyncio.timeout(read_timeout):
            while True:
                status_line = (await _line(reader, first=True)).split(b" ", 2)
                if len(status_line) < 2 or not status_line[0].startswith(b"HTTP/1."):
                    raise HTTPError("bad status line")
                try:
                    status = int(status_line[1])
                except ValueError as exc:
                    raise HTTPError("bad status code") from exc
                version = status_line[0].decode("latin-1")
                reason = status_line[2].decode("latin-1") if len(status_line) > 2 else ""
                pairs: list[tuple[str, str]] = []
                while line := await _line(reader):
                    if len(pairs) >= MAX_HEADERS:
                        raise HTTPError("too many header fields")
                    name, sep, value = line.partition(b":")
                    if not sep or not name or name != name.strip():
                        raise HTTPError("bad header field")
                    field = name.decode("latin-1")
                    pairs.append((field, decode_field(field, value.strip())))
                if 100 <= status < 200 and status != 101:
                    continue  # interim response
                break
        headers = Headers(pairs)
        tokens = {t.strip().lower() for v in headers.getall("connection") for t in v.split(",")}
        keep_alive = (
            not request_closes
            and "close" not in tokens
            and (version != "HTTP/1.0" or "keep-alive" in tokens)
        )
        mode, length = self._framing(method, status, headers)
        # RFC 9112 6.3: both framing fields is an error; 101 leaves HTTP.
        if (
            mode == "close"
            or status == 101
            or ("transfer-encoding" in headers and "content-length" in headers)
        ):
            keep_alive = False

        def done(reusable: bool) -> None:
            self._release(conn, reusable and keep_alive)

        body = BodyStream(reader, mode, length, read_timeout, done)
        return StreamResponse(status, reason, headers, url, body, conn)

    @staticmethod
    def _framing(method: str, status: int, headers: Headers) -> tuple[str, int]:
        if method == "HEAD" or status in _BODYLESS_STATUS or status == 101:
            return "empty", 0
        te = [v.lower() for v in headers.getall("transfer-encoding")]
        if te:
            if not is_chunked(te):
                raise HTTPError("unsupported transfer coding")
            return "chunked", 0
        length = content_length(headers.getall("content-length"))
        if length is None:
            return "close", 0
        return ("length", length) if length else ("empty", 0)
