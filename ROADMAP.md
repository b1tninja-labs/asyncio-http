# Specification completeness -- and the roadmap it implies

This is the project's north star: every protocol obligation asyncio-http could plausibly take on,
with an honest status against the code at `HEAD`. It is blunt about gaps on purpose. A
roadmap that overstates its coverage is not a plan, it is marketing.

**The honesty rule:** a row may read `[ok]` only when a named test would fail if the
behaviour regressed. Reading the code and agreeing with it is not enough. That is how
"decoded but never sent" quietly becomes "implemented".

Legend: `[ok]` implemented and pinned by a named test -- `[part]` partial, with what is
missing stated -- `[ ]` not implemented -- `[no]` deliberate non-goal.

A Where cell marked `(to be written)` names the test that will pin the row once it exists; no
such test has been written yet, and the row cannot leave `[ ]` until it has. The Milestone
column places the row on the ladder in section 2, and `-` means it is not placed yet.

Update the affected row in the same commit that changes the behaviour. A row and its test
drift apart within one release, and the document becomes useless exactly when it is needed.

## 1. Obligations

| Obligation | Spec | Status | Where | Milestone |
|---|---|---|---|---|
| `client.request()` | RFC 9110 | `[ ]` | `tests/test_obligations.py::test_request` (to be written) | M1 |
| `framing.read_body()` | RFC 9112 | `[ ]` | `tests/test_obligations.py::test_read_body` (to be written) | M1 |

## 2. Milestones

- M1 request and response over one connection, content-length and chunked bodies, redirects, one deadline
- M2 keep-alive and connection reuse
- M3 streaming request and response bodies
- M4 publication: 0.1.0 with a hostile-response corpus

Every milestone is accepted by its rows above flipping to `[ok]` with a named test, not by
the code existing. Coverage in `pyproject.toml` ratchets in the same commit.

## 3. Errata watch

- RFC 9110 carries 6 verified errata and RFC 9112 carries 2 (rfc_info, 2026-12-20); read them before the framing rows.
- RFC 9112 is updated by RFC 9931 (rfc_info, 2026-12-20): read it before writing the parser rows.
- RFC 3986 carries 2 verified errata and is updated by RFC 7320 and RFC 8820.

## 4. Deliberate non-goals

| Non-goal | Status | Revisit when |
|---|---|---|
| a server, a router or a web framework | `[no]` | a named document requires it |
| HTTP/2 and HTTP/3: those are separate layers (h3tunnel, aioquic) | `[no]` | a named document requires it |
| a cookie jar, proxies or authentication schemes in the core; they are extras or later rows | `[no]` | a named document requires it |

## 5. Open questions

- does the core keep one connection per request, or own a pool from the first release
- is a cookie jar an extra of this package or a sibling

## 6. Publication checklist

- [ ] every `[ ]` row above either `[ok]` or moved to a named later milestone
- [ ] `docs/research.md` claims re-verified and the dated ones either promoted or deleted
- [ ] interoperability evidence recorded in `docs/` against a non-Python implementation
- [ ] `tools/check_dist.py` proves the wheel ships the fixtures the README promises
- [ ] version 0.1.0 tagged, trusted publisher configured, README badges uncommented
