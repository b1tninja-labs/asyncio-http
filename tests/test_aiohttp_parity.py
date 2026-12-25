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


def redirect(*locations: bytes) -> bytes:
    fields = b"".join(b"Location: " + value + b"\r\n" for value in locations)
    return b"HTTP/1.1 302 Found\r\n" + fields + b"Content-Length: 0\r\n\r\n"


@pytest.mark.parametrize(
    ("location", "target"),
    [
        ("/\u00e9/x".encode(), b"/%C3%A9/x"),
        (b"/%C3%A9/x", b"/%C3%A9/x"),
        (b"/\xe9/x?q=\xe9", b"/%E9/x?q=%E9"),  # not UTF-8: the octets go back as they came
    ],
)
async def test_a_raw_location_is_not_encoded_twice(location: bytes, target: bytes) -> None:
    async with serve(redirect(location), OK) as (port, heads):
        assert (await request("GET", f"http://127.0.0.1:{port}/")).body == b"ok"
    assert heads[1].split(b" ")[1] == target


async def test_a_raw_utf8_location_read_by_the_caller_can_be_requested() -> None:
    async with serve(redirect("/\u00e9".encode()), OK) as (port, heads), Session() as s:
        base = f"http://127.0.0.1:{port}"
        async with s.get(base + "/") as resp:
            location = resp.headers.get("Location")
        assert location == "/\u00e9"
        async with s.get(base + location) as resp:
            assert await resp.read() == b"ok"
    assert heads[1].startswith(b"GET /%C3%A9 ")


async def test_the_first_of_two_locations_wins() -> None:
    both = redirect(b"/first", b"/second")
    async with serve(both, OK) as (port, heads), Session() as s:
        async with s.get(f"http://127.0.0.1:{port}/") as resp:
            assert resp.headers.get("location") == resp.headers["Location"] == "/first"
            assert resp.headers.getall("location") == ["/first", "/second"]
    async with serve(both, OK) as (port, heads):
        assert (await request("GET", f"http://127.0.0.1:{port}/")).body == b"ok"
        assert heads[1].startswith(b"GET /first ")


@pytest.mark.parametrize("through", ["session", "request"])
async def test_bare_lf_line_endings_are_read(through: str) -> None:
    # RFC 9112 section 2.2: a recipient MAY take a single LF as the end of the start-line and of a field.
    async with serve(OK.replace(b"\r\n", b"\n")) as (port, heads), Session() as s:
        url = f"http://127.0.0.1:{port}/"
        for _ in range(2):
            if through == "session":
                async with s.get(url, timeout=5) as resp:
                    assert await resp.read() == b"ok"
            else:
                assert (await request("GET", url, timeout=5)).body == b"ok"
    assert len(heads) == 2


async def test_a_connection_that_sent_bare_lf_is_not_reused() -> None:
    connections: list[int] = []

    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        connections.append(1)
        try:
            while True:
                await r.readuntil(b"\r\n\r\n")
                w.write(OK.replace(b"\r\n", b"\n"))
                await w.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            w.close()

    server = await asyncio.start_server(h, "127.0.0.1", 0)
    async with server, Session() as s:
        for _ in range(2):
            async with s.get(
                f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/", timeout=5
            ) as resp:
                assert await resp.read() == b"ok"
    assert len(connections) == 2


@pytest.mark.parametrize("through", ["session", "request"])
async def test_obs_fold_becomes_a_space(through: str) -> None:
    # RFC 9112 section 5.2: a user agent MUST replace each obs-fold with one or more SP.
    payload = b"HTTP/1.1 200 OK\r\nX-A: b \r\n  c\r\n\td\r\nContent-Length: 2\r\n\r\nok"
    async with serve(payload) as (port, _), Session() as s:
        url = f"http://127.0.0.1:{port}/"
        if through == "session":
            async with s.get(url, timeout=5) as resp:
                assert resp.headers["X-A"] == "b c d"
                assert await resp.read() == b"ok"
        else:
            assert (await request("GET", url, timeout=5)).header("X-A") == "b c d"


@pytest.mark.parametrize(
    "fields",
    [
        b" Content-Length: 2\r\n",  # whitespace before the first field (RFC 9112 section 2.2)
        b"Content-Length: 2\r\n 0\r\n",  # unfolds to "2 0", which is no length
        b"Transfer-Encoding: chunked\r\n x\r\n",
        b"Content-Length : 2\r\n",
        b"X: a\rContent-Length: 2\r\n",
        b"Content-Length: 2\nContent-Length: 3\r\n",
    ],
)
async def test_lenient_parsing_keeps_framing_strict(fields: bytes) -> None:
    async with serve(b"HTTP/1.1 200 OK\r\n" + fields + b"\r\nok") as (port, _), Session() as s:
        with pytest.raises(HTTPError):
            async with s.get(f"http://127.0.0.1:{port}/", timeout=5) as resp:
                await resp.read()
        with pytest.raises(HTTPError):
            await request("GET", f"http://127.0.0.1:{port}/", timeout=5)


@pytest.mark.parametrize("body", [b"2\nok\r\n0\r\n\r\n", b"2\r\nok\n0\r\n\r\n", b"0\r\nX: y\n\n"])
async def test_bare_lf_in_chunk_framing_is_refused_at_once(body: bytes) -> None:
    # The MAY covers the start-line and fields, not the chunked coding.
    payload = b"HTTP/1.1 200 OK\nTransfer-Encoding: chunked\n\n" + body
    async with serve(payload) as (port, _), Session() as s:
        with pytest.raises(HTTPError):
            async with s.get(f"http://127.0.0.1:{port}/", timeout=5) as resp:
                await resp.read()


def head_with(fields: bytes) -> bytes:
    return b"HTTP/1.1 200 OK\r\n" + fields + b"Content-Length: 2\r\n\r\nok"


@pytest.mark.parametrize(
    "payload",
    [
        head_with(b"X: " + b"a" * 8190 + b"\r\n"),  # one line
        head_with(b"X: " + b"a" * 5000 + b"\r\n " + b"a" * 5000 + b"\r\n"),  # one folded field
        head_with(b"X: a\r\n" * 128),  # fields
        head_with((b"X: " + b"a" * 7000 + b"\r\n") * 10),  # the whole section
        head_with(b"X: a\r\n" + (b" " + b"a" * 100 + b"\r\n") * 700),  # folds without end
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n" + b"X: a\r\n" * 129 + b"\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n"
        + (b"X: " + b"a" * 7000 + b"\r\n") * 10
        + b"\r\n",
    ],
    ids=["line", "folded", "count", "section", "folds", "trailer-count", "trailer-size"],
)
@pytest.mark.parametrize("through", ["session", "request"])
async def test_an_oversized_header_section_is_refused(payload: bytes, through: str) -> None:
    async with serve(payload) as (port, _), Session() as s:
        url = f"http://127.0.0.1:{port}/"
        with pytest.raises(HTTPError, match=r"too long|too many|too large"):
            if through == "session":
                async with s.get(url, timeout=5) as resp:
                    await resp.read()
            else:
                await request("GET", url, timeout=5)


async def test_a_large_but_ordinary_header_section_is_read() -> None:
    fields = b"Set-Cookie: " + b"a" * 8000 + b"\r\n" + b"X: a\r\n" * 100
    async with serve(head_with(fields)) as (port, _), Session() as s:
        async with s.get(f"http://127.0.0.1:{port}/", timeout=5) as resp:
            assert await resp.read() == b"ok"
