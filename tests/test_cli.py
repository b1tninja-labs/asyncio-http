from __future__ import annotations

import asyncio

import pytest

from asyncio_http.cli import main


async def test_get_prints_the_body_and_escapes_the_fields(
    capsysbinary: pytest.CaptureFixture[bytes],
) -> None:
    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await r.readuntil(b"\r\n\r\n")
        w.write(b"HTTP/1.1 404 Nope\r\nX: a\x1b[2J\r\nContent-Length: 4\r\n\r\nbody")
        await w.drain()
        w.close()

    server = await asyncio.start_server(h, "127.0.0.1", 0)
    url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/"
    async with server:
        code = await asyncio.to_thread(main, ["get", url])
    out, err = capsysbinary.readouterr()
    assert (code, out) == (1, b"body")
    assert b"404 Nope" in err
    assert b"\x1b" not in err
