"""Reddit post text for posts the public archives do not have.

yt-dlp is asked first; it works wherever Reddit does not block the connection.
Otherwise EmbedEZ supplies the title, the maturity flag and usually the text;
Microlink is asked only for text EmbedEZ left out. Both are keyless. Microlink
allows very few free requests a day, so results are kept in the bot database.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, replace
from datetime import UTC, datetime
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

import httpx
import yt_dlp

from .http import shared_client
from .links import PostLink, parse_link
from .reddit_post import ARCTIC, USER_AGENT, RedditPost, _subreddit
from .sqlite_util import open_db

LOG = logging.getLogger(__name__)

EMBEDEZ = "https://embedez.com/api/v1/providers/combined"
EMBEDEZ_SEARCH = "https://embedez.com/api/v1/providers/search"
MICROLINK = "https://api.microlink.io/"
YTDLP_SECONDS = 8
# yt-dlp needs about 4 s to find out that Reddit blocks this connection. That
# rarely changes, so do not repeat it for every post.
YTDLP_BLOCK_SECONDS = 6 * 3600
EMBEDEZ_SECONDS = 6
MICROLINK_SECONDS = 15
TEXT_TTL = 30 * 86400
# A post without text may only mean the page was not readable this time.
EMPTY_TTL = 86400

_cache_path: Path | None = None
_ytdlp_blocked_until = 0.0


def configure_post_cache(path: Path) -> None:
    global _cache_path
    _cache_path = Path(path)


def _connect() -> sqlite3.Connection:
    db = open_db(_cache_path)
    db.execute("CREATE TABLE IF NOT EXISTS reddit_text "
               "(post_id TEXT PRIMARY KEY, payload TEXT NOT NULL, expires REAL NOT NULL)")
    return db


def _load(post_id: str, subreddit: str) -> RedditPost | None:
    if _cache_path is None:
        return None
    try:
        with closing(_connect()) as db:
            row = db.execute("SELECT payload FROM reddit_text WHERE post_id=? AND expires>?",
                             (post_id, time.time())).fetchone()
        if not row:
            return None
        data = json.loads(row[0])
        published = data.pop("published", None)
        post = RedditPost(**data, published=datetime.fromisoformat(published) if published else None)
    except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
        LOG.debug("Reddit text cache read failed: %s", exc)
        return None
    return post if post.subreddit.casefold() == subreddit.casefold() else None


def _store(post_id: str, post: RedditPost) -> None:
    if _cache_path is None:
        return
    data = asdict(post)
    data["published"] = post.published.isoformat() if post.published else None
    expires = time.time() + (TEXT_TTL if post.body else EMPTY_TTL)
    try:
        with closing(_connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO reddit_text VALUES (?, ?, ?)",
                       (post_id, json.dumps(data), expires))
    except (sqlite3.Error, OSError) as exc:
        LOG.debug("Reddit text cache write failed: %s", exc)


class _Silent:
    def debug(self, message: str) -> None:
        pass

    warning = error = debug


def _ytdlp_info(url: str) -> dict:
    options = {"quiet": True, "no_warnings": True, "logger": _Silent(), "socket_timeout": 5,
               "extractor_retries": 0, "ignore_no_formats_error": True}
    with yt_dlp.YoutubeDL(options) as ydl:
        # process=False: only the post's own fields, never the linked media.
        return ydl.extract_info(url, download=False, process=False)


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _is_block(exc: Exception) -> bool:
    """Reddit's block page, as opposed to a private or missing post."""
    # yt-dlp usually reports the page as "authentication is required"; the cause
    # shows that it got a web page where Reddit's API answers with JSON.
    cause = (getattr(exc, "exc_info", None) or (None, None))[1]
    text = str(exc).casefold()
    return isinstance(cause, json.JSONDecodeError) or ("403" in text and "blocked" in text)


async def _from_ytdlp(subreddit: str, post_id: str, url: str) -> RedditPost | None:
    global _ytdlp_blocked_until
    if time.monotonic() < _ytdlp_blocked_until:
        return None
    try:
        info = await asyncio.wait_for(asyncio.to_thread(_ytdlp_info, url), YTDLP_SECONDS)
    except Exception as exc:  # yt-dlp raises many unrelated types
        LOG.debug("Reddit text unavailable via yt-dlp: %s", type(exc).__name__)
        if _is_block(exc):
            _ytdlp_blocked_until = time.monotonic() + YTDLP_BLOCK_SECONDS
        return None
    if not isinstance(info, dict) or str(info.get("channel_id", "")).casefold() != subreddit.casefold():
        return None
    title = info.get("alt_title") or info.get("title")
    age_limit = info.get("age_limit")
    if not isinstance(title, str) or age_limit not in (0, 18):
        return None
    body = info.get("description") or ""
    if body in {"[removed]", "[deleted]"}:
        body = ""
    timestamp = info.get("timestamp")
    published = datetime.fromtimestamp(timestamp, UTC) if isinstance(timestamp, (int, float)) else None
    return RedditPost(title, str(body).strip(), subreddit, str(info.get("uploader") or ""), url,
                      published, _count(info.get("like_count")), _count(info.get("comment_count")),
                      over_18=age_limit == 18)


# On link posts EmbedEZ describes the linked site instead of quoting the post,
# and closes with that site's address as both target and label.
_SITE_PREVIEW = re.compile(r'<a href="https?://(?:www\.)?([^"/]+)[^"]*">\s*(?:https?://)?(?:www\.)?\1[^<]*</a>\s*$')


