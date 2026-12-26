# asyncio-http

<!-- PyPI badges go live with the first release. Until then a version badge renders
     "no version" on the landing page, which reads as a defect rather than a date, so
     the badges stay commented out until the tag exists.
-->

**Pre-alpha, 0.1.1.** `client.request` (one buffered request per connection, redirects, one
deadline) and `Session` (connection reuse, streamed response bodies, timeouts) work and have
tests, as does `asyncio-http get URL`. Several obligations are still only partly met:
read [ROADMAP.md](ROADMAP.md) for what is missing before depending on any of it.

asyncio-http -- HTTP/1.1 client on asyncio, standard library only

Python's standard library has an HTTP/1.1 client (http.client) that blocks, and every asyncio answer is a framework: aiohttp brings its own server, multidict and yarl, and httpx brings httpcore, h11 and anyio. A program that only needs to fetch a URL from inside a running event loop, or that is itself a protocol library and wants no transitive dependencies, has no small answer. asyncio-http is that answer: the message framing of RFC 9112 over asyncio streams, with the semantics of RFC 9110, and nothing else installed with it.

## Use

```python
import asyncio

from asyncio_http import ClientTimeout, Session


async def download(url: str, path: str) -> None:
    async with Session() as session:
        async with session.get(url, timeout=ClientTimeout(sock_read=30)) as response:
            response.raise_for_status()
            with open(path, "wb") as out:
                while chunk := await response.content.read(65536):
                    out.write(chunk)


asyncio.run(download("https://example.org/", "page.html"))
```

For a single buffered request that follows redirects, use
`await asyncio_http.request("GET", url)`, which returns `status`, `reason`, `headers` and `body`.

### Coming from aiohttp

`Session` has a subset of aiohttp's client surface that is drop-in for common patterns. It is not
a replacement for the whole library.

Present:

- `async with session.request(method, url)`, and `get`, `head`, `post`, `put`, `patch`, `delete`, `options`
- the `headers`, `params`, `data` (`bytes` or `str`), `json` and `timeout` arguments
- `status`, `reason`, `ok`, `url`, `headers` on the response, with `read()`, `text()`, `json()`,
  `raise_for_status()`, `release()` and `close()`
- `response.content.read()`, `readany()`, `readexactly()` and `at_eof()`
- `ClientTimeout(total=..., sock_read=...)`, `ClientError` and `ClientResponseError`

Absent:

- redirect following and response decompression in `Session` (`client.request` follows redirects;
  neither decompresses)
- proxies, cookies, authentication helpers, websockets and any server
- `content.iter_chunked()` and async iteration over the body: loop on `content.read(n)`
- `await session.get(url)` without `async with`
- form encoding of a `dict` passed as `data`, and streamed request bodies
- other keyword arguments, such as `allow_redirects`: they raise `TypeError`

Differences that can bite code moved across:

- The body is not cached. After one `read()`, `text()` or `json()`, a second call returns nothing
  more, so keep the result of the first.
- Network failures arrive as `OSError` subclasses (`ConnectionRefusedError`, `ssl.SSLError`) and
  timeouts as `TimeoutError`. `except ClientError` does not catch them.
- `url` is a `str`, `headers` is a case-insensitive mapping with `getall()`, and `json()` parses the
  body whatever its `Content-Type`.
- A `str` passed as `data` is sent as `application/octet-stream` unless you set `Content-Type`.
- No timeout applies unless you give one. `timeout` (or `total`) covers the whole `async with`
  block, including your own processing inside it.
- A header name or value that could change the message's framing raises `ValueError`, as does a
  value outside ISO-8859-1 (aiohttp sends those as UTF-8) or a `Transfer-Encoding` request header.
  `Content-Length` is always computed.
- A response header section is limited to 64 KiB and 128 fields of 8190 bytes each.
- A host name is IDNA-encoded with the standard library's IDNA 2003 codec. One holding `ß`, `ς` or
  a zero-width joiner is refused, because that codec would name a different host: pass `xn--`.

A connection is reused only after its body was read to the end. If a reused connection turns out
to be dead, an idempotent request is sent again once on a new one (RFC 9110 section 9.2.2).
Connections idle for 15 seconds, or holding bytes nobody asked for, are not reused.

## The gap, with a date

PyPI was queried on 2026-11-05 for this name and for every neighbouring project. Landscape
claims rot quickly: two projects in this portfolio shipped within five days of the survey,
which is why the table below carries dates instead of adjectives.

| Project | Version | Last release | Why it is not this project |
|---|---|---|---|
| httpx | 0.29.0 | 2026-11-26 | the full-featured client; sync and async, HTTP/2, depends on httpcore and h11 |
| aiohttp | 3.14.5 | 2026-10-11 | client and server framework; C extensions and several dependencies |
| h11 | 0.16.0 | 2025-04-24 | a sans-IO HTTP/1.1 parser, not a client: no sockets, redirects or timeouts |

What this project aims at:

- an asyncio HTTP/1.1 client with no third-party dependency
- strict framing: conflicting Content-Length and ambiguous Transfer-Encoding refused, not guessed.
  Conflicting Content-Length is refused today; a response carrying both Transfer-Encoding and
  Content-Length is read as chunked and its connection is not reused, but it is not refused
- one overall deadline per request, redirects included

## Specification spine

Status and publication dates below were read from the RFC Editor record on 2026-11-05. A
section number is cited only where that section was read in full; everything else cites the
document, which is the honest grain size for a plan. See [docs/rfc-map.md](docs/rfc-map.md).

| Document | Status | Published | What it gives this project |
|---|---|---|---|
| RFC 9110 | Internet Standard | 2022-06 | HTTP semantics: methods, status codes, redirects, field rules |
| RFC 9112 | Internet Standard | 2022-06 | HTTP/1.1 message syntax, framing, connection management |
| RFC 9111 | Internet Standard | 2022-06 | HTTP caching: which responses a client may reuse |
| RFC 3986 | Internet Standard | 2005-01 | URI syntax and reference resolution, which redirects depend on |

### Errata watch

- RFC 9110 carries 6 verified errata and RFC 9112 carries 2 (rfc_info, 2026-12-20); read them before the framing rows.
- RFC 9112 is updated by RFC 9931 (rfc_info, 2026-12-20): read it before writing the parser rows.
- RFC 3986 carries 2 verified errata and is updated by RFC 7320 and RFC 8820.

## Module layout

| Module | Responsibility |
|---|---|
| `client` | request, redirects, deadline (RFC 9110) |
| `framing` | line reading, buffered content-length and chunked bodies, exception types (RFC 9112) |
| `session` | connection reuse and streamed response bodies (RFC 9112), with its own incremental framing |

## What it does not do

- a server, a router or a web framework
- HTTP/2 and HTTP/3: those are separate layers (h3tunnel, aioquic)
- a cookie jar, proxies or authentication schemes in the core; they are extras or later rows
- websockets


## Install

```bash
git clone https://github.com/b1tninja-labs/asyncio-http.git
cd asyncio-http
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\\Scripts\\Activate.ps1
pip install -e ".[dev]"
```

Not published to PyPI yet. The name is reserved for this repository's trusted publisher at
the moment of the first release.

## Development

All four gates must pass, on Linux and Windows alike:

```bash
ruff check . && ruff format --check .
mypy asyncio_http tests
pytest -q --cov
python -O -m pytest -q
```

The last line is the one that matters most in a protocol library. `-O` strips `assert`, and a
parser whose bounds checks were asserts stops being a parser under production flags. Wire
paths raise named exceptions; asserts belong in tests and nowhere else.

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
