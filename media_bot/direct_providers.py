"""Platform-specific fallback routes independent of yt-dlp/gallery-dl."""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from .http import error_text, shared_client
from .limits import MAX_MEDIA_ITEMS
from .links import PostLink, parse_link
from .reddit_block import json_blocked, note_response
from .x_card import fetch_post

LOG = logging.getLogger(__name__)
LIMIT = MAX_MEDIA_ITEMS
# The bot estimates Reddit media sizes right before downloading; keep the JSON
# result briefly so the download does not fetch the same post a second time.
_REDDIT_MEDIA_CACHE: dict[str, tuple[float, list[tuple[str, str]]]] = {}
REDDIT_CACHE_TTL = 60.0


def remember_reddit_media(post_id: str, urls: list[tuple[str, str]]) -> None:
    now = time.monotonic()
    for key, (stamp, _) in list(_REDDIT_MEDIA_CACHE.items()):
        if now - stamp > REDDIT_CACHE_TTL:
            _REDDIT_MEDIA_CACHE.pop(key, None)
    _REDDIT_MEDIA_CACHE[post_id] = (now, urls)


def cached_reddit_media(post_id: str) -> list[tuple[str, str]] | None:
    entry = _REDDIT_MEDIA_CACHE.get(post_id)
    if entry is None:
        return None
    stamp, urls = entry
    if time.monotonic() - stamp > REDDIT_CACHE_TTL:
        _REDDIT_MEDIA_CACHE.pop(post_id, None)
        return None
    return urls
USER_AGENT = "DiscordMediaBot/1.0 (public post media; contact server administrator)"
MEDIA_HOSTS = {
    "gendownload": ("gendownload.com",),
    "indown": ("indown.net", "snapcdn.app", "rapidcdn.app", "cdninstagram.com", "fbcdn.net"),
    "tiktokio": ("tiktokio.com", "tiktokcdn.com", "tiktokcdn-us.com", "tiktokcdn-eu.com", "tiktokv.com", "byteoversea.com"),
    "rapidsave": ("rapidsave.com", "redd.it", "redditmedia.com"),
    "btch": ("btch-downloader-api-green.vercel.app",),
    "vette": ("socialdownloader.space",),
    "x": ("twimg.com",),
    "reddit": ("redd.it", "redditmedia.com"),
    "tiktok": ("tikwm.com", "tiktokcdn.com", "tiktokcdn-us.com", "tiktokcdn-eu.com", "tiktokv.com", "tiktok.com", "byteoversea.com"),
    "facebook": ("fbcdn.net", "fbsbx.com", "facebook.com"),
    "instagram": ("cdninstagram.com", "fbcdn.net", "instagram.com"),
    "streamable": ("streamable.com",),
    "douyin": ("douyin.com", "douyinvod.com", "douyinpic.com", "byteimg.com", "byteoversea.com", "snssdk.com"),
    "ssstik": ("tikcdn.io",),
    "snaptik": ("snaptik.app", "rapidcdn.app", "tiktokcdn.com", "tiktokcdn-us.com",
                "tiktokcdn-eu.com", "tiktokv.com", "byteoversea.com"),
    "fastdl": ("snapcdn.app", "rapidcdn.app", "cdninstagram.com", "fbcdn.net"),
    "threadster": ("acxcdn.com", "cdninstagram.com", "fbcdn.net"),
    "ctweb": ("cdninstagram.com", "fbcdn.net"),
    "tvd": ("twimg.com",),
    "savetwt": ("savetwt.com",),
    "snapsave": ("rapidcdn.app", "snapcdn.app"),
    "tweeload": ("acxcdn.com", "twimg.com"),
    "x2twitter": ("snapcdn.app", "rapidcdn.app", "twimg.com"),
    "lovethreads": ("snapcdn.app", "rapidcdn.app", "cdninstagram.com", "fbcdn.net"),
    "tikdownloader": ("snapcdn.app", "rapidcdn.app", "tiktokcdn.com", "tiktokcdn-us.com",
                      "tiktokcdn-eu.com", "tokcdn.com", "tiktokv.com", "byteoversea.com",
                      "zjcdn.com", "douyinvod.com", "douyinpic.com"),
    "savetik": ("snapcdn.app", "rapidcdn.app", "tiktokcdn.com", "tiktokcdn-us.com",
                "tiktokcdn-eu.com", "tokcdn.com", "tiktokv.com", "byteoversea.com",
                "zjcdn.com", "douyinvod.com", "douyinpic.com"),
    "getfvid": ("fbcdn.net", "fbsbx.com"),
    "facebed": ("fbcdn.net", "fbsbx.com", "facebed.com"),
    "tnktok": ("tnktok.com", "tiktokcdn.com", "tiktokcdn-us.com", "tiktokcdn-eu.com",
               "tiktokv.com", "tiktok.com", "byteoversea.com"),
    "redditdownloader": ("redditdownloader.com", "acxcdn.com", "redd.it", "redditmedia.com"),
    "streamabledl": ("streamable.com",),
    "snapdouyin": ("douyinvod.com", "douyinpic.com", "douyin.com"),
    "weibovideo": ("weibocdn.com", "sinaimg.cn", "snssdk.com", "douyinvod.com", "douyin.com", "byteimg.com"),
    "threads": ("fbcdn.net", "cdninstagram.com", "threads.com"),
    "weibo": ("sinaimg.cn", "weibocdn.com", "weibo.com"),
    "spotify": ("scdn.co",),
    "bluesky": ("cdn.bsky.app", "cdn.bsky.social"),
    "pinterest": ("pinimg.com",),
    "savepin": ("pinimg.com", "savepin.app"),
    "vimeo": ("vimeocdn.com", "vimeo.com"),
    "twitch": ("twitchcdn.net", "twitch.tv", "cloudfront.net"),
    "tumblr": ("media.tumblr.com", "tumblr.com"),
    "snapchat": ("sc-cdn.net", "snapchat.com"),
    "loom": ("cdn.loom.com", "loom.com"),
    "bilibili": ("bilivideo.com", "bilivideo.cn", "hdslb.com", "akamaized.net"),
}


