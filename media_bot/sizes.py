"""Best-effort media size estimates from HTTP ``Content-Length`` headers."""

from __future__ import annotations

import asyncio
import logging
import time
from urllib.parse import urljoin

import httpx

from .http import shared_client
from .links import PostLink
from .reddit_block import json_blocked, note_response
from .safety import ensure_public_url

LOG = logging.getLogger(__name__)
USER_AGENT = "DiscordVideoBot/1.0 (size estimate)"


def _length_from_headers(headers) -> int | None:
    raw = headers.get("content-length")
    if raw and raw.isdecimal():
        return int(raw)
    content_range = headers.get("content-range") or ""
    _, separator, total = content_range.partition("/")
    if separator and total.isdecimal():
        return int(total)
    return None


async def _head_size(client: httpx.AsyncClient, url: str) -> int | None:
    current = url
    for _ in range(3):
        if not await ensure_public_url(current):
            return None
        try:
            response = await client.head(current)
            if response.status_code in {400, 403, 405}:
                if hasattr(client, "stream"):
                    async with client.stream("GET", current, headers={"Range": "bytes=0-0"}) as streamed:
                        if streamed.is_redirect:
                            location = streamed.headers.get("location")
                            if not location:
                                return None
                            current = urljoin(current, location)
                            continue
                        if streamed.status_code >= 400:
                            return None
                        length = _length_from_headers(streamed.headers)
                        return length if length and length > 0 else None
                response = await client.get(current, headers={"Range": "bytes=0-0"})
        except (httpx.HTTPError, ValueError):
            return None
        if response.is_redirect:
            location = response.headers.get("location")
            if not location:
                return None
            current = urljoin(current, location)
            continue
        if response.status_code >= 400:
            return None
        length = _length_from_headers(response.headers)
        return length if length and length > 0 else None
    return None


async def estimate_urls_bytes(urls: list[str], *, timeout: float = 3.0,
                              max_urls: int = 10) -> int | None:
    unique: list[str] = []
    seen: set[str] = set()
    for url in urls:
        if isinstance(url, str) and url and url not in seen:
            seen.add(url)
            unique.append(url)
        if len(unique) >= max_urls:
            break
    if not unique:
        return None
    try:
        async with shared_client(
            timeout=httpx.Timeout(timeout, connect=min(2.0, timeout)),
            follow_redirects=False, trust_env=False,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            sizes = await asyncio.gather(
                *(_head_size(client, url) for url in unique),
                return_exceptions=True,
            )
    except (httpx.HTTPError, OSError, ValueError):
        return None
    known = [size for size in sizes if isinstance(size, int) and size > 0]
    return sum(known) if known else None


# The Reddit handler and download_media both ask for the same estimate; share
# one request (in flight or answered moments ago) instead of fetching twice.
_REDDIT_ESTIMATES: dict[str, tuple[float, asyncio.Future]] = {}
REDDIT_ESTIMATE_TTL = 30.0


async def estimate_reddit_media_bytes(link: PostLink, *, timeout: float = 4.0) -> int | None:
    """Fetch the public Reddit JSON only to estimate the media total."""
    if link.platform != "reddit" or not link.post_id:
        return None
    now = time.monotonic()
    for key, (stamp, _) in list(_REDDIT_ESTIMATES.items()):
        if now - stamp > REDDIT_ESTIMATE_TTL:
            _REDDIT_ESTIMATES.pop(key, None)
    entry = _REDDIT_ESTIMATES.get(link.post_id)
    if entry is not None and entry[1].get_loop() is asyncio.get_running_loop():
        return await asyncio.shield(entry[1])
    future: asyncio.Future = asyncio.get_running_loop().create_future()
    _REDDIT_ESTIMATES[link.post_id] = (now, future)
    try:
        result = await _estimate_reddit_media_bytes(link, timeout=timeout)
    except BaseException:
        _REDDIT_ESTIMATES.pop(link.post_id, None)
        future.set_result(None)
        raise
    future.set_result(result)
    return result


async def _estimate_reddit_media_bytes(link: PostLink, *, timeout: float) -> int | None:
    if json_blocked():
        return None
    try:
        from .direct_providers import reddit_media_urls, remember_reddit_media

        async with shared_client(
            timeout=httpx.Timeout(timeout, connect=min(2.0, timeout)),
            follow_redirects=False, trust_env=False,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            response = await client.get(
                f"https://www.reddit.com/comments/{link.post_id}.json",
                params={"raw_json": "1"},
            )
            note_response(response)
            response.raise_for_status()
            payload = response.json()
        data = payload[0]["data"]["children"][0]["data"]
        media = reddit_media_urls(data)
        remember_reddit_media(link.post_id, media)
        urls = [url for url, _kind in media]
    except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError):
        return None
    return await estimate_urls_bytes(urls, timeout=timeout)
