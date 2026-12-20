"""asyncio-http -- HTTP/1.1 client on asyncio, standard library only.

Python's standard library has an HTTP/1.1 client (http.client) that blocks, and every asyncio
answer is a framework: aiohttp brings its own server, multidict and yarl, and httpx brings
httpcore, h11 and anyio.
"""

from __future__ import annotations

from . import apps, cli, client, framing
from .client import request
from .framing import read_body

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "apps",
    "cli",
    "client",
    "framing",
    "read_body",
    "request",
]