def allowed_media_url(url: str, platform: str) -> bool:
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        return (parsed.scheme == "https" and not parsed.username and not parsed.password
                and parsed.port in {None, 443}
                and any(host == domain or host.endswith("." + domain) for domain in MEDIA_HOSTS.get(platform, ())))
    except ValueError:
        return False


def _suffix(url: str, kind: str) -> str:
    suffix = Path(urlsplit(url).path).suffix.lower()
    if suffix in {".mp4", ".mov", ".webm", ".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        return suffix
    return ".mp4" if kind == "video" else ".jpg"


def _looks_like_media(path: Path, head: bytes) -> bool:
    """Reject HLS playlists and other text saved under a media extension.

    Some extractors return an ``.m3u8`` playlist (plain text) that is streamed
    into an ``.mp4`` file; Discord then shows an empty or broken video.
    """
    if head.lstrip().startswith(b"#EXTM3U"):
        return False
    suffix = path.suffix.lower()
    if suffix in {".mp4", ".m4v", ".mov", ".m4a"}:
        return head[4:8] == b"ftyp" or head[4:8] in {b"moov", b"mdat", b"wide", b"free"}
    if suffix in {".webm", ".mkv"}:
        return head[:4] == b"\x1aE\xdf\xa3"
    return True


async def _stream(client: httpx.AsyncClient, url: str, platform: str, output: Path, max_bytes: int) -> bool:
    for _ in range(4):
        if not allowed_media_url(url, platform):
            return False
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
        headers = None
        if host.endswith("weibocdn.com") or host.endswith("sinaimg.cn"):
            headers = {"Referer": "https://weibo.com/"}
        elif host.endswith("douyinvod.com") or host.endswith("snssdk.com"):
            headers = {"Referer": "https://www.douyin.com/"}
        elif host.endswith("bilivideo.com") or host.endswith("bilivideo.cn") or host.endswith("hdslb.com"):
            headers = {"Referer": "https://www.bilibili.com/"}
        elif host.endswith("vimeocdn.com"):
            headers = {"Referer": "https://vimeo.com/"}
        async with client.stream("GET", url, headers=headers, follow_redirects=False) as response:
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    return False
                url = urljoin(url, location)
                continue
            response.raise_for_status()
            content_type = response.headers.get("content-type", "").lower()
            if content_type.startswith(("text/", "application/json")):
                return False
            content_length = response.headers.get("content-length", "")
            if content_length.isdecimal() and int(content_length) > max_bytes:
                return False
            size = 0
            first = b""
            head = b""
            with output.open("wb") as file:
                async for chunk in response.aiter_bytes(64 * 1024):
                    if not first:
                        head = chunk[:32]
                        first = chunk[:256].lstrip()
                        sniff = first.lower()
                        if sniff.startswith((b"<!doctype", b"<html", b"<head", b"<body", b"{", b"[")):
                            file.close()
                            output.unlink(missing_ok=True)
                            return False
                    size += len(chunk)
                    if size > max_bytes:
                        file.close()
                        output.unlink(missing_ok=True)
                        return False
                    file.write(chunk)
            if size and _looks_like_media(output, head):
                return True
            output.unlink(missing_ok=True)
            return False
    return False


async def _stream_items(client: httpx.AsyncClient, urls: list[tuple[str, str]], platform: str,
                        folder: Path, max_bytes: int, prefix: str) -> int:
    """Stream gallery items concurrently; return how many files were usable."""
    items = urls[:LIMIT]
    if len(items) <= 1:
        count = 0
        for index, (url, kind) in enumerate(items, 1):
            output = folder / f"{prefix}_{index}{_suffix(url, kind)}"
            if await _stream(client, url, platform, output, max_bytes):
                count += 1
        return count
    semaphore = asyncio.Semaphore(4)

    async def fetch(index: int, url: str, kind: str) -> bool:
        async with semaphore:
            output = folder / f"{prefix}_{index}{_suffix(url, kind)}"
            return await _stream(client, url, platform, output, max_bytes)

    results = await asyncio.gather(*(fetch(index, url, kind) for index, (url, kind) in enumerate(items, 1)),
                                    return_exceptions=True)
    return sum(1 for ok in results if ok is True)


async def _facebook_page(client: httpx.AsyncClient, url: str) -> str:
    for _ in range(4):
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
        if (parts.scheme != "https" or parts.username or parts.password
                or parts.port not in {None, 443}
                or not (host == "fb.watch" or host.endswith(".fb.watch")
                        or host == "facebook.com" or host.endswith(".facebook.com"))):
            raise ValueError("Facebook dışı yönlendirme")
        response = await client.get(url)
        if response.is_redirect:
            location = response.headers.get("location")
            if not location:
                raise ValueError("Geçersiz Facebook yönlendirmesi")
            url = urljoin(url, location)
            continue
        response.raise_for_status()
        return response.text[:5_000_000]
    raise ValueError("Çok fazla Facebook yönlendirmesi")


def x_media_urls(post: dict) -> list[tuple[str, str]]:
    media = post.get("media") or {}
    items = media.get("all") or [*(media.get("photos") or []), *(media.get("videos") or [])]
    if not items and isinstance(post.get("quote"), dict):
        quoted_media = post["quote"].get("media") or {}
        items = quoted_media.get("all") or [*(quoted_media.get("photos") or []), *(quoted_media.get("videos") or [])]
    urls: list[tuple[str, str]] = []
    for item in items[:LIMIT]:
        if not isinstance(item, dict):
            continue
        kind = "video" if item.get("type") in {"video", "gif"} else "photo"
        formats = [f for f in item.get("formats", []) if isinstance(f, dict) and f.get("container") == "mp4" and f.get("url")]
        formats.sort(key=lambda f: (f.get("height") or 0, f.get("bitrate") or 0), reverse=True)
        url = (formats[0]["url"] if formats else item.get("url"))
        if isinstance(url, str):
            urls.append((url, kind))
    return urls


def reddit_media_urls(data: dict) -> list[tuple[str, str]]:
    urls: list[tuple[str, str]] = []
    metadata = data.get("media_metadata") or {}
    for item in (data.get("gallery_data") or {}).get("items", [])[:LIMIT]:
        source = (metadata.get(item.get("media_id")) or {}).get("s") or {}
        url = source.get("mp4") or source.get("gif") or source.get("u")
        if url:
            urls.append((html.unescape(url), "video" if source.get("mp4") else "photo"))
    if urls:
        return urls
    direct = data.get("url_overridden_by_dest") or data.get("url")
    if isinstance(direct, str) and allowed_media_url(direct, "reddit") and re.search(r"\.(?:jpg|jpeg|png|webp|gif)(?:\?|$)", direct, re.IGNORECASE):
        return [(html.unescape(direct), "photo")]
    video = ((data.get("secure_media") or data.get("media") or {}).get("reddit_video") or {}).get("fallback_url")
    if isinstance(video, str):
        return [(video, "video")]
    return []


def tikwm_media_urls(data: dict) -> list[tuple[str, str]]:
    images = data.get("images") or []
    if images:
        return [(urljoin("https://www.tikwm.com/", url), "photo") for url in images[:LIMIT] if isinstance(url, str)]
    url = data.get("hdplay") or data.get("play")
    return [(urljoin("https://www.tikwm.com/", url), "video")] if isinstance(url, str) else []


DOUYIN_MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_5 like Mac OS X) AppleWebKit/605.1.15 "
                    "(KHTML, like Gecko) Version/16.5 Mobile/15E148 Safari/604.1")
