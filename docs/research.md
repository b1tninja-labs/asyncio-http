# Research notes (deliberately not committed)

This file is gitignored on purpose. It quotes other projects' release records and trackers, which age faster than a tracked document should. Anything that survives gets promoted into README.md or ROADMAP.md with its date, and the citation rules in docs/rfc-map.md apply before any of it reaches code.

## PyPI landscape, collected 2026-11-05

Method: `pypi.org/simple/{name}/` for existence and `pypi.org/pypi/{name}/json` for version, summary and last release date. Both signals matter, and neither alone is sufficient:

- A name can be registered with no files at all. That reads as an error from the  JSON API and as a success from the index. It is a squat, and it is just as  unavailable as a released project. `tr069` is one such name.
- A delisted project disappears from search while its name stays reserved, so  absence from search is not an invitation.

| Project | Version | Last release | Finding |
|---|---|---|---|
| httpx | 0.29.0 | 2026-11-26 | the full-featured client; sync and async, HTTP/2, depends on httpcore and h11 |
| aiohttp | 3.14.5 | 2026-10-11 | client and server framework; C extensions and several dependencies |
| h11 | 0.16.0 | 2025-04-24 | a sans-IO HTTP/1.1 parser, not a client: no sockets, redirects or timeouts |

## Names rejected as confusable

PyPI's squatting policy can block a name one edit away from a live project, and an admin transfer later costs more than picking a distinct name on day one. The obvious names in this space were checked and, where they sat near a live project, passed over in favour of something self-describing.

## Follow up

- Re-run the survey before the first release. The field moved twice during the  original pass, with two neighbouring projects shipping within five days of it.
- Confirm the scope of any project noted as unverified above before repeating the  claim that a corner of PyPI is empty.
