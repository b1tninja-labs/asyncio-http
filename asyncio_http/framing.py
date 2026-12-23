"""status line, header fields, content-length and chunked bodies (RFC 9112).

Message framing for the client: lines, and the three ways a body is delimited.
"""

from __future__ import annotations

import asyncio

__all__ = [
    "MAX_HEADERS",
    "MAX_LINE",
    "ClientError",
    "ClientResponseError",
    "HTTPError",
    "read_body",
    "read_line",
]

MAX_LINE = 65536
MAX_HEADERS = 256


class ClientError(Exception):
    """Base of every error this library raises itself (the name aiohttp uses for its own)."""


class HTTPError(ClientError):
    """A malformed or unacceptable response."""


class ClientResponseError(HTTPError):
    """A response whose status the caller refused, raised by ``raise_for_status``."""

    def __init__(self, status: int, message: str = "", url: str = "") -> None:
        super().__init__(f"{status} {message}".strip() + (f", url={url!r}" if url else ""))
        self.status = status
        self.message = message
        self.url = url


async def read_line(reader: asyncio.StreamReader) -> bytes:
    try:
        line = await reader.readuntil(b"\r\n")
    except asyncio.LimitOverrunError as exc:
        raise HTTPError("line too long") from exc
    except asyncio.IncompleteReadError as exc:
        raise HTTPError("connection closed mid-message") from exc
    if len(line) > MAX_LINE:
        raise HTTPError("line too long")
    return line[:-2]


async def read_body(reader: asyncio.StreamReader, headers: list[tuple[str, str]]) -> bytes:
    """Read one message body as framed by RFC 9112: chunked, Content-Length, or until close."""
    te = [v.lower() for k, v in headers if k.lower() == "transfer-encoding"]
    cl = {v.strip() for k, v in headers if k.lower() == "content-length"}
    if te:
        if "chunked" not in te[-1].split(",")[-1]:
            raise HTTPError("unsupported transfer coding")
        out = bytearray()
        while True:
            size_line = (await read_line(reader)).split(b";")[0].strip()
            try:
                size = int(size_line, 16)
            except ValueError as exc:
                raise HTTPError("bad chunk size") from exc
            if size == 0:
                while await read_line(reader):  # trailer section
                    pass
                return bytes(out)
            try:
                out += await reader.readexactly(size)
            except asyncio.IncompleteReadError as exc:
                raise HTTPError("truncated chunk") from exc
            if await read_line(reader):
                raise HTTPError("chunk not followed by CRLF")
    if len(cl) > 1:
        raise HTTPError("conflicting content-length")
    if cl:
        value = cl.pop()
        if not value.isdigit():
            raise HTTPError("bad content-length")
        try:
            return await reader.readexactly(int(value))
        except asyncio.IncompleteReadError as exc:
            raise HTTPError("truncated body") from exc
    return await reader.read()  # delimited by close