DOUYIN_DESKTOP_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
DOUYIN_TTWID_TTL = 600.0
_douyin_ttwid_cache: tuple[float, str] | None = None


def _find_key(obj: object, key: str) -> object:
    stack: list[object] = [obj]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            if key in current:
                return current[key]
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return None


def douyin_router_media(markup: str) -> list[tuple[str, str]]:
    """Read the aweme payload embedded in the iesdouyin share page SSR data.

    The anonymous share page carries ``window._ROUTER_DATA`` with
    ``videoInfoRes.item_list[0]``; a ``ttwid`` cookie is required for the
    full payload, otherwise the page is an empty shell. Image posts
    (``/note/``) expose ``images`` instead of a ``play_addr``; the plain
    ``playwm`` address carries a watermark, the ``play`` variant does not.
    """
    match = re.search(r"window\._ROUTER_DATA\s*=\s*(\{.*?\})\s*</script>", markup, re.DOTALL)
    if not match:
        return []
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return []
    info = _find_key(data, "videoInfoRes")
    items = info.get("item_list") if isinstance(info, dict) else None
    if not isinstance(items, list) or not items or not isinstance(items[0], dict):
        return []
    item = items[0]
    images: list[tuple[str, str]] = []
    for image in (item.get("images") or [])[:LIMIT]:
        if not isinstance(image, dict):
            continue
        url_list = image.get("url_list") or []
        url = url_list[0] if url_list else image.get("url")
        if isinstance(url, str) and allowed_media_url(url, "douyin"):
            images.append((url, "photo"))
    if images:
        return images
    video = item.get("video") or {}
    play_list = ((video.get("play_addr") or {}).get("url_list") or []) if isinstance(video, dict) else []
    play = play_list[0] if play_list else None
    if isinstance(play, str):
        play = play.replace("/playwm/", "/play/")
        if allowed_media_url(play, "douyin"):
            return [(play, "video")]
    return []


