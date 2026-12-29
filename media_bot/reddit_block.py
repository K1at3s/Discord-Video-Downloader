"""Remember that Reddit blocks this connection's anonymous JSON requests.

Blocked networks get a "403 Blocked" page for every such request. Several steps
of one delivery ask for the JSON, so without this each of them pays the round
trip again.
"""

from __future__ import annotations

import time

import httpx

BLOCK_SECONDS = 600.0
_blocked_until = 0.0


def json_blocked() -> bool:
    return time.monotonic() < _blocked_until


def note_response(response: httpx.Response) -> None:
    """Call with every answer from www.reddit.com's JSON pages."""
    global _blocked_until
    status = getattr(response, "status_code", None)
    if status == 200:
        _blocked_until = 0.0
    # A private community also answers 403, but with a JSON body.
    elif status == 403 and "text/html" in (response.headers.get("content-type") or "").lower():
        _blocked_until = time.monotonic() + BLOCK_SECONDS
