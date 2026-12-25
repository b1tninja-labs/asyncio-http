"""request, redirects, deadline (RFC 9110).

A minimal HTTP/1.1 client over asyncio streams, plain http and https, one request per connection.
"""

from __future__ import annotations

import asyncio
import contextlib
import ssl
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from .framing import (
    MAX_HEADERS,
    HTTPError,
    check_field,
    decode_field,
    host_and_authority,
    quote_target,
    read_body,
    read_line,
)

__all__ = ["HTTPError", "Response", "request"]


@dataclass(slots=True)
class Response:
    status: int
    reason: str
    headers: list[tuple[str, str]]
    body: bytes

    def header(self, name: str) -> str | None:
        lowered = name.lower()
        values = [v for k, v in self.headers if k.lower() == lowered]
        if not values:
            return None
        # Location is not a list, so a second one is not part of the first (RFC 9110 10.2.2).
        return values[0] if lowered == "location" else ", ".join(values)


async def _once(
    method: str,
    url: str,
    headers: dict[str, str],
    body: bytes,
    ssl_context: ssl.SSLContext | None,
) -> Response:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise HTTPError(f"unsupported url: {url}")
    tls = parts.scheme == "https"
    port = parts.port or (443 if tls else 80)
    ctx = (ssl_context or ssl.create_default_context()) if tls else None
    host, authority = host_and_authority(parts)
    reader, writer = await asyncio.open_connection(
        host, port, ssl=ctx, server_hostname=(host.rstrip(".") or host) if tls else None
    )
    try:
        target = quote_target(parts.path, parts.query)
        fields = {"Host": authority, "Connection": "close", **headers}
        if body or method in ("POST", "PUT", "PATCH"):
            fields["Content-Length"] = str(len(body))
        check_field(method, "")
        for field, content in fields.items():
            check_field(field, content)
        head = f"{method} {target} HTTP/1.1\r\n" + "".join(
            f"{k}: {v}\r\n" for k, v in fields.items()
        )
        writer.write(head.encode("latin-1") + b"\r\n" + body)
        await writer.drain()
        while True:
            status_line = (await read_line(reader)).split(b" ", 2)
            if len(status_line) < 2 or not status_line[0].startswith(b"HTTP/1."):
                raise HTTPError("bad status line")
            try:
                status = int(status_line[1])
            except ValueError as exc:
                raise HTTPError("bad status code") from exc
            reason = status_line[2].decode("latin-1") if len(status_line) > 2 else ""
            hdrs: list[tuple[str, str]] = []
            while line := await read_line(reader):
                if len(hdrs) >= MAX_HEADERS:
                    raise HTTPError("too many header fields")
                name, sep, value = line.partition(b":")
                if not sep or not name or name != name.strip():
                    raise HTTPError("bad header field")
                field = name.decode("latin-1")
                hdrs.append((field, decode_field(field, value.strip())))
            if 100 <= status < 200 and status != 101:
                continue  # interim response
            break
        if method == "HEAD" or status in (204, 304) or status == 101:
            return Response(status, reason, hdrs, b"")
        return Response(status, reason, hdrs, await read_body(reader, hdrs))
    finally:
        writer.close()
        with contextlib.suppress(ConnectionError, ssl.SSLError):
            await writer.wait_closed()


async def request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
    timeout: float | None = 30.0,
    max_redirects: int = 5,
    ssl_context: ssl.SSLContext | None = None,
) -> Response:
    """Send one request (RFC 9110), following redirects, within ``timeout`` seconds in total.

    A ``timeout`` of ``0`` or ``None`` means no limit.
    """

    async def run() -> Response:
        m, u, b = method.upper(), url, body
        sent = dict(headers or {})
        for _ in range(max_redirects + 1):
            resp = await _once(m, u, sent, b, ssl_context)
            location = resp.header("location")
            if resp.status in (301, 302, 303, 307, 308) and location:
                previous, u = urlsplit(u), urljoin(u, location)
                after = urlsplit(u)
                if (previous.scheme, previous.netloc) != (after.scheme, after.netloc):
                    # Credentials belong to the origin they were given for.
                    secret = ("authorization", "cookie", "proxy-authorization")
                    sent = {k: v for k, v in sent.items() if k.lower() not in secret}
                if resp.status == 303 or (resp.status in (301, 302) and m == "POST"):
                    m, b = ("GET" if m != "HEAD" else "HEAD"), b""
                continue
            return resp
        raise HTTPError("too many redirects")

    async with asyncio.timeout(timeout or None):
        return await run()
