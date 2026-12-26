# Changelog

The format follows Keep a Changelog, and this project adheres to Semantic Versioning.

## Unreleased

## 0.1.1 - 2026-12-25

### Changed

- A response header section is bounded: 8190 bytes for a line or field and 128 fields, as in
  aiohttp, and 64 KiB in all. Trailer sections have the same count and total bounds.
- A single LF ends a status line or header field (RFC 9112 section 2.2), and such a connection is
  not reused. Chunk framing still requires CRLF.
- `Location` is read as UTF-8 and, when repeated, the first one is the value.

### Fixed

- A timeout of `0` means no limit instead of failing at once.
- A non-ASCII host name is IDNA-encoded. Names holding a character that IDNA 2003 would map away
  (such as `ß`) are refused; give their `xn--` form.
- A header value outside ISO-8859-1 raises `ValueError` naming the field, instead of
  `UnicodeEncodeError` carrying the whole request.
- A raw UTF-8 `Location` is no longer encoded twice.
- An obs-folded response field is unfolded instead of refused (RFC 9112 section 5.2).
- A trailing dot in an https host name no longer fails certificate verification.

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
