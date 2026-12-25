"""Behaviour a program moved from aiohttp relies on."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

import pytest

from asyncio_http import ClientTimeout, Session, request

OK = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"


@contextlib.asynccontextmanager
async def serve(*payloads: bytes) -> AsyncIterator[tuple[int, list[bytes]]]:
    """A server that answers request n with payload n (then the last one); yields its port and the heads."""
    heads: list[bytes] = []

    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            while True:
                heads.append(await r.readuntil(b"\r\n\r\n"))
                w.write(payloads[min(len(heads), len(payloads)) - 1])
                await w.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            w.close()

    server = await asyncio.start_server(h, "127.0.0.1", 0)
    async with server:
        yield server.sockets[0].getsockname()[1], heads


@pytest.mark.parametrize(
    "kwargs",
    [
        {"timeout": 0},
        {"read_timeout": 0},
        {"timeout": ClientTimeout(total=0, sock_read=0, sock_connect=0)},
    ],
)
async def test_a_zero_timeout_is_no_limit(kwargs: dict[str, object]) -> None:
    async with serve(OK) as (port, _), Session(connect_timeout=0) as s:
        async with s.get(f"http://127.0.0.1:{port}/", **kwargs) as resp:
            assert await resp.read() == b"ok"


async def test_a_zero_timeout_is_no_limit_for_request() -> None:
    async with serve(OK) as (port, _):
        assert (await request("GET", f"http://127.0.0.1:{port}/", timeout=0)).body == b"ok"