async def _from_embedez(client: httpx.AsyncClient, subreddit: str, url: str) -> RedditPost | None:
    """Title, author, maturity flag and, when offered, the text.

    Anything unexpected means unknown.
    """
    try:
        response = await client.get(EMBEDEZ, params={"q": url},
                                    timeout=httpx.Timeout(EMBEDEZ_SECONDS, connect=4))
        response.raise_for_status()
        preview = response.json()["data"]["preview"]
        # The first line is sometimes plain and sometimes wraps both names in links.
        first, _, title = preview["title"].partition("<br>")
        head = re.fullmatch(r"Posted in r/([A-Za-z0-9_]+) by u/([A-Za-z0-9_-]+)",
                            re.sub(r"<[^>]+>", "", first))
        adult = preview["adult"]
        markup = preview.get("description")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if not head or not title.strip() or not isinstance(adult, bool) or head[1].casefold() != subreddit.casefold():
        return None
    body = "" if not isinstance(markup, str) or _SITE_PREVIEW.search(markup) else _plain_text(markup)
    return RedditPost(unescape(title).strip(), body, subreddit, head[2], url, over_18=adult)


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "li":
            self.parts.append("\n- ")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"p", "ul", "ol", "pre", "blockquote", "h1", "h2", "h3", "h4", "table", "tr"}:
            self.parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        if tag == "br":
            self.parts.append("\n")


def _plain_text(markup: str) -> str:
    # The source already puts a newline after each <br> and between blocks.
    parser = _Text()
    parser.feed(markup.replace("<br>\n", "\n").replace("<br>", "\n"))
    parser.close()
    lines = [line.rstrip() for line in "".join(parser.parts).splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


async def _microlink_text(client: httpx.AsyncClient, url: str) -> str | None:
    """Post text, "" for a post without any, None when the lookup failed."""
    try:
        response = await client.get(MICROLINK, params={
            "url": url, "data.body.selector": "article > div.md", "data.body.attr": "html"})
        response.raise_for_status()
        payload = response.json()
        if payload.get("status") != "success":
            return None
        markup = payload["data"].get("body")
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return _plain_text(markup) if isinstance(markup, str) else ""


async def resolve_share_link(client: httpx.AsyncClient, link: PostLink,
                             subreddit: str) -> PostLink | None:
    """Turn an app share link (/r/<name>/s/<code>) into the post it points to."""
    async def from_reddit() -> str | None:
        # The redirect target is only read, never followed.
        response = await client.get(link.url)
        return response.headers.get("location") if response.is_redirect else None

    async def from_embedez() -> str | None:
        response = await client.get(EMBEDEZ_SEARCH, params={"q": link.url})
        response.raise_for_status()
        return response.json()["data"]["originalUrl"]

    for route in (from_reddit, from_embedez):
        try:
            target = await route()
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            LOG.debug("Reddit share link lookup failed: %s", type(exc).__name__)
            continue
        found = parse_link(target) if isinstance(target, str) else None
        if (found and found.platform == "reddit" and found.post_id
                and (_subreddit(found) or "").casefold() == subreddit.casefold()):
            return found
    return None


async def resolve_bare_link(client: httpx.AsyncClient, link: PostLink) -> PostLink | None:
    """Find the community of a post link that lacks it (redd.it/<id>, /gallery/<id>)."""
    match = re.search(r"(?:/comments/|/gallery/|redd\.it/)([a-z0-9]+)", link.url, re.IGNORECASE)
    post_id = link.post_id or (match.group(1) if match else None)
    if not post_id:
        return None

    async def from_archive() -> str:
        response = await client.get(f"{ARCTIC}/api/posts/ids", params={"ids": post_id})
        response.raise_for_status()
        row = response.json()["data"][0]
        return f"https://www.reddit.com/r/{row['subreddit']}/comments/{row['id']}/"

    async def from_embedez() -> str:
        response = await client.get(EMBEDEZ_SEARCH, params={
            "q": f"https://www.reddit.com/comments/{post_id}/"})
        response.raise_for_status()
        return response.json()["data"]["originalUrl"]

    for route in (from_archive, from_embedez):
        try:
            target = await route()
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
            LOG.debug("Reddit post lookup failed: %s", type(exc).__name__)
            continue
        found = parse_link(target) if isinstance(target, str) else None
        if found and found.platform == "reddit" and found.post_id == post_id and _subreddit(found):
            return found
    return None


async def cached_post(link: PostLink, subreddit: str) -> RedditPost | None:
    if not link.post_id:
        return None
    return await asyncio.to_thread(_load, link.post_id, subreddit)


async def fetch_fallback(link: PostLink, subreddit: str) -> RedditPost | None:
    post_id = link.post_id
    if not post_id:
        return None
    url = f"https://www.reddit.com/r/{subreddit}/comments/{post_id}/"
    post = await _from_ytdlp(subreddit, post_id, url)
    if post:
        await asyncio.to_thread(_store, post_id, post)
        return post
    async with shared_client(timeout=httpx.Timeout(MICROLINK_SECONDS, connect=4),
                             follow_redirects=False, trust_env=False, retries=2,
                             headers={"User-Agent": USER_AGENT}) as client:
        # Without a maturity flag the bot refuses the post, so do not spend a
        # Microlink request on it.
        post = await _from_embedez(client, subreddit, url)
        if post is None:
            return None
        if not post.body:
            body = await _microlink_text(client, url)
            if body is None:
                return post
            post = replace(post, body=body)
    await asyncio.to_thread(_store, post_id, post)
    return post