async def douyin_ttwid(client: httpx.AsyncClient) -> str:
    """Mint (and briefly cache) the anonymous ttwid cookie Douyin requires."""
    global _douyin_ttwid_cache
    now = time.monotonic()
    if _douyin_ttwid_cache and now - _douyin_ttwid_cache[0] < DOUYIN_TTWID_TTL:
        return _douyin_ttwid_cache[1]
    payload = {"region": "cn", "aid": 1768, "needFparam": "0",
               "unionHost": "https://ttwid.bytedance.com", "service": "www.ixigua.com",
               "migrate_info": {"ticket": "", "src": "ucp"}, "cbUrlProtocol": "https"}
    try:
        response = await client.post("https://ttwid.bytedance.com/ttwid/union/register/", json=payload,
                                     headers={"Content-Type": "application/json", "User-Agent": DOUYIN_DESKTOP_UA})
        cookie = (response.headers.get("set-cookie", "") or "").split(";")[0]
    except (httpx.HTTPError, ValueError):
        return ""
    if cookie:
        _douyin_ttwid_cache = (now, cookie)
    return cookie


class _Meta(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.values: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "meta":
            return
        fields = dict(attrs)
        key = fields.get("property") or fields.get("name")
        if key and fields.get("content"):
            self.values[key] = fields["content"]


async def canonical_facebook_post(link: PostLink) -> PostLink | None:
    """Resolve a Facebook share link to the actual post URL for gallery extractors."""
    if link.platform != "facebook" or "/share/p/" not in urlsplit(link.url).path:
        return None
    try:
        async with shared_client(timeout=httpx.Timeout(12, connect=4), follow_redirects=False,
                                     trust_env=False, headers={"User-Agent": USER_AGENT}) as client:
            page = await _facebook_page(client, link.url)
        parser = _Meta()
        parser.feed(page)
        canonical = parser.values.get("og:url")
        result = parse_link(canonical) if canonical else None
        return result if result and result.platform == "facebook" else None
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        LOG.info("Facebook canonical URL unavailable: %s", exc)
        return None


def facebook_media_urls(page: str, path: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for key in ("browser_native_hd_url", "browser_native_sd_url", "playable_url_quality_hd", "playable_url"):
        match = re.search(r'"' + key + r'"\s*:\s*"((?:\\.|[^"\\])+)"', page)
        if match:
            raw = match.group(1)
            try:
                url = json.loads('"' + raw + '"')
            except json.JSONDecodeError:
                continue
            url = html.unescape(url.replace("\\/", "/"))
            if allowed_media_url(url, "facebook"):
                found.append((url, "video"))
                break
    if not found:
        parser = _Meta()
        parser.feed(page)
        for key in ("og:video:secure_url", "og:video"):
            url = parser.values.get(key)
            if url and allowed_media_url(url, "facebook"):
                found.append((url, "video"))
                break
        if not found and ("/photo" in path or "/share/p/" in path or "/posts/" in path):
            url = parser.values.get("og:image")
            if url and allowed_media_url(url, "facebook"):
                found.append((url, "photo"))
    return found


WEIBO_VISITOR_VERSION = "20250916"


def _https_url(value: object) -> str:
    if not isinstance(value, str):
        return ""
    url = value.strip()
    return "https://" + url[7:] if url.startswith("http://") else url


def _weibo_allowed_url(value: object) -> str:
    url = _https_url(value)
    return url if url and allowed_media_url(url, "weibo") else ""


def _weibo_video_url(info: object, max_bytes: int | None = None) -> str:
    if not isinstance(info, dict):
        return ""
    playback = info.get("playback_list")
    if isinstance(playback, list):
        candidates: list[tuple[float, int, str]] = []
        for index, entry in enumerate(playback):
            if not isinstance(entry, dict):
                continue
            quality = ((entry.get("meta") or {}).get("quality_index")
                       if isinstance(entry.get("meta"), dict) else 0)
            quality_value = quality if isinstance(quality, (int, float)) and not isinstance(quality, bool) else 0
            play_info = entry.get("play_info") if isinstance(entry.get("play_info"), dict) else {}
            url = _weibo_allowed_url(play_info.get("url") or entry.get("url"))
            # The scrubber preview carries no quality_index; never pick it
            # over a real playback variant.
            if url and quality_value > 0:
                candidates.append((float(quality_value), index, url))
        if candidates:
            # Small upload limits: a 720p file fits far more often than the
            # top variant. Still return the lowest variant when only the
            # top one exists, which may itself fit a short clip.
            if max_bytes is not None and max_bytes <= 50 * 1024 * 1024:
                eligible = [candidate for candidate in candidates if candidate[0] <= 720]
                return (max(eligible) if eligible else min(candidates))[2]
            return max(candidates)[2]
    for key in ("replay_hd", "stream_url_hd", "mp4_720p_mp4", "mp4_hd_url",
                "inch_5_5_mp4_hd", "inch_5_mp4_hd", "inch_4_mp4_hd",
                "stream_url", "mp4_sd_url"):
        url = _weibo_allowed_url(info.get(key))
        if url:
            return url
    return ""


def _weibo_picture_url(value: object) -> str:
    if isinstance(value, dict):
        for key in ("url", "pic_src", "src", "image"):
            url = _weibo_allowed_url(value.get(key))
            if url:
                return url
        return ""
    return _weibo_allowed_url(value)


def weibo_media_urls(payload: object, max_bytes: int | None = None) -> list[tuple[str, str]]:
    """Read video/picture media from a Weibo ``statuses/show`` payload."""
    if not isinstance(payload, dict) or payload.get("ok") != 1:
        return []
    found: list[tuple[str, str]] = []

    def add(url: str, kind: str) -> None:
        if url and (url, kind) not in found and len(found) < LIMIT:
            found.append((url, kind))

    mixed = payload.get("mix_media_info") if isinstance(payload.get("mix_media_info"), dict) else {}
    mixed_items = mixed.get("items") if isinstance(mixed, dict) else None
    if isinstance(mixed_items, list):
        for item in mixed_items:
            if not isinstance(item, dict):
                continue
            data = item.get("data") if isinstance(item.get("data"), dict) else {}
            if item.get("type") == "video":
                add(_weibo_video_url(data.get("media_info"), max_bytes), "video")
            elif item.get("type") == "pic":
                add(_weibo_picture_url(data.get("largest")), "photo")
        if found:
            return found

    pic_ids = payload.get("pic_ids") if isinstance(payload.get("pic_ids"), list) else []
    pic_infos = payload.get("pic_infos") if isinstance(payload.get("pic_infos"), dict) else {}
    for pic_id in pic_ids:
        pic = pic_infos.get(pic_id) if isinstance(pic_infos, dict) else None
        if not isinstance(pic, dict):
            continue
        if pic.get("type") == "gif" and pic.get("video"):
            add(_weibo_allowed_url(pic.get("video")), "video")
        else:
            add(_weibo_picture_url(pic.get("largest")), "photo")

    page_info = payload.get("page_info") if isinstance(payload.get("page_info"), dict) else {}
    add(_weibo_video_url(page_info.get("media_info"), max_bytes), "video")
    return found


def weibo_status_id(link: PostLink) -> str:
    if link.post_id:
        return link.post_id
    segments = [segment for segment in urlsplit(link.url).path.split("/") if segment]
    return segments[-1] if segments else ""


_WEIBO_VISITOR_PRIMED_AT: dict[int, float] = {}
_WEIBO_VISITOR_TTL = 600.0


async def _prime_weibo_visitor(client: httpx.AsyncClient, link: PostLink, *, force: bool = False) -> None:
    """Mint the anonymous visitor cookies the public ajax API requires.

    ``statuses/show`` answers ``ok: -100`` without them. The shared client
    keeps the cookies for the following request on the same connection pool;
    skip re-priming for 10 minutes unless forced after an ``ok: -100`` reply.
    """
    now = time.monotonic()
    key = id(client)
    if not force and now - _WEIBO_VISITOR_PRIMED_AT.get(key, 0.0) < _WEIBO_VISITOR_TTL:
        return
    try:
        response = await client.post(
            "https://passport.weibo.com/visitor/genvisitor2",
            data={"cb": "visitor_gray_callback", "ver": WEIBO_VISITOR_VERSION, "tid": "",
                  "from": "weibo", "webdriver": "false", "return_url": "https://weibo.com/"},
            headers={"Referer": "https://weibo.com/"})
        response.raise_for_status()
        start, end = response.text.find("("), response.text.rfind(")")
        if start < 0 or end <= start:
            return
        payload = json.loads(response.text[start + 1:end])
        visitor = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(visitor, dict) or not visitor.get("sub"):
            return
        response = await client.get(
            "https://passport.weibo.com/visitor/visitor",
            params={"a": "crossdomain", "t": visitor.get("tid"), "sp": visitor.get("subp"),
                    "s": visitor.get("sub"), "from": "weibo", "_rand": "0.123456789",
                    "url": link.url},
            headers={"Referer": "https://weibo.com/"})
        response.raise_for_status()
        _WEIBO_VISITOR_PRIMED_AT[key] = now
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        LOG.info("Weibo visitor cookie flow failed: %s", exc)


async def download_direct(link: PostLink, folder: Path, max_bytes: int) -> tuple[int, str]:
    """Download via one platform-specific API or public-page extractor."""
    try:
        timeout = httpx.Timeout(30, connect=3)
        headers = {"User-Agent": USER_AGENT}
        if link.platform == "weibo":
            # The video CDN answers 403 without a weibo.com Referer.
            headers["Referer"] = "https://weibo.com/"
        async with shared_client(timeout=timeout, follow_redirects=False, trust_env=False,
                                     headers=headers, retries=3) as client:
            if link.platform == "x":
                post = await fetch_post(link.post_id or "", enrich_quotes=False)
                urls = x_media_urls(post) if post else []
            elif link.platform == "reddit":
                match = re.search(r"/comments/([a-z0-9]+)|/gallery/([a-z0-9]+)|redd\.it/([a-z0-9]+)", link.url, re.IGNORECASE)
                if not match:
                    return 0, "unsupported Reddit URL"
                post_id = next(group for group in match.groups() if group)
                urls = cached_reddit_media(post_id)
                if urls is None:
                    if json_blocked():
                        return 0, "403 Blocked"
                    response = await client.get(f"https://www.reddit.com/comments/{post_id}.json",
                                                params={"raw_json": "1"}, timeout=httpx.Timeout(2, connect=1))
                    note_response(response)
                    response.raise_for_status()
                    payload = response.json()
                    data = payload[0]["data"]["children"][0]["data"]
                    urls = reddit_media_urls(data)
                    remember_reddit_media(post_id, urls)
                video = re.match(r"https://v\.redd\.it/([A-Za-z0-9]{6,40})/", urls[0][0]) if len(urls) == 1 else None
                if video:
                    # The JSON names a picture-only track; the sound is a separate file.
                    from .web_providers import _vreddit_download

                    return await _vreddit_download(client, video.group(1), folder, max_bytes)
            elif link.platform == "tiktok":
                response = await client.post("https://www.tikwm.com/api/", data={"url": link.url, "hd": "1"})
                response.raise_for_status()
                payload = response.json()
                urls = tikwm_media_urls(payload.get("data") or {}) if payload.get("code") == 0 else []
            elif link.platform == "facebook":
                page = await _facebook_page(client, link.url)
                urls = facebook_media_urls(page, urlsplit(link.url).path)
            elif link.platform == "streamable":
                if not link.post_id or not re.fullmatch(r"[A-Za-z0-9]+", link.post_id):
                    return 0, "unsupported Streamable URL"
                response = await client.get(f"https://api.streamable.com/videos/{link.post_id}")
                response.raise_for_status()
                variants = response.json().get("files") or {}
                urls = []
                for name in ("mp4", "mp4-mobile"):
                    item = variants.get(name) or {}
                    raw = item.get("url")
                    if isinstance(raw, str):
                        candidate = urljoin("https://streamable.com/", raw)
                        if allowed_media_url(candidate, "streamable"):
                            urls = [(candidate, "video")]
                            break
            elif link.platform == "douyin":
                path = urlsplit(link.url).path
                match = re.search(r"/share/(?:video|slides)/(\d+)|/(?:video|note)/(\d+)", path)
                urls = []
                if match:
                    item_id = next(group for group in match.groups() if group)
                    cookie = await douyin_ttwid(client)
                    headers = {"User-Agent": DOUYIN_MOBILE_UA, "Referer": "https://www.douyin.com/"}
                    if cookie:
                        headers["Cookie"] = cookie
                    try:
                        page = await client.get(f"https://www.iesdouyin.com/share/video/{item_id}/", headers=headers)
                        page.raise_for_status()
                        urls = douyin_router_media(page.text[:3_000_000])
                    except (httpx.HTTPError, ValueError):
                        urls = []
                if not urls and "/video/" in path:
                    try:
                        response = await client.get(link.url)
                        response.raise_for_status()
                        parser = _Meta()
                        parser.feed(response.text[:3_000_000])
                        candidate = parser.values.get("og:video") or parser.values.get("og:video:secure_url")
                        urls = [(candidate, "video")] if candidate and allowed_media_url(candidate, "douyin") else []
                    except (httpx.HTTPError, ValueError):
                        urls = []
            elif link.platform == "weibo":
                status_id = weibo_status_id(link)
                if not status_id:
                    return 0, "unsupported Weibo URL"
                await _prime_weibo_visitor(client, link)
                response = await client.get(
                    "https://weibo.com/ajax/statuses/show",
                    params={"id": status_id, "isGetLongText": "true"},
                    headers={"Accept": "application/json", "Referer": "https://weibo.com/"})
                response.raise_for_status()
                data = response.json()
                if isinstance(data, dict) and data.get("ok") == -100:
                    await _prime_weibo_visitor(client, link, force=True)
                    response = await client.get(
                        "https://weibo.com/ajax/statuses/show",
                        params={"id": status_id, "isGetLongText": "true"},
                        headers={"Accept": "application/json", "Referer": "https://weibo.com/"})
                    response.raise_for_status()
                    data = response.json()
                urls = weibo_media_urls(data, max_bytes)
            elif link.platform == "vimeo":
                match = re.search(r"/(?:video/)?(\d+)", urlsplit(link.url).path)
                if not match:
                    return 0, "unsupported Vimeo URL"
                response = await client.get(
                    f"https://player.vimeo.com/video/{match.group(1)}/config",
                    headers={"Referer": "https://vimeo.com/"},
                )
                response.raise_for_status()
                prog = (response.json().get("request") or {}).get("files", {}).get("progressive") or []
                candidates = [
                    (int(item.get("height") or 0), item["url"])
                    for item in prog
                    if isinstance(item, dict) and isinstance(item.get("url"), str)
                    and allowed_media_url(item["url"], "vimeo")
                ]
                candidates.sort(key=lambda pair: pair[0], reverse=True)
                urls = [(candidates[0][1], "video")] if candidates else []
            elif link.platform == "twitch":
                parts = urlsplit(link.url)
                clip_match = (
                    re.fullmatch(r"/([A-Za-z0-9_-]+)/?", parts.path)
                    if (parts.hostname or "").lower() == "clips.twitch.tv"
                    else re.search(r"/clip/([A-Za-z0-9_-]+)", parts.path)
                )
                if not clip_match:
                    return 0, "clips only"
                gql = {
                    "operationName": "VideoAccessToken_Clip",
                    "variables": {"slug": clip_match.group(1)},
                    "extensions": {
                        "persistedQuery": {
                            "version": 1,
                            "sha256Hash": "36b89d2507fce29e5ca551df756d27c1cfe079e2609642b4390aa4c35796eb11",
                        }
                    },
                }
                response = await client.post(
                    "https://gql.twitch.tv/gql",
                    json=gql,
                    headers={"Client-ID": "kimne78kx3ncx6brgo4mv6wki5h1ko"},
                )
                response.raise_for_status()
                clip = ((response.json().get("data") or {}).get("clip")) or {}
                token = clip.get("playbackAccessToken") or {}
                qualities = clip.get("videoQualities") or []
                urls = []
                if qualities and isinstance(token.get("signature"), str) and isinstance(token.get("value"), str):
                    best = max(
                        (q for q in qualities if isinstance(q, dict) and isinstance(q.get("sourceURL"), str)),
                        key=lambda q: int(re.sub(r"\D", "", str(q.get("quality") or "0")) or 0),
                        default=None,
                    )
                    if best:
                        signed = str(client.build_request(
                            "GET", best["sourceURL"],
                            params={"sig": token["signature"], "token": token["value"]},
                        ).url)
                        if allowed_media_url(signed, "twitch"):
                            urls = [(signed, "video")]
            elif link.platform == "loom":
                match = re.search(r"/(?:share|embed)/([A-Za-z0-9]+)", urlsplit(link.url).path)
                if not match:
                    return 0, "unsupported Loom URL"
                response = await client.post(
                    f"https://www.loom.com/api/campaigns/sessions/{match.group(1)}/transcoded-url"
                )
                response.raise_for_status()
                candidate = (response.json() or {}).get("url")
                urls = [(candidate, "video")] if isinstance(candidate, str) and allowed_media_url(candidate, "loom") else []
            elif link.platform == "bilibili":
                match = re.search(r"/video/(BV[A-Za-z0-9]+)", urlsplit(link.url).path, re.IGNORECASE)
                if not match:
                    return 0, "unsupported Bilibili URL"
                bvid = match.group(1)
                view = await client.get("https://api.bilibili.com/x/web-interface/view", params={"bvid": bvid})
                view.raise_for_status()
                cid = ((view.json().get("data")) or {}).get("cid")
                if not cid:
                    return 0, "no usable media"
                play = await client.get(
                    "https://api.bilibili.com/x/player/playurl",
                    params={"bvid": bvid, "cid": cid, "qn": 64, "fnval": 1, "platform": "html5"},
                )
                play.raise_for_status()
                durl = ((play.json().get("data")) or {}).get("durl") or []
                candidate = durl[0].get("url") if durl and isinstance(durl[0], dict) else None
                if isinstance(candidate, str) and candidate.startswith("http://"):
                    candidate = "https://" + candidate[len("http://"):]
                urls = [(candidate, "video")] if isinstance(candidate, str) and allowed_media_url(candidate, "bilibili") else []
            elif link.platform == "pinterest":
                response = await client.get(link.url)
                response.raise_for_status()
                page = response.text[:3_000_000]
                mp4s = [u for u in re.findall(r'https://v\d*\.pinimg\.com/videos/[^"\'\\<>]+\.mp4', page)
                        if allowed_media_url(u, "pinterest")]
                if mp4s:
                    urls = [(mp4s[0], "video")]
                else:
                    imgs = [u for u in re.findall(r'https://i\.pinimg\.com/originals/[^"\'\\<>]+\.(?:jpg|jpeg|png|webp|gif)', page)
                            if allowed_media_url(u, "pinterest")]
                    urls = [(imgs[0], "photo")] if imgs else []
            elif link.platform == "tumblr":
                response = await client.get(link.url)
                response.raise_for_status()
                page = response.text[:3_000_000]
                vids = [u for u in re.findall(r'https://va\.media\.tumblr\.com/[^"\'\\<>]+\.mp4', page)
                        if allowed_media_url(u, "tumblr")]
                if vids:
                    urls = [(vids[0], "video")]
                else:
                    parser = _Meta()
                    parser.feed(page)
                    candidate = parser.values.get("og:video") or parser.values.get("og:video:secure_url")
                    if candidate and allowed_media_url(candidate, "tumblr"):
                        urls = [(candidate, "video")]
                    else:
                        img = parser.values.get("og:image")
                        urls = [(img, "photo")] if img and allowed_media_url(img, "tumblr") else []
            elif link.platform == "snapchat":
                response = await client.get(link.url)
                response.raise_for_status()
                page = response.text[:3_000_000]
                parser = _Meta()
                parser.feed(page)
                candidate = parser.values.get("og:video") or parser.values.get("og:video:secure_url")
                if candidate and allowed_media_url(candidate, "snapchat"):
                    urls = [(candidate, "video")]
                else:
                    mp4s = [u for u in re.findall(r'https://[a-z0-9.-]*sc-cdn\.net/[^"\'\\<>]+\.mp4[^"\'\\<>]*', page)
                            if allowed_media_url(u, "snapchat")]
                    urls = [(mp4s[0], "video")] if mp4s else []
            else:
                return 0, "unsupported platform"
            count = await _stream_items(client, urls, link.platform, folder, max_bytes, "direct")
            if urls and count < len(urls[:LIMIT]):
                return 0, f"incomplete gallery ({count}/{len(urls[:LIMIT])})"
            return count, "" if count else "no usable media"
    except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, OSError) as exc:
        LOG.info("Direct provider failed for %s: %s", link.platform, error_text(exc))
        return 0, error_text(exc)


def vx_media_urls(data: dict) -> list[tuple[str, str]]:
    extended = data.get("media_extended") or []
    if extended:
        return [(item["url"], "video" if item.get("type") == "video" else "photo")
                for item in extended[:LIMIT] if isinstance(item, dict) and isinstance(item.get("url"), str)]
    return [(url, "video" if ".mp4" in urlsplit(url).path.lower() else "photo")
            for url in (data.get("mediaURLs") or [])[:LIMIT] if isinstance(url, str)]


async def download_vxtwitter(post_id: str, folder: Path, max_bytes: int) -> tuple[int, str]:
    if not post_id or not re.fullmatch(r"\d+", post_id):
        return 0, "unsupported X URL"
    try:
        async with shared_client(timeout=httpx.Timeout(30, connect=3), follow_redirects=False, trust_env=False,
                                     headers={"User-Agent": USER_AGENT}, retries=3) as client:
            response = await client.get(f"https://api.vxtwitter.com/i/status/{post_id}")
            response.raise_for_status()
            urls = vx_media_urls(response.json())
            count = await _stream_items(client, urls, "x", folder, max_bytes, "vx")
            if urls and count < len(urls):
                return 0, f"incomplete gallery ({count}/{len(urls)})"
            return count, "" if count else "no usable media"
    except (httpx.HTTPError, ValueError, TypeError, KeyError, OSError) as exc:
        LOG.info("VxTwitter provider failed: %s", error_text(exc))
        return 0, error_text(exc)


