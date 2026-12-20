# asyncio-http

<!-- PyPI badges go live with the first release. Until then a version badge renders
     "no version" on the landing page, which reads as a defect rather than a date, so
     the badges stay commented out until the tag exists.
-->

**Pre-alpha shell.** The package surface, the obligation matrix and the CI gates exist.
No protocol behaviour is implemented: every public function raises `NotImplementedError`,
and the test suite records that rather than hiding it. Read
[ROADMAP.md](ROADMAP.md) before depending on any of it.

asyncio-http -- HTTP/1.1 client on asyncio, standard library only

Python's standard library has an HTTP/1.1 client (http.client) that blocks, and every asyncio answer is a framework: aiohttp brings its own server, multidict and yarl, and httpx brings httpcore, h11 and anyio. A program that only needs to fetch a URL from inside a running event loop, or that is itself a protocol library and wants no transitive dependencies, has no small answer. asyncio-http is that answer: the message framing of RFC 9112 over asyncio streams, with the semantics of RFC 9110, and nothing else installed with it.

## The gap, with a date

PyPI was queried on 2026-11-05 for this name and for every neighbouring project. Landscape
claims rot quickly: two projects in this portfolio shipped within five days of the survey,
which is why the table below carries dates instead of adjectives.

| Project | Version | Last release | Why it is not this project |
|---|---|---|---|
| httpx | 0.29.0 | 2026-11-26 | the full-featured client; sync and async, HTTP/2, depends on httpcore and h11 |
| aiohttp | 3.14.5 | 2026-10-11 | client and server framework; C extensions and several dependencies |
| h11 | 0.16.0 | 2025-04-24 | a sans-IO HTTP/1.1 parser, not a client: no sockets, redirects or timeouts |

What this project intends to add:

- an asyncio HTTP/1.1 client with no third-party dependency
- strict framing: conflicting Content-Length and ambiguous Transfer-Encoding refused, not guessed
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
| `framing` | status line, header fields, content-length and chunked bodies (RFC 9112) |

## What it does not do

- a server, a router or a web framework
- HTTP/2 and HTTP/3: those are separate layers (h3tunnel, aioquic)
- a cookie jar, proxies or authentication schemes in the core; they are extras or later rows


## Install

```bash
git clone https://github.com/b1tninja/asyncio-http.git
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
