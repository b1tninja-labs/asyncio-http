# Changelog

The format follows Keep a Changelog, and this project adheres to Semantic Versioning.

## Unreleased

## 0.1.0 - 2026-12-23

Gaps are listed per row in [ROADMAP.md](ROADMAP.md).

### Added

- The `asyncio-http get` command.
- `client.request`: one buffered HTTP/1.1 request over http or https, following redirects, within
  one deadline.
- `Session`: keep-alive connection pool, response bodies read as they arrive, total and per-wait
  timeouts, and one resend of an idempotent request when a reused connection is dead.
- A subset of aiohttp's client surface on `Session`, drop-in for common patterns: the method
  shortcuts, `params`, `data` and `json`, `text()`, `json()`, `raise_for_status()`, `release()`,
  `ClientTimeout`, `ClientError` and `ClientResponseError`. `Session` does not follow redirects or
  decompress; there are no proxies, cookies, websockets or server.
- Basic authentication from URL userinfo, and `ServerDisconnectedError`.
- Hardening: strict chunk sizes, lengths and transfer codings; outgoing fields that could change
  framing are refused; a connection with unrequested bytes is not reused; `client.request` drops
  credential headers when a redirect leaves the origin.

## 0.0.0 - 2026-11-05

### Added

- Package skeleton, obligation matrix and CI gates for asyncio-http.
- `asyncio_http.apps` namespace reserved for composition that is not protocol behaviour.
