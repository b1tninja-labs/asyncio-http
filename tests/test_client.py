from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import pytest

from asyncio_http.client import request
from asyncio_http.framing import HTTPError

Handler = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


async def serve(handler: Handler) -> tuple[asyncio.Server, str]:
    async def closing(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        # Server.wait_closed() on 3.12 waits for every connection, so a handler must not leave one open.
        try:
            await handler(r, w)
        finally:
            w.close()

    server = await asyncio.start_server(closing, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, f"http://127.0.0.1:{port}"


async def drain_head(reader: asyncio.StreamReader) -> bytes:
    return await reader.readuntil(b"\r\n\r\n")


async def test_content_length() -> None:
    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await drain_head(r)
        w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello")
        await w.drain()
        w.close()

    server, base = await serve(h)
    async with server:
        resp = await request("GET", base + "/x")
    assert (resp.status, resp.body) == (200, b"hello")


async def test_chunked_and_trailer() -> None:
    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await drain_head(r)
        w.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
        w.write(b"3\r\nabc\r\n2;ext=1\r\nde\r\n0\r\nX: y\r\n\r\n")
        await w.drain()
        w.close()

    server, base = await serve(h)
    async with server:
        resp = await request("GET", base)
    assert resp.body == b"abcde"


async def test_redirect_post_becomes_get() -> None:
    seen: list[bytes] = []

    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        head = await drain_head(r)
        seen.append(head.split(b"\r\n")[0])
        if head.startswith(b"POST"):
            await r.readexactly(2)
            w.write(b"HTTP/1.1 303 See Other\r\nLocation: /done\r\nContent-Length: 0\r\n\r\n")
        else:
            w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
        await w.drain()
        w.close()

    server, base = await serve(h)
    async with server:
        resp = await request("POST", base + "/form", body=b"hi")
    assert resp.body == b"ok"
    assert seen == [b"POST /form HTTP/1.1", b"GET /done HTTP/1.1"]


async def test_truncated_body_is_an_error() -> None:
    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await drain_head(r)
        w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nshort")
        await w.drain()
        w.close()

    server, base = await serve(h)
    async with server:
        with pytest.raises(HTTPError):
            await request("GET", base)


async def test_conflicting_content_length_is_an_error() -> None:
    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await drain_head(r)
        w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 1\r\nContent-Length: 2\r\n\r\nab")
        await w.drain()
        w.close()

    server, base = await serve(h)
    async with server:
        with pytest.raises(HTTPError):
            await request("GET", base)


async def test_timeout() -> None:
    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await drain_head(r)
        await asyncio.sleep(5)

    server, base = await serve(h)
    async with server:
        with pytest.raises(TimeoutError):
            await request("GET", base, timeout=0.2)


async def test_redirect_to_another_origin_drops_credentials() -> None:
    seen: list[bytes] = []

    async def other(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        seen.append(await drain_head(r))
        w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
        await w.drain()
        w.close()

    target, target_base = await serve(other)

    async def first(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await drain_head(r)
        w.write(f"HTTP/1.1 302 Found\r\nLocation: {target_base}/b\r\n".encode())
        w.write(b"Content-Length: 0\r\n\r\n")
        await w.drain()
        w.close()

    server, base = await serve(first)
    async with target, server:
        await request("GET", base + "/a", headers={"Authorization": "Bearer s"})
    assert b"authorization" not in seen[0].lower()
