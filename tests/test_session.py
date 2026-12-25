from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import pytest

from asyncio_http import HTTPError, Session

Handler = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


async def serve(handler: Handler) -> tuple[asyncio.Server, str]:
    async def closing(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        # Server.wait_closed() on 3.12 waits for every connection, so a handler must not leave one open.
        try:
            await handler(r, w)
        finally:
            w.close()

    server = await asyncio.start_server(closing, "127.0.0.1", 0)
    return server, f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"


async def head(reader: asyncio.StreamReader) -> bytes:
    return await reader.readuntil(b"\r\n\r\n")


class Counting:
    """A keep-alive server that counts connections and answers ``/n`` with n bytes."""

    def __init__(self) -> None:
        self.connections = 0
        self.heads: list[bytes] = []

    async def __call__(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        self.connections += 1
        try:
            while True:
                h = await head(r)
                self.heads.append(h)
                n = int(h.split(b" ", 2)[1][1:] or 0) if h.split(b" ", 2)[1][1:].isdigit() else 3
                clen = [x for x in h.split(b"\r\n") if x.lower().startswith(b"content-length")]
                if clen:
                    await r.readexactly(int(clen[0].split(b":")[1]))
                w.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % n + b"x" * n)
                await w.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            w.close()


async def test_connection_is_reused_after_the_body_is_read() -> None:
    srv = Counting()
    server, base = await serve(srv)
    async with server, Session() as s:
        for _ in range(3):
            async with s.request("GET", base + "/5") as resp:
                assert resp.status == 200
                assert await resp.content.readexactly(5) == b"xxxxx"
    assert srv.connections == 1


async def test_unread_body_closes_the_connection() -> None:
    srv = Counting()
    server, base = await serve(srv)
    async with server, Session() as s:
        for _ in range(2):
            async with s.request("GET", base + "/9") as resp:
                assert await resp.content.read(2) == b"xx"
    assert srv.connections == 2


async def test_params_and_data_reach_the_wire() -> None:
    srv = Counting()
    server, base = await serve(srv)
    async with (
        server,
        Session() as s,
        s.request("POST", base + "/p?a=1", params={"service": "git upload"}, data=b"abcd") as resp,
    ):
        assert resp.url.endswith("/p?a=1&service=git+upload")
        await resp.content.read()
    h = srv.heads[0].lower()
    assert b"post /p?a=1&service=git+upload http/1.1" in h
    assert b"content-length: 4" in h
    assert b"content-type: application/octet-stream" in h


async def test_chunked_body_streams_in_pieces() -> None:
    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await head(r)
        w.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
        w.write(b"3\r\nabc\r\n")
        await w.drain()
        await asyncio.sleep(0.05)
        w.write(b"2;ext=1\r\nde\r\n0\r\nTrailer: x\r\n\r\n")
        await w.drain()
        w.close()

    server, base = await serve(h)
    async with server, Session() as s, s.request("GET", base + "/") as resp:
        assert await resp.content.readany() == b"abc"
        assert await resp.content.readexactly(2) == b"de"
        assert await resp.content.read() == b""
        assert resp.content.at_eof()


async def test_close_delimited_body_and_header_lookup() -> None:
    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await head(r)
        w.write(b"HTTP/1.1 200 OK\r\nX-A: 1\r\nx-a: 2\r\n\r\nrest")
        await w.drain()
        w.close()

    server, base = await serve(h)
    async with server, Session() as s, s.request("GET", base + "/") as resp:
        assert resp.headers["X-a"] == "1, 2"
        assert resp.headers.get("missing") is None
        assert await resp.content.read() == b"rest"


async def test_readexactly_past_the_end_raises_incomplete() -> None:
    srv = Counting()
    server, base = await serve(srv)
    async with server, Session() as s, s.request("GET", base + "/2") as resp:
        with pytest.raises(asyncio.IncompleteReadError):
            await resp.content.readexactly(5)


async def test_truncated_content_length_body_is_an_error() -> None:
    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await head(r)
        w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nabc")
        await w.drain()
        w.close()

    server, base = await serve(h)
    async with server, Session() as s, s.request("GET", base + "/") as resp:
        with pytest.raises(HTTPError):
            await resp.content.read()


async def test_total_timeout_covers_the_body() -> None:
    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await head(r)
        w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nabc")
        await w.drain()
        await asyncio.sleep(1)

    server, base = await serve(h)
    async with server, Session() as s:
        with pytest.raises(TimeoutError):
            async with s.request("GET", base + "/", timeout=0.2) as resp:
                await resp.content.read()


async def test_read_timeout_is_per_wait() -> None:
    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await head(r)
        w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nabc")
        await w.drain()
        await asyncio.sleep(1)

    server, base = await serve(h)
    async with server, Session() as s:
        with pytest.raises(TimeoutError):
            async with s.request("GET", base + "/", timeout=30, read_timeout=0.2) as resp:
                await resp.content.read()


async def test_stale_pooled_connection_is_retried_for_get() -> None:
    state = {"n": 0}

    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        state["n"] += 1
        await head(r)
        w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
        await w.drain()
        if state["n"] == 1:
            w.close()  # closes right after answering, while the client still pools it

    server, base = await serve(h)
    async with server, Session() as s:
        for _ in range(2):
            async with s.request("GET", base + "/") as resp:
                assert await resp.content.read() == b"ok"
    assert state["n"] == 2


async def test_interim_response_is_skipped_and_head_has_no_body() -> None:
    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await head(r)
        w.write(b"HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\n")
        await w.drain()
        w.close()

    server, base = await serve(h)
    async with server, Session() as s, s.request("HEAD", base + "/") as resp:
        assert resp.status == 200
        assert await resp.content.read() == b""


async def test_closed_session_refuses_requests() -> None:
    s = Session()
    await s.close()
    assert s.closed
    with pytest.raises(RuntimeError):
        async with s.request("GET", "http://127.0.0.1:1/"):
            pass


async def _echo_server() -> tuple[asyncio.Server, str]:
    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            while True:
                hd = await head(r)
                n = 0
                for line in hd.split(b"\r\n"):
                    if line.lower().startswith(b"content-length:"):
                        n = int(line.split(b":")[1])
                body = await r.readexactly(n) if n else b""
                path = hd.split(b" ", 2)[1]
                if path.startswith(b"/missing"):
                    w.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
                else:
                    out = b'{"echo": "' + body + b'"}'
                    w.write(
                        b"HTTP/1.1 200 OK\r\nContent-Type: application/json; charset=utf-8\r\n"
                        b"Content-Length: %d\r\n\r\n" % len(out) + out
                    )
                await w.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            w.close()

    return await serve(h)


async def _snippet(session: object, base: str) -> tuple[int, str, object, bool]:
    """One piece of code written against the aiohttp surface; the same text runs on both libraries."""
    async with session.post(base + "/echo", data="hi") as resp:  # type: ignore[attr-defined]
        status, text = resp.status, await resp.text()
    async with session.get(base + "/echo") as resp:  # type: ignore[attr-defined]
        data = await resp.json()
    async with session.get(base + "/missing") as resp:  # type: ignore[attr-defined]
        try:
            resp.raise_for_status()
            failed = False
        except Exception as exc:
            failed = getattr(exc, "status", None) == 404
    return status, text, data, failed


async def test_the_same_snippet_runs_on_aiohttp_and_asyncio_http() -> None:
    aiohttp = pytest.importorskip("aiohttp")
    server, base = await _echo_server()
    async with server:
        async with Session() as ours:
            mine = await _snippet(ours, base)
        async with aiohttp.ClientSession() as theirs:
            reference = await _snippet(theirs, base)
    assert mine == reference == (200, '{"echo": "hi"}', {"echo": ""}, True)


async def test_json_param_and_client_timeout() -> None:
    from asyncio_http import ClientTimeout

    server, base = await _echo_server()
    async with (
        server,
        Session() as s,
        s.post(base + "/", json={"a": 1}, timeout=ClientTimeout(total=5)) as resp,
    ):
        assert resp.ok
        assert resp.headers["content-type"].startswith("application/json")
        await resp.read()


async def _raw(payload: bytes) -> tuple[asyncio.Server, str]:
    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            while True:
                await head(r)
                w.write(payload)
                await w.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            w.close()

    return await serve(h)


@pytest.mark.parametrize(
    "payload",
    [
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n-1\r\nabc",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n0x3\r\nabc\r\n0\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: xchunked\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nContent-Length: \xb2\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nX: a\rContent-Length: 9\r\n\r\n",
    ],
)
async def test_malformed_framing_is_an_error(payload: bytes) -> None:
    server, base = await _raw(payload)
    async with server, Session() as s:
        with pytest.raises(HTTPError):
            async with s.get(base + "/", timeout=5) as resp:
                await resp.read()


async def test_unrequested_bytes_are_never_the_next_response() -> None:
    first = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"
    server, base = await _raw(first + b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\n\r\nPOISON")
    async with server, Session() as s:
        for _ in range(2):
            async with s.get(base + "/") as resp:
                assert await resp.read() == b"ok"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"headers": {"Authorization": "Bearer abc\n"}},
        {"headers": {"X": "a\r\n\r\nGET /smuggled HTTP/1.1"}},
        {"headers": {"Bad Name": "x"}},
        {"headers": {"Transfer-Encoding": "chunked"}},
    ],
)
async def test_injection_is_refused(kwargs: dict[str, dict[str, str]]) -> None:
    async with Session() as s:
        with pytest.raises(ValueError, match=r"CR, LF|invalid header|Transfer-Encoding"):
            async with s.get("http://127.0.0.1:9/", **kwargs):
                pass


