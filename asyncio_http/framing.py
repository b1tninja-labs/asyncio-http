"""status line, header fields, content-length and chunked bodies (RFC 9112).

Message framing for the client: lines, and the three ways a body is delimited.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable
from urllib.parse import SplitResult, quote

__all__ = [
    "MAX_HEAD",
    "MAX_HEADERS",
    "MAX_LINE",
    "ClientError",
    "ClientResponseError",
    "HTTPError",
    "ServerDisconnectedError",
    "check_field",
    "content_length",
    "decode_field",
    "host_and_authority",
    "is_chunked",
    "parse_chunk_size",
    "quote_target",
    "read_body",
    "read_head",
    "read_line",
    "read_trailers",
]

# aiohttp's bounds for a line or field and for the number of fields, and a bound on the section as a whole.
MAX_LINE = 8190
MAX_HEADERS = 128
MAX_HEAD = 65536


class ClientError(Exception):
    """Base of every error this library raises itself (the name aiohttp uses for its own)."""


class HTTPError(ClientError):
    """A malformed or unacceptable response."""


class ServerDisconnectedError(HTTPError):
    """The connection ended before a single byte of the response (aiohttp's name for it)."""


class ClientResponseError(HTTPError):
    """A response whose status the caller refused, raised by ``raise_for_status``."""

    def __init__(self, status: int, message: str = "", url: str = "") -> None:
        super().__init__(f"{status} {message}".strip() + (f", url={url!r}" if url else ""))
        self.status = status
        self.message = message
        self.url = url


_TOKEN = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")  # RFC 9110 5.6.2


def check_field(name: str, value: str) -> None:
    """Refuse an outgoing field that could change the message's framing, or cannot be sent (RFC 9110 5.5).

    The error names the field and never quotes its value, which is often a credential.
    """
    if not _TOKEN.fullmatch(name):
        raise ValueError(f"invalid header or method name: {name!r}")
    if any(c in value for c in "\r\n\0"):
        raise ValueError(f"CR, LF or NUL in the value of {name!r}")
    # Checked here because a failed ``encode`` raises an error that carries the whole request.
    if any(ord(c) > 0xFF for c in value):
        raise ValueError(f"a character outside ISO-8859-1 in the value of {name!r}")


# IDNA 2008 keeps these four; the IDNA 2003 codec in the standard library maps or drops them.
_DEVIATIONS = "\u00df\u03c2\u200c\u200d"


def host_and_authority(parts: SplitResult) -> tuple[str, str]:
    """The host to connect to and the ``Host`` value for a URL with a host, userinfo left out.

    A non-ASCII name is IDNA-encoded before lookup (RFC 3986 section 3.2.2).
    """
    host = parts.hostname or ""
    if host.isascii():
        return host, parts.netloc.rsplit("@", 1)[-1]
    refused = HTTPError(
        f"cannot encode the internationalized host name {host!r}; give its xn-- form"
    )
    if any(c in host for c in _DEVIATIONS):
        raise refused
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        raise refused from None
    return host, host if parts.port is None else f"{host}:{parts.port}"


def quote_target(path: str, query: str) -> str:
    """The origin-form request target, with spaces and control characters percent-encoded."""
    target = quote(path or "/", safe="/%:@!$&'()*+,;=~-._", errors="surrogateescape")
    if not query:
        return target
    safe = "/%:@!$&'()*+,;=?~-._[]"
    return f"{target}?{quote(query, safe=safe, errors='surrogateescape')}"


def decode_field(name: str, value: bytes) -> str:
    """A received field value as text: ISO-8859-1 (RFC 9110 5.5), except ``Location``.

    Servers send raw UTF-8 there. Reading it as such, and keeping any other octet as a surrogate escape,
    lets :func:`quote_target` send back exactly the octets that arrived.
    """
    if name.lower() == "location":
        return value.decode("utf-8", "surrogateescape")
    return value.decode("latin-1")


def parse_chunk_size(line: bytes) -> int:
    """``chunk-size = 1*HEXDIG`` (RFC 9112 7.1): no sign, no ``0x``."""
    size = line.split(b";")[0].strip(b" \t")
    if not re.fullmatch(rb"[0-9A-Fa-f]+", size):
        raise HTTPError("bad chunk size")
    return int(size, 16)


def is_chunked(codings: list[str]) -> bool:
    """Whether the final transfer coding is exactly ``chunked``."""
    return codings[-1].split(",")[-1].strip().lower() == "chunked"


def content_length(values: Iterable[str]) -> int | None:
    """The one Content-Length the fields agree on, or ``None`` when there is none."""
    lengths = {v.strip() for raw in values for v in raw.split(",")}
    if not lengths:
        return None
    if len(lengths) > 1:
        raise HTTPError("conflicting content-length")
    value = lengths.pop()
    if not re.fullmatch(r"[0-9]+", value):
        raise HTTPError("bad content-length")
    return int(value)


async def _terminated(reader: asyncio.StreamReader, *, first: bool = False) -> bytes:
    try:
        return await reader.readuntil(b"\n")
    except asyncio.LimitOverrunError as exc:
        raise HTTPError("line too long") from exc
    except asyncio.IncompleteReadError as exc:
        if first and not exc.partial:
            raise ServerDisconnectedError("connection closed before any response") from exc
        raise HTTPError("connection closed mid-message") from exc


def _checked(line: bytes) -> bytes:
    if len(line) > MAX_LINE:
        raise HTTPError("line too long")
    if any(c in line for c in (b"\r", b"\n", b"\0")):
        raise HTTPError("bare CR, LF or NUL in a line")
    return line


async def read_line(reader: asyncio.StreamReader) -> bytes:
    """One line of the chunked coding, which ends in CRLF and nothing else (RFC 9112 7.1)."""
    raw = await _terminated(reader)
    if not raw.endswith(b"\r\n"):
        raise HTTPError("bare CR, LF or NUL in a line")
    return _checked(raw[:-2])


async def read_head(reader: asyncio.StreamReader) -> tuple[bytes, list[tuple[bytes, bytes]], bool]:
    """A response's status line and fields, and whether any of those lines ended in a bare LF.

    A single LF ends a line here (RFC 9112 2.2 allows it), and an obs-fold is replaced by a space
    (RFC 9112 5.2 requires it of a user agent). Raises :class:`ServerDisconnectedError` if the
    connection ends before the first byte.
    """
    bare_lf = False
    size = 0

    async def line(*, first: bool = False) -> bytes:
        nonlocal bare_lf, size
        raw = await _terminated(reader, first=first)
        size += len(raw)
        if size > MAX_HEAD:
            raise HTTPError("header section too large")
        if raw.endswith(b"\r\n"):
            return _checked(raw[:-2])
        bare_lf = True
        return _checked(raw[:-1])

    status_line = await line(first=True)
    fields: list[tuple[bytes, bytes]] = []
    while text := await line():
        if text.startswith((b" ", b"\t")):
            # Before the first field this is not a fold, and RFC 9112 2.2 lets us reject it.
            if not fields:
                raise HTTPError("whitespace before the first header field")
            name, value = fields[-1]
            value = (value + b" " + text.strip()).strip()
            if len(name) + len(value) > MAX_LINE:
                raise HTTPError("header field too long")
            fields[-1] = (name, value)
            continue
        if len(fields) >= MAX_HEADERS:
            raise HTTPError("too many header fields")
        name, sep, value = text.partition(b":")
        if not sep or not name or name != name.strip():
            raise HTTPError("bad header field")
        fields.append((name, value.strip()))
    return status_line, fields, bare_lf


async def read_trailers(reader: asyncio.StreamReader) -> None:
    """Consume the trailer section and the empty line that ends a chunked body (RFC 9112 7.1.2)."""
    count = size = 0
    while line := await read_line(reader):
        count += 1
        size += len(line)
        if count > MAX_HEADERS:
            raise HTTPError("too many trailer fields")
        if size > MAX_HEAD:
            raise HTTPError("trailer section too large")


async def read_body(reader: asyncio.StreamReader, headers: list[tuple[str, str]]) -> bytes:
    """Read one message body as framed by RFC 9112: chunked, Content-Length, or until close."""
    te = [v.lower() for k, v in headers if k.lower() == "transfer-encoding"]
    if te:
        if not is_chunked(te):
            raise HTTPError("unsupported transfer coding")
        out = bytearray()
        while True:
            size = parse_chunk_size(await read_line(reader))
            if size == 0:
                await read_trailers(reader)
                return bytes(out)
            try:
                out += await reader.readexactly(size)
            except asyncio.IncompleteReadError as exc:
                raise HTTPError("truncated chunk") from exc
            if await read_line(reader):
                raise HTTPError("chunk not followed by CRLF")
    length = content_length(v for k, v in headers if k.lower() == "content-length")
    if length is not None:
        try:
            return await reader.readexactly(length)
        except asyncio.IncompleteReadError as exc:
            raise HTTPError("truncated body") from exc
    return await reader.read()  # delimited by close
