"""Behaviour a program moved from aiohttp relies on."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from typing import Any

import pytest

from asyncio_http import ClientTimeout, HTTPError, Session, request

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


@pytest.mark.parametrize(
    "secret", ["SECRETTOKEN\u2019", "SECRETTOKEN\udce9", "SECRETTOKEN\r\nX: y"]
)
@pytest.mark.parametrize("through", ["session", "request"])
async def test_a_refused_header_value_is_not_in_the_error(secret: str, through: str) -> None:
    headers = {"Authorization": f"Bearer {secret}"}
    async with serve(OK) as (port, heads), Session() as s:
        url = f"http://127.0.0.1:{port}/"
        with pytest.raises(ValueError, match="Authorization") as caught:
            if through == "session":
                async with s.get(url, headers=headers):
                    pass
            else:
                await request("GET", url, headers=headers)
    assert not heads
    error: BaseException | None = caught.value
    assert error is not None
    assert error.__cause__ is None
    assert error.__context__ is None
    assert "SECRETTOKEN" not in str(error) + repr(error) + repr(error.args)


@pytest.mark.parametrize(
    ("name", "encoded"),
    [("b\u00fccher.example", "xn--bcher-kva.example"), ("\u4f8b\u3048.test", "xn--r8jz45g.test")],
)
@pytest.mark.parametrize("through", ["session", "request"])
async def test_a_non_ascii_host_is_idna_encoded(
    monkeypatch: pytest.MonkeyPatch, name: str, encoded: str, through: str
) -> None:
    dialled: list[str] = []
    real = asyncio.open_connection

    async def local(host: str, port: int, **kwargs: Any) -> Any:
        dialled.append(host)
        return await real("127.0.0.1", port, **kwargs)

    async with serve(OK) as (port, heads), Session() as s:
        monkeypatch.setattr(asyncio, "open_connection", local)
        url = f"http://user:pw@{name}:{port}/"
        if through == "session":
            async with s.get(url) as resp:
                assert resp.url == f"http://{encoded}:{port}/"
        else:
            await request("GET", url)
    assert dialled == [encoded]
    assert f"\r\nHost: {encoded}:{port}\r\n".encode() in heads[0]


@pytest.mark.parametrize("name", ["fa\u00df.example", "a\u200db.example", "\u00fc..example"])
async def test_a_host_the_standard_library_cannot_encode_faithfully_is_refused(name: str) -> None:
    # Python's codec is IDNA 2003: it would turn "fa\u00df" into "fass", which is somebody else's name.
    async with Session() as s:
        with pytest.raises(HTTPError, match="internationalized"):
            async with s.get(f"http://{name}/", timeout=5):
                pass
    with pytest.raises(HTTPError, match="internationalized"):
        await request("GET", f"http://{name}/", timeout=5)


@pytest.mark.parametrize("through", ["session", "request"])
async def test_a_trailing_dot_does_not_reach_certificate_verification(
    monkeypatch: pytest.MonkeyPatch, through: str
) -> None:
    seen: list[tuple[str, str]] = []

    async def refuse(host: str, port: int, **kwargs: Any) -> Any:
        seen.append((host, kwargs["server_hostname"]))
        raise ConnectionRefusedError

    monkeypatch.setattr(asyncio, "open_connection", refuse)
    with pytest.raises(ConnectionRefusedError):
        if through == "session":
            async with Session() as s, s.get("https://localhost./"):
                pass
        else:
            await request("GET", "https://localhost./")
    # The name is still looked up as written: the dot says it is fully qualified.
    assert seen == [("localhost.", "localhost")]
