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
| `client.request()` | RFC 9110 | `[part]` | `tests/test_client.py::test_redirect_post_becomes_get`, `tests/test_client.py::test_timeout`; missing: tests for the other redirect statuses and the redirect limit | M1 |
| `framing.read_body()` | RFC 9112 section 6.3 | `[part]` | `tests/test_client.py::test_chunked_and_trailer`, `tests/test_client.py::test_truncated_body_is_an_error`, `tests/test_client.py::test_conflicting_content_length_is_an_error`; missing: Transfer-Encoding with Content-Length is not refused, a non-chunked final coding is refused instead of read to close | M1 |
| `session.reuse`: keep a connection after its body is read, close it otherwise | RFC 9112 section 9.3 | `[part]` | `tests/test_session.py::test_connection_is_reused_after_the_body_is_read`, `tests/test_session.py::test_unread_body_closes_the_connection`; missing: tests for `Connection: close`, HTTP/1.0 and the idle limit | M2 |
| `session.retry`: resend an idempotent request once when a reused connection is dead | RFC 9110 section 9.2.2 | `[part]` | `tests/test_session.py::test_stale_pooled_connection_is_retried_for_get`; missing: a test that a non-idempotent method is not resent | M2 |
| `session.stream`: response body delivered in pieces (chunked, or until close), truncation refused | RFC 9112 section 6.3 | `[part]` | `tests/test_session.py::test_chunked_body_streams_in_pieces`, `tests/test_session.py::test_close_delimited_body_and_header_lookup`, `tests/test_session.py::test_truncated_content_length_body_is_an_error`; missing: a test that trailers are consumed, the framing gaps of the `framing.read_body()` row, streamed request bodies | M3 |
| `session.interim`: skip a 100 response, give HEAD no body | RFC 9110 section 15.2; RFC 9112 section 6.3 | `[ok]` | `tests/test_session.py::test_interim_response_is_skipped_and_head_has_no_body` | M1 |
| `session.deadline`: a total bound that covers the body, and a bound on each wait | convention | `[ok]` | `tests/test_session.py::test_total_timeout_covers_the_body`, `tests/test_session.py::test_read_timeout_is_per_wait` | M1 |
| `session.compat`: the aiohttp-shaped subset listed in README.md | convention | `[part]` | `tests/test_session.py::test_the_same_snippet_runs_on_aiohttp_and_asyncio_http` (skipped unless aiohttp is installed, which the dev extras do not do), `tests/test_session.py::test_json_param_and_client_timeout`; missing: a test of `sock_connect`, no test of the request `Content-Type` for `json` | - |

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

- `client.request` keeps one connection per request and `Session` owns a pool: should the first
  release merge the two, and their two copies of the framing code
- is a cookie jar an extra of this package or a sibling

## 6. Publication checklist

- [ ] every `[ ]` row above either `[ok]` or moved to a named later milestone
- [ ] `docs/research.md` claims re-verified and the dated ones either promoted or deleted
- [ ] interoperability evidence recorded in `docs/` against a non-Python implementation
- [ ] `tools/check_dist.py` proves the wheel ships the fixtures the README promises
- [ ] version 0.1.0 tagged, trusted publisher configured, README badges uncommented
