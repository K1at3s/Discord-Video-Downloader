"""Render an X post like a tweet shared to a story."""

from __future__ import annotations

import asyncio
import functools
import io
import logging
import re
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .http import shared_client
from .trace import staged

LOG = logging.getLogger(__name__)
# X post metadata is needed twice for one delivery (card + direct download).
# The normalize pass merges several public APIs, so reuse the result briefly.
_X_POST_CACHE: dict[str, tuple[float, dict, bool]] = {}
X_POST_CACHE_TTL = 45.0
# In-flight lookups, so the card and the direct downloader share one fetch.
_X_POST_INFLIGHT: dict[tuple[str, bool], asyncio.Future] = {}
# cdn.syndication.twimg.com often answers 403 for every request from one IP;
# after a few such answers skip it for a while instead of paying the round trip.
SYNDICATION_MAX_FAILURES = 3
SYNDICATION_COOLDOWN = 600.0
_SYNDICATION_STATE = {"failures": 0, "disabled_until": 0.0}
# Once one primary source answered, wait at most this long for the slower ones.
PRIMARY_SOFT_DEADLINE = 0.8


def syndication_allowed() -> bool:
    return time.monotonic() >= _SYNDICATION_STATE["disabled_until"]


def _syndication_result(ok: bool, status: int | None = None) -> None:
    if ok:
        _SYNDICATION_STATE["failures"] = 0
        _SYNDICATION_STATE["disabled_until"] = 0.0
        return
    if status not in (401, 403, 429):
        return
    _SYNDICATION_STATE["failures"] += 1
    if _SYNDICATION_STATE["failures"] >= SYNDICATION_MAX_FAILURES:
        _SYNDICATION_STATE["failures"] = 0
        _SYNDICATION_STATE["disabled_until"] = time.monotonic() + SYNDICATION_COOLDOWN
        LOG.info("X Syndication disabled for %.0f s after repeated %s", SYNDICATION_COOLDOWN, status)


def _cached_post(post_id: str, *, enrich_quotes: bool) -> dict | None:
    entry = _X_POST_CACHE.get(post_id)
    if entry is None:
        return None
    stamp, post, enriched = entry
    if time.monotonic() - stamp > X_POST_CACHE_TTL:
        _X_POST_CACHE.pop(post_id, None)
        return None
    # A cheap non-enriched result cannot satisfy a caller that wants quotes.
    return post if enriched or not enrich_quotes else None


def _remember_post(post_id: str, post: dict, *, enrich_quotes: bool) -> None:
    now = time.monotonic()
    for key, (stamp, _, _) in list(_X_POST_CACHE.items()):
        if now - stamp > X_POST_CACHE_TTL:
            _X_POST_CACHE.pop(key, None)
    _X_POST_CACHE[post_id] = (now, post, enrich_quotes)