async def test_url_userinfo_query_and_caller_fields() -> None:
    srv = Counting()
    server, base = await serve(srv)
    url = base.replace("//", "//us%40r:pw@") + "/p?a=1 HTTP/1.1x"
    fields = {"content-length": "0", "host": "h"}
    async with server, Session() as s, s.post(url, data=b"abc", headers=fields) as resp:
        assert "pw" not in resp.url
        await resp.read()
    lines = srv.heads[0].lower().split(b"\r\n")
    assert lines[0] == b"post /p?a=1%20http/1.1x http/1.1"
    assert b"authorization: basic dxnaqhi6chc=" not in lines
    assert any(x.startswith(b"authorization: basic ") for x in lines)
    assert [x for x in lines if x.startswith(b"content-length")] == [b"content-length: 3"]
    assert [x for x in lines if x.startswith(b"host")] == [b"host: h"]


async def test_chunked_reader_that_stops_at_its_data_keeps_the_connection() -> None:
    connections = []

    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        connections.append(1)
        try:
            while True:
                await head(r)
                w.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n")
                await w.drain()
                await asyncio.sleep(0.02)  # the last chunk arrives separately
                w.write(b"0\r\n\r\n")
                await w.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            w.close()

    server, base = await serve(h)
    async with server, Session() as s:
        for _ in range(3):
            async with s.get(base + "/") as resp:
                assert await resp.content.readexactly(3) == b"abc"
    assert len(connections) == 1


async def test_disconnect_before_a_response_has_its_own_error() -> None:
    from asyncio_http import ServerDisconnectedError

    async def h(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await head(r)
        w.close()

    server, base = await serve(h)
    async with server, Session() as s:
        with pytest.raises(ServerDisconnectedError):
            async with s.post(base + "/", data=b"x"):
                pass
