"""Command line entry point for asyncio-http.

The CLI is how most people meet a protocol library, so it is part of the public surface and
gets the same typing and testing discipline as the rest of the package.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from .client import request
from .framing import ClientError

USAGE = """\
Examples:
  asyncio-http get https://example.org/ -- print the status line, the fields and the body"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="asyncio-http",
        description="HTTP/1.1 client on asyncio, with no third-party dependencies",
        epilog=USAGE,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    get = commands.add_parser("get", help="fetch a URL, following redirects")
    get.add_argument("url")
    get.add_argument("--timeout", type=float, default=30.0, help="seconds for the whole request")
    return parser


def _printable(text: str) -> str:
    """Server-chosen text, with anything that could drive the terminal escaped."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


def main(argv: list[str] | None = None) -> int:
    """Print the status line and fields to stderr and the body to stdout; exit 1 on an error status."""
    args = build_parser().parse_args(argv)
    try:
        response = asyncio.run(request("GET", args.url, timeout=args.timeout))
    except (ClientError, OSError, ValueError) as exc:
        print(f"asyncio-http: {_printable(str(exc) or type(exc).__name__)}", file=sys.stderr)
        return 2
    print(f"{response.status} {_printable(response.reason)}", file=sys.stderr)
    for name, value in response.headers:
        print(f"{_printable(name)}: {_printable(value)}", file=sys.stderr)
    sys.stdout.buffer.write(response.body)
    sys.stdout.flush()
    return 1 if response.status >= 400 else 0


if __name__ == "__main__":
    raise SystemExit(main())