@functools.lru_cache(maxsize=32)
def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [r"C:\Windows\Fonts\segoeuib.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
        if bold else [r"C:\Windows\Fonts\segoeui.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    )
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int, max_lines: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        words = paragraph.split()
        current = ""
        for word in words:
            candidate = (current + " " + word).strip()
            if draw.textlength(candidate, font=font) <= max_width:
                current = candidate
            else:
                if current:
                    lines.append(current)
                current = word
                while draw.textlength(current, font=font) > max_width and len(current) > 1:
                    cut = len(current) - 1
                    while cut > 1 and draw.textlength(current[:cut], font=font) > max_width:
                        cut -= 1
                    lines.append(current[:cut])
                    current = current[cut:]
            if len(lines) >= max_lines:
                break
        if len(lines) >= max_lines:
            break
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
    if len(lines) == max_lines and len(text) > sum(len(line) for line in lines) + max_lines:
        lines[-1] = lines[-1].rstrip(" .") + "…"
    return lines


def _count(value: object) -> str:
    if value is None:
        return "—"
    try:
        number = int(value or 0)
    except (ValueError, TypeError):
        return "—"
    if number < 1_000:
        return str(number)

    millions = number / 1_000_000
    if millions >= 1:
        rounded_m = round(millions)
        if abs(millions - rounded_m) < 0.05 or millions >= 100:
            label = f"{int(rounded_m)}M"
        else:
            label = f"{millions:.1f}".rstrip("0").rstrip(".") + "M"
        return label

    rounded_k = round(number / 1_000)
    if rounded_k >= 1_000:
        return "1M"
    return f"{int(rounded_k)}K"


def _metric(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, dict):
        for key in ("count", "value", "view_count", "views"):
            if key in value:
                metric = _metric(value.get(key))
                if metric is not None:
                    return metric
        return None
    if isinstance(value, str):
        value = value.strip().replace(",", "")
        if value in {"", "—", "-"}:
            return None
    try:
        number = int(float(value))
    except (ValueError, TypeError):
        return None
    return number if number >= 0 else None


def _first_metric(*values: object) -> int | None:
    for value in values:
        metric = _metric(value)
        if metric is not None:
            return metric
    return None


def normalize_vxtwitter(data: dict, *, include_quote: bool = True) -> dict | None:
    """Translate VXTwitter's public response into the card/media schema."""
    text = data.get("text")
    if not isinstance(text, str) or not text:
        return None
    media = []
    for item in (data.get("media_extended") or [])[:10]:
        if isinstance(item, dict) and isinstance(item.get("url"), str):
            media.append({"url": item["url"], "type": "video" if item.get("type") == "video" else "photo"})
    if not media:
        for url in (data.get("mediaURLs") or [])[:10]:
            if isinstance(url, str):
                media.append({"url": url, "type": "video" if ".mp4" in url else "photo"})
    date = data.get("date") or ""
    epoch = data.get("date_epoch")
    if isinstance(epoch, (int, float)):
        date = datetime.fromtimestamp(epoch, UTC).isoformat()
    elif isinstance(epoch, str) and epoch.isdigit():
        date = datetime.fromtimestamp(int(epoch), UTC).isoformat()
    quote = data.get("qrt")
    return {
        "id": data.get("tweetID") or data.get("id_str") or data.get("id"),
        "text": text,
        "author": {"name": data.get("user_name") or data.get("name"),
                   "screen_name": data.get("user_screen_name") or data.get("screen_name"),
                   "avatar_url": data.get("user_profile_image_url") or data.get("avatar_url"),
                   "verified": data.get("user_blue_verified") is True or data.get("user_verified") is True or data.get("verified") is True},
        "created_at": date,
        "replies": _first_metric(data.get("replies"), data.get("reply_count"), data.get("conversation_count")),
        "reposts": _first_metric(data.get("retweets"), data.get("reposts"), data.get("retweet_count")),
        "likes": _first_metric(data.get("likes"), data.get("favorite_count")),
        "views": _first_metric(data.get("views"), data.get("view_count")),
        "media": {"all": media},
        "sensitive": data.get("possibly_sensitive"),
        "reply_to": data.get("replyingToID") or data.get("in_reply_to_status_id_str") or data.get("in_reply_to_status_id"),
        "quote": normalize_vxtwitter(quote, include_quote=False) if include_quote and isinstance(quote, dict) else None,
    }


def normalize_syndication(data: dict, *, depth: int = 0) -> dict | None:
    """Translate X's public embed response, including verification and quotes."""
    text = data.get("text")
    if not isinstance(text, str) or not text:
        return None
    user = data.get("user") or {}
    if not isinstance(user, dict):
        user = {}
    media = []
    for item in (data.get("mediaDetails") or [])[:10]:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        url = item.get("media_url_https") or item.get("media_url")
        if kind in {"video", "animated_gif"}:
            formats = (item.get("video_info") or {}).get("variants") or []
            options = [part for part in formats if isinstance(part, dict) and part.get("content_type") == "video/mp4" and part.get("url")]
            options.sort(key=lambda part: part.get("bitrate") or 0, reverse=True)
            if options:
                url = options[0]["url"]
        if isinstance(url, str):
            media.append({"url": url, "type": "video" if kind in {"video", "animated_gif"} else "photo"})
    quote = data.get("quoted_tweet")
    return {
        "id": data.get("id_str") or data.get("id"),
        "text": text,
        "author": {"name": user.get("name"), "screen_name": user.get("screen_name"),
                   "avatar_url": user.get("profile_image_url_https") or user.get("profile_image_url"),
                   "verified": user.get("is_blue_verified") is True or user.get("verified") is True},
        "created_at": data.get("created_at"),
        "replies": _first_metric(data.get("conversation_count"), data.get("reply_count"), data.get("replies")),
        "reposts": _first_metric(data.get("retweet_count"), data.get("retweets"), data.get("reposts")),
        "likes": _first_metric(data.get("favorite_count"), data.get("likes")),
        "views": _first_metric(data.get("view_count"), data.get("views"), data.get("ext_views")),
        "media": {"all": media},
        "sensitive": data.get("possibly_sensitive"),
        "reply_to": data.get("in_reply_to_status_id_str") or data.get("in_reply_to_status_id"),
        "quote": normalize_syndication(quote, depth=depth + 1) if depth < 2 and isinstance(quote, dict) else None,
    }


def normalize_fxtwitter(data: dict, *, include_quote: bool = True) -> dict | None:
    """Translate FxTwitter/FixupX/FxEmbed-style responses into the card/media schema."""
    text = data.get("text")
    if not isinstance(text, str) or not text:
        return None
    author = data.get("author") or {}
    if not isinstance(author, dict):
        author = {}
    media_data = data.get("media") or {}
    media = []
    if isinstance(media_data, dict):
        raw_media = media_data.get("all") or []
        if isinstance(raw_media, list):
            for item in raw_media[:10]:
                if not isinstance(item, dict):
                    continue
                url = item.get("url")
                if not isinstance(url, str):
                    continue
                kind = item.get("type")
                media.append({"url": url, "type": "video" if kind in {"video", "gif"} else "photo"})
        if not media:
            for item in (media_data.get("videos") or [])[:10]:
                if isinstance(item, dict) and isinstance(item.get("url"), str):
                    media.append({"url": item["url"], "type": "video"})
            for item in (media_data.get("photos") or [])[:10]:
                if isinstance(item, dict) and isinstance(item.get("url"), str):
                    media.append({"url": item["url"], "type": "photo"})
    date = data.get("created_at") or ""
    epoch = data.get("created_timestamp")
    if isinstance(epoch, (int, float)):
        date = datetime.fromtimestamp(epoch, UTC).isoformat()
    elif isinstance(epoch, str) and epoch.isdigit():
        date = datetime.fromtimestamp(int(epoch), UTC).isoformat()
    quote = data.get("quote")
    verification = author.get("verification") if isinstance(author.get("verification"), dict) else {}
    verified = (author.get("verified") is True or author.get("is_blue_verified") is True
                or verification.get("verified") is True)
    return {
        "id": data.get("id") or data.get("tweetID") or data.get("id_str"),
        "text": text,
        "author": {"name": author.get("name") or data.get("user_name"),
                   "screen_name": author.get("screen_name") or data.get("user_screen_name"),
                   "avatar_url": author.get("avatar_url") or data.get("user_profile_image_url"),
                   "verified": verified},
        "created_at": date,
        "replies": _first_metric(data.get("replies"), data.get("reply_count"), data.get("conversation_count")),
        "reposts": _first_metric(data.get("retweets"), data.get("reposts"), data.get("retweet_count"), data.get("quotes")),
        "likes": _first_metric(data.get("likes"), data.get("favorite_count")),
        "views": _first_metric(data.get("views"), data.get("view_count")),
        "media": {"all": media},
        "sensitive": data.get("possibly_sensitive"),
        "reply_to": data.get("replying_to_status") or data.get("in_reply_to_status_id_str"),
        "quote": normalize_fxtwitter(quote, include_quote=False) if include_quote and isinstance(quote, dict) else None,
    }


def is_sensitive(post: dict) -> bool:
    """True when X marks the post, or a post quoted on its card, as sensitive."""
    node: object = post
    for _ in range(3):
        if not isinstance(node, dict):
            return False
        if node.get("sensitive") is True:
            return True
        node = node.get("quote")
    return False


def _merge_post(base: dict | None, extra: dict | None) -> dict | None:
    if base is None:
        return extra
    if extra is None:
        return base
    merged = dict(base)
    for key in ("id", "text", "created_at", "reply_to"):
        if not merged.get(key) and extra.get(key):
            merged[key] = extra[key]
    base_author = dict(base.get("author") or {})
    extra_author = extra.get("author") or {}
    for key in ("name", "screen_name", "avatar_url"):
        if not base_author.get(key) and extra_author.get(key):
            base_author[key] = extra_author[key]
    if not base_author.get("verified") and extra_author.get("verified"):
        base_author["verified"] = True
    merged["author"] = base_author
    for key in ("replies", "reposts", "likes", "views"):
        if _metric(merged.get(key)) is None and _metric(extra.get(key)) is not None:
            merged[key] = extra.get(key)
    base_media = (base.get("media") or {}).get("all") or []
    extra_media = (extra.get("media") or {}).get("all") or []
    if not base_media and extra_media:
        merged["media"] = {"all": extra_media}
    else:
        merged["media"] = base.get("media") or {"all": []}
    merged["sensitive"] = base.get("sensitive") is True or extra.get("sensitive") is True
    base_quote = base.get("quote") if isinstance(base.get("quote"), dict) else None
    extra_quote = extra.get("quote") if isinstance(extra.get("quote"), dict) else None
    merged_quote = _merge_post(base_quote, extra_quote)
    if merged_quote is not None:
        merged["quote"] = merged_quote
    return merged


@staged("lookup")
async def fetch_post(post_id: str, *, enrich_quotes: bool = True) -> dict | None:
    if not re.fullmatch(r"\d{5,25}", post_id):
        return None
    cached = _cached_post(post_id, enrich_quotes=enrich_quotes)
    if cached is not None:
        return cached
    # An enriched lookup in flight also satisfies a plain one.
    keys = [(post_id, True)] if enrich_quotes else [(post_id, False), (post_id, True)]
    for key in keys:
        pending = _X_POST_INFLIGHT.get(key)
        if pending is not None:
            return await asyncio.shield(pending)
    key = (post_id, enrich_quotes)
    future: asyncio.Future = asyncio.get_running_loop().create_future()
    _X_POST_INFLIGHT[key] = future
    try:
        result = await _fetch_post_uncached(post_id, enrich_quotes=enrich_quotes)
    except BaseException:
        # Waiters treat a failed or cancelled leader as "no metadata".
        if not future.done():
            future.set_result(None)
        raise
    else:
        future.set_result(result)
        return result
    finally:
        _X_POST_INFLIGHT.pop(key, None)


async def _fetch_post_uncached(post_id: str, *, enrich_quotes: bool) -> dict | None:
    primary_sources = tuple(
        source for source in (
            ("X Syndication", "https://cdn.syndication.twimg.com/tweet-result"),
            ("VxTwitter", f"https://api.vxtwitter.com/i/status/{post_id}"),
            ("FxEmbed v2", f"https://api.fxtwitter.com/2/status/{post_id}"),
        )
        if source[0] != "X Syndication" or syndication_allowed()
    )
    fallback_sources = (
        ("FxEmbed", f"https://api.fxtwitter.com/status/{post_id}"),
        ("FxEmbed i", f"https://api.fxtwitter.com/i/status/{post_id}"),
        ("FixupX v2", f"https://api.fixupx.com/2/status/{post_id}"),
        ("FixupX", f"https://api.fixupx.com/status/{post_id}"),
        ("ReactTweet", f"https://react-tweet.vercel.app/api/tweet/{post_id}"),
    )
    merged: dict | None = None
    # FxEmbed requires an identifying User-Agent for its public API.
    async with shared_client(timeout=10, follow_redirects=False, trust_env=False,
                            headers={"User-Agent": "DiscordVideoBot/1.0"}) as client:
        async def _query(name: str, url: str) -> dict | None:
            try:
                params = {"id": post_id, "token": "0", "lang": "tr"} if name == "X Syndication" else None
                response = await client.get(url, params=params)
                if name == "X Syndication":
                    _syndication_result(response.is_success, response.status_code)
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    return None
                if name == "X Syndication":
                    return normalize_syndication(payload)
                if name == "VxTwitter":
                    return normalize_vxtwitter(payload)
                if name == "ReactTweet":
                    tweet = payload.get("data") if isinstance(payload.get("data"), dict) else payload
                    return normalize_syndication(tweet) if isinstance(tweet, dict) else None
                fx = payload.get("tweet") or payload.get("status") or payload
                return normalize_fxtwitter(fx) if isinstance(fx, dict) else None
            except (httpx.HTTPError, ValueError, TypeError, OverflowError, OSError) as exc:
                LOG.info("%s metadata unavailable for %s: %s", name, post_id, exc)
                return None

        for post in await _gather_soft(
            [_query(name, url) for name, url in primary_sources], PRIMARY_SOFT_DEADLINE,
        ):
            if isinstance(post, dict) and post.get("text"):
                merged = _merge_post(merged, post)

        needs_fallback = (
            merged is None
            or not merged.get("text")
            or (not enrich_quotes and not (merged.get("media") or {}).get("all"))
        )
        if needs_fallback:
            for post in await asyncio.gather(*(_query(name, url) for name, url in fallback_sources)):
                if isinstance(post, dict) and post.get("text"):
                    merged = _merge_post(merged, post)

        if merged is None:
            return None

        # Fill in missing metrics/details by merging available normalized sources.
        # Also try to enrich nested quotes from syndication if needed.
        quoted = merged.get("quote")
        quoted_id = quoted.get("id") if isinstance(quoted, dict) else None
        if (enrich_quotes and isinstance(quoted_id, str) and re.fullmatch(r"\d{5,25}", quoted_id)
                and isinstance(quoted, dict) and not quoted.get("quote") and syndication_allowed()):
            try:
                detail = await client.get("https://cdn.syndication.twimg.com/tweet-result",
                                          params={"id": quoted_id, "token": "0", "lang": "tr"})
                _syndication_result(detail.is_success, detail.status_code)
                detail.raise_for_status()
                full_quote = normalize_syndication(detail.json())
                if full_quote:
                    merged["quote"] = _merge_post(quoted, full_quote)
            except (httpx.HTTPError, ValueError, TypeError) as exc:
                LOG.info("Nested X quote unavailable for %s: %s", quoted_id, exc)
        _remember_post(post_id, merged, enrich_quotes=enrich_quotes)
        return merged


async def _gather_soft(coros: list, soft_deadline: float) -> list:
    """Like gather, but once one result has text stop waiting after ``soft_deadline``.

    Results still running at the deadline are cancelled and reported as None.
    """
    tasks = [asyncio.ensure_future(coro) for coro in coros]
    try:
        pending = set(tasks)
        deadline: float | None = None
        while pending:
            timeout = None if deadline is None else max(0.0, deadline - time.monotonic())
            done, pending = await asyncio.wait(pending, timeout=timeout,
                                               return_when=asyncio.FIRST_COMPLETED)
            if not done:
                break
            if deadline is None and any(
                not task.cancelled() and task.exception() is None
                and isinstance(task.result(), dict) and task.result().get("text")
                for task in done
            ):
                deadline = time.monotonic() + soft_deadline
        return [
            task.result() if task.done() and not task.cancelled() and task.exception() is None else None
            for task in tasks
        ]
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def fetch_thread_chain(post_id: str, *, max_items: int = 6) -> list[dict]:
    """Walk reply-to ancestors by the same author, ordered oldest to newest."""
    if not re.fullmatch(r"\d{5,25}", post_id or ""):
        return []
    cap = max(1, min(int(max_items), 15))
    chain: list[dict] = []
    seen: set[str] = set()
    current_id: str | None = post_id
    author_handle: str | None = None
    while current_id and len(chain) < cap:
        if current_id in seen or not re.fullmatch(r"\d{5,25}", str(current_id)):
            break
        seen.add(str(current_id))
        post = await fetch_post(str(current_id), enrich_quotes=False)
        if not isinstance(post, dict) or not post.get("text"):
            break
        handle = ((post.get("author") or {}).get("screen_name") or "").strip().lower()
        if author_handle is None:
            author_handle = handle or None
        elif author_handle and handle and handle != author_handle:
            break
        chain.append(post)
        parent = post.get("reply_to")
        current_id = str(parent).strip() if parent else None
    chain.reverse()
    return chain


async def _avatar(url: str | None) -> Image.Image | None:
    if not url or not re.fullmatch(r"https://pbs\.twimg\.com/[^\s]+", url):
        return None
    try:
        async with shared_client(timeout=8, follow_redirects=False, trust_env=False) as client:
            response = await client.get(url)
            response.raise_for_status()
            if len(response.content) > 2_000_000:
                return None
        image = Image.open(io.BytesIO(response.content), formats=("JPEG", "PNG", "WEBP", "GIF"))
        if image.width * image.height > 40_000_000:
            return None
        image = image.convert("RGB")
        return ImageOps.fit(image, (96, 96))
    except (httpx.HTTPError, OSError, Image.DecompressionBombError):
        return None


async def create_card(post: dict, output: Path, footer: str = "Discord Video Bot") -> None:
    from .x_story import render_story

    nodes = [post]
    current = post
    for _ in range(2):
        quoted = current.get("quote") if isinstance(current, dict) else None
        if not isinstance(quoted, dict):
            break
        nodes.append(quoted)
        current = quoted
    avatars = await asyncio.gather(*(
        _avatar((node.get("author") or {}).get("avatar_url") or
                (node.get("author") or {}).get("profile_image_url"))
        for node in nodes
    ))
    await asyncio.to_thread(render_story, post, avatars, output, footer)
