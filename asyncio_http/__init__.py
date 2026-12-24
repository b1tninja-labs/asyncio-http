"""asyncio-http -- HTTP/1.1 client on asyncio, standard library only.

Python's standard library has an HTTP/1.1 client (http.client) that blocks, and every asyncio
answer is a framework: aiohttp brings its own server, multidict and yarl, and httpx brings
httpcore, h11 and anyio.
"""

from __future__ import annotations

from . import apps, cli, client, framing, session
from .client import request
from .framing import ClientError, ClientResponseError, HTTPError, ServerDisconnectedError, read_body
from .session import BodyStream, ClientTimeout, Headers, Session, StreamResponse

__version__ = "0.1.0"

__all__ = [
    "BodyStream",
    "ClientError",
    "ClientResponseError",
    "ClientTimeout",
    "HTTPError",
    "Headers",
    "ServerDisconnectedError",
    "Session",
    "StreamResponse",
    "__version__",
    "apps",
    "cli",
    "client",
    "framing",
    "read_body",
    "request",
    "session",
]
