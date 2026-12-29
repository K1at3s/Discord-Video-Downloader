"""Full public Reddit post text from public archives, then fallbacks."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx

from .http import shared_client
from .links import PostLink, parse_link
from .race import first_success
from .trace import staged

ARCTIC = "https://arctic-shift.photon-reddit.com"
PULLPUSH = "https://api.pullpush.io/reddit/search/submission/"
# Connections here either open within about a second or are dropped, so give up
# early and reconnect: a longer wait would use up ARCHIVE_SECONDS.
TIMEOUT = httpx.Timeout(8, connect=2)
ARCHIVE_SECONDS = 6
SHARE_LINK_SECONDS = 12
USER_AGENT = "DiscordMediaBot/1.0 (public Reddit post text)"


@dataclass(frozen=True)
class RedditPost:
    title: str
    body: str
    subreddit: str
    author: str
    url: str
    published: datetime | None = None
    score: int | None = None
    comments: int | None = None
    is_self: bool | None = None
    over_18: bool | None = None

    @property
    def local_time(self) -> str | None:
        if self.published is None:
            return None
        return self.published.astimezone(timezone(timedelta(hours=3))).strftime("%d.%m.%Y %H:%M")


def _subreddit(link: PostLink) -> str | None:
    match = re.search(r"^/r/([A-Za-z0-9_]+)(?:/|$)", urlsplit(link.url).path, re.IGNORECASE)
    return match.group(1) if match else None


def _archive_post(data: object, subreddit: str, post_id: str) -> RedditPost | None:
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    for row in rows:
        if not isinstance(row, dict) or row.get("id") != post_id:
            continue
        if str(row.get("subreddit", "")).casefold() != subreddit.casefold():
            continue
        title = row.get("title")
        body = row.get("selftext") or ""
        if not isinstance(title, str) or not isinstance(body, str):
            continue
        if body in {"[removed]", "[deleted]"}:
            body = ""
        raw_url = f"https://www.reddit.com/r/{subreddit}/comments/{post_id}/"
        timestamp = row.get("created_utc")
        published = None
        if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool):
            try:
                published = datetime.fromtimestamp(timestamp, UTC)
            except (OSError, OverflowError, ValueError):
                published = None
        score = row.get("score") if isinstance(row.get("score"), int) else None
        comments = row.get("num_comments") if isinstance(row.get("num_comments"), int) else None
        is_self = row.get("is_self") if isinstance(row.get("is_self"), bool) else None
        if is_self is None and isinstance(row.get("url"), str):
            target_path = urlsplit(row["url"]).path
            is_self = bool(re.search(rf"/comments/{re.escape(post_id)}(?:/|$)", target_path, re.IGNORECASE))
        over_18 = row.get("over_18") if isinstance(row.get("over_18"), bool) else None
        return RedditPost(title, body.strip(), subreddit, str(row.get("author") or ""),
                          raw_url, published, score, comments, is_self, over_18)
    return None


@staged("lookup")
async def fetch_reddit_post(link: PostLink, title_hint: str | None = None) -> RedditPost | None:
    from .reddit_fallback import cached_post, fetch_fallback, resolve_bare_link, resolve_share_link
    headers = {"User-Agent": USER_AGENT}
    subreddit = _subreddit(link)
    if not subreddit:
        async with shared_client(timeout=TIMEOUT, follow_redirects=False, trust_env=False,
                                 headers=headers, retries=2) as client:
            try:
                link = await asyncio.wait_for(resolve_bare_link(client, link), SHARE_LINK_SECONDS)
            except TimeoutError:
                link = None
        subreddit = _subreddit(link) if link else None
        if not subreddit:
            return None
    if not link.post_id:
        async with shared_client(timeout=TIMEOUT, follow_redirects=False, trust_env=False,
                                 headers=headers, retries=2) as client:
            try:
                link = await asyncio.wait_for(
                    resolve_share_link(client, link, subreddit), SHARE_LINK_SECONDS) or link
            except TimeoutError:
                pass
    cached = await cached_post(link, subreddit)
    if cached:
        return cached
    async with shared_client(timeout=TIMEOUT, follow_redirects=False,
                                 trust_env=False, headers=headers, retries=2) as client:
        async def archive(route: str) -> RedditPost | None:
            try:
                if route == "arctic":
                    post_id = link.post_id
                    if not post_id:
                        response = await client.get(f"{ARCTIC}/api/short_links",
                                                    params={"paths": urlsplit(link.url).path})
                        response.raise_for_status()
                        for row in response.json().get("data") or []:
                            resolved = row.get("resolved_path") if isinstance(row, dict) else None
                            candidate = parse_link(f"https://www.reddit.com{resolved}") if isinstance(resolved, str) else None
                            if candidate and (_subreddit(candidate) or "").casefold() == subreddit.casefold():
                                post_id = candidate.post_id
                                break
                    if not post_id:
                        return None
                    response = await client.get(f"{ARCTIC}/api/posts/ids", params={"ids": post_id})
                    response.raise_for_status()
                    return _archive_post(response.json(), subreddit, post_id)

                if not link.post_id and not title_hint:
                    return None
                params = {"ids": link.post_id} if link.post_id else {
                    "q": title_hint, "subreddit": subreddit, "size": "20"}
                response = await client.get(PULLPUSH, params=params)
                response.raise_for_status()
                rows = response.json().get("data") or []
                expected = " ".join(title_hint.split()).casefold() if title_hint else None
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    if expected and " ".join(str(row.get("title") or "").split()).casefold() != expected:
                        continue
                    post_id = row.get("id")
                    if isinstance(post_id, str):
                        post = _archive_post({"data": [row]}, subreddit, post_id)
                        if post and (not link.post_id or post_id == link.post_id):
                            return post
            except (httpx.HTTPError, ValueError, TypeError, AttributeError):
                return None
            return None

        try:
            post = await asyncio.wait_for(
                first_success(("arctic", "pullpush"), archive, stagger=0, parallel=2), ARCHIVE_SECONDS)
        except TimeoutError:
            post = None
    if post:
        return post
    return await fetch_fallback(link, subreddit)
