"""Keyless hosted extractors used as final media fallbacks.

These sites are independent of the local yt-dlp/gallery-dl commands. Keep
their responses in separate provider directories and reject partial albums.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import json
import logging
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlsplit, urlunsplit

import httpx

from .direct_providers import _stream, _suffix, allowed_media_url
from .http import error_text, shared_client
from .limits import MAX_MEDIA_ITEMS
from .links import PostLink
from .threads_links import CONTENT_HEADERS, _threads_cookies
from .video_fit import fit_video

LOG = logging.getLogger(__name__)
AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36"
BTCH_BASE = "https://btch-downloader-api-green.vercel.app"
VETTE_BASE = "https://www.socialdownloader.space"
THREADS_BASE = "https://threadsphotodownloader.com"
SSSTIK_BASE = "https://ssstik.io"
SNAPTIK_BASE = "https://snaptik.app"
SNAPTIK_SALT = "sn4pt1k_v3r1fy2026"
FASTDL_BASE = "https://fastdl.to"
THREADSTER_BASE = "https://threadster.app"
TVD_BASE = "https://twittervideodownloader.com"
SAVETWT_BASE = "https://savetwt.com"
SNAPSAVE_BASE = "https://snapsave.app"
TWELOAD_BASE = "https://tweeload.com"
TIKDOWNLOADER_BASE = "https://tikdownloader.io"
SAVETIK_BASE = "https://savetik.co"
GETVID_BASE = "https://getfvid.com"
REDDITDOWNLOADER_BASE = "https://redditdownloader.com"
CTWEB_BASE = "https://threads-video-downloader.com"
CTWEB_API = "https://api.ctweb.in/primium/threads-downloader/api.php"
STREAMABLEDL_BASE = "https://streamabledl.com"
SNAPDOUYIN_BASE = "https://snapdouyin.com"
WEIBOVIDEO_BASE = "https://www.weibovideo.com"
FACEBED_BASE = "https://www.facebed.com"
TNKTOK_BASE = "https://tnktok.com"
SAVEPIN_BASE = "https://www.savepin.app"
X2TWITTER_BASE = "https://x2twitter.com"
LOVETHREADS_BASE = "https://lovethreads.net"
DISCORDBOT_AGENT = "Mozilla/5.0 (compatible; Discordbot/2.0; +https://discordapp.com)"


def _same_origin_url(base: str, candidate: str) -> str | None:
    """Resolve ``candidate`` against ``base`` only if it stays on the exact HTTPS origin."""
    try:
        resolved = urljoin(base.rstrip("/") + "/", candidate)
        b = urlsplit(base)
        t = urlsplit(resolved)
    except ValueError:
        return None
    b_host = (b.hostname or "").lower().rstrip(".")
    t_host = (t.hostname or "").lower().rstrip(".")
    if (t.scheme != "https" or t.username or t.password
            or t.port not in {None, 443}
            or not t_host
            or not (t_host == b_host or t_host.endswith("." + b_host.removeprefix("www.")))):
        return None
    return resolved


async def _safe_provider_request(client: httpx.AsyncClient, method: str, url: str,
                                 allowed_base: str, **kwargs) -> httpx.Response:
    """Send GET/POST following redirects only within ``allowed_base``'s HTTPS domain."""
    current = url
    kwargs.pop("follow_redirects", None)
    for _ in range(4):
        if _same_origin_url(allowed_base, current) is None:
            raise ValueError("unsafe provider redirect")
        if method == "GET":
            response = await client.get(current, **kwargs)
        else:
            response = await client.post(current, **kwargs)
        if response.is_redirect:
            location = response.headers.get("location")
            if not location:
                raise ValueError("redirect without location")
            next_url = _same_origin_url(allowed_base, urljoin(current, location))
            if not next_url:
                raise ValueError("unsafe provider redirect")
            current = next_url
            if response.status_code in {301, 302, 303}:
                method = "GET"
                kwargs.pop("data", None)
                kwargs.pop("json", None)
                kwargs.pop("content", None)
            continue
        return response
    raise ValueError("too many provider redirects")


def _x2twitter_urls(markup: str) -> list[tuple[str, str]]:
    """Parse x2twitter.com ajaxSearch HTML; pick best MP4 or photo list."""
    parser = _MediaHTML()
    parser.feed(markup)
    videos: list[tuple[int, str]] = []
    photos: list[str] = []
    for item in parser.anchors:
        url = str(item["href"])
        if not allowed_media_url(url, "x2twitter"):
            continue
        label = (str(item["text"]) + " " + str(item["title"])).lower()
        if "mp3" in label or "audio" in label or "avatar" in label:
            continue
        orig = _snapsave_original(url) if "snapcdn.app" in url else url
        chosen = orig if orig and allowed_media_url(orig, "x2twitter") else url
        if "mp4" in label or "video" in label or ".mp4" in urlsplit(chosen).path.lower():
            res = re.search(r"(\d{3,4})p", label)
            quality = int(res.group(1)) if res else 0
            if chosen not in {u for _, u in videos}:
                videos.append((quality, chosen))
        elif "photo" in label or "image" in label or "download" in label:
            if chosen not in photos:
                photos.append(chosen)
    if videos:
        best = max(range(len(videos)), key=lambda i: (videos[i][0], -i))
        return [(videos[best][1], "video")]
    return [(photo, "photo") for photo in photos[:MAX_MEDIA_ITEMS]]


def _savepin_urls(markup: str) -> list[tuple[str, str]]:
    """Extract direct pinimg.com video/image URLs from savepin.app force-save links."""
    videos: list[str] = []
    images: list[str] = []
    for raw in re.findall(r'force-save\.php\?url=([^"\'&\s<>]+)', markup[:500_000]):
        url = unquote(raw).strip()
        if not allowed_media_url(url, "savepin"):
            continue
        path = urlsplit(url).path.lower()
        if path.endswith((".mp4", ".mov", ".webm", ".m4v")):
            if url not in videos:
                videos.append(url)
        elif path.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif")):
            if url not in images:
                images.append(url)
    if videos:
        return [(videos[0], "video")]
    return [(images[0], "photo")] if images else []


def _og_embed_urls(markup: str, source: str, *, allow_image: bool = True) -> list[tuple[str, str]]:
    """Extract og:video / og:image media URLs from embed-fixer HTML pages."""
    videos: list[str] = []
    images: list[str] = []
    for prop, raw in re.findall(
        r'property=["\'](og:(?:video(?::secure_url|:url)?|image))["\'][^>]*content=["\']([^"\']+)["\']',
        markup[:500_000], re.IGNORECASE,
    ):
        url = html.unescape(raw).strip()
        if not allowed_media_url(url, source):
            continue
        if prop.lower().startswith("og:video"):
            if url not in videos:
                videos.append(url)
        elif allow_image and url not in images:
            images.append(url)
    if videos:
        return [(videos[0], "video")]
    return [(img, "photo") for img in images[:MAX_MEDIA_ITEMS]]

try:  # Optional at import time so a missing wheel cannot break the bot.
    from curl_cffi import requests as _curl_requests
except ImportError:  # pragma: no cover - exercised only without the dependency
    _curl_requests = None


class _MediaHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, set[str]]] = []
        self.anchors: list[dict[str, str | set[str]]] = []
        self.images: list[dict[str, str | set[str]]] = []
        self.current: dict[str, str | set[str]] | None = None
        # Media cards (indown.net) group a poster and the real file in one
        # `download-items` block, so anchors are tagged with their card.
        self.block = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        classes = set((values.get("class") or "").split())
        ancestors = set().union(*(entry[1] for entry in self.stack)) if self.stack else set()
        context = classes | ancestors
        if tag == "div" and "download-items" in classes:
            self.block += 1
        if tag == "a":
            self.current = {"href": html.unescape(values.get("href") or ""),
                            "title": values.get("title") or "", "classes": context,
                            "text": "", "block": str(self.block)}
        elif tag == "img":
            self.images.append({"src": html.unescape(values.get("src") or ""), "classes": context})
        if tag not in {"img", "br", "hr", "input", "meta", "link"}:
            self.stack.append((tag, classes))

    def handle_data(self, data: str) -> None:
        if self.current is not None:
            self.current["text"] = str(self.current["text"]) + data

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self.current is not None:
            self.anchors.append(self.current)
            self.current = None
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break


def _indown_urls(markup: str, platform: str = "indown") -> list[tuple[str, str]]:
    parser = _MediaHTML()
    parser.feed(markup)
    blocks: dict[str, list[tuple[str, str]]] = {}
    for item in parser.anchors:
        url = str(item["href"])
        if "download-items" not in item["classes"] or not allowed_media_url(url, platform):
            continue
        label = (str(item["text"]) + " " + str(item["title"])).lower()
        kind = "video" if re.search(r"video|mp4|reel", label) or re.search(r"\.(?:mp4|mov|webm)(?:\?|$)", url, re.IGNORECASE) else "photo"
        entries = blocks.setdefault(str(item["block"]), [])
        if url not in [entry[0] for entry in entries]:
            entries.append((url, kind))
    found: list[tuple[str, str]] = []
    for entries in blocks.values():
        # A story or video card lists the poster image and the video itself;
        # the poster is only a still of the video, not a separate item.
        videos = [entry for entry in entries if entry[1] == "video"]
        found.extend(videos[:1] if videos else entries)
    return found[:MAX_MEDIA_ITEMS]


def _tiktokio_urls(markup: str) -> list[tuple[str, str]]:
    parser = _MediaHTML()
    parser.feed(markup)
    slideshow = any("image-item" in item["classes"] for item in parser.anchors + parser.images)
    if slideshow:
        urls = [str(item["href"]) for item in parser.anchors if "image-item" in item["classes"]]
        if not urls:
            urls = [str(item["src"]) for item in parser.images if "image-item" in item["classes"]]
        return [(url, "photo") for url in dict.fromkeys(urls) if allowed_media_url(url, "tiktokio")][:MAX_MEDIA_ITEMS]
    candidates = [str(item["href"]) for item in parser.anchors
                  if "download-btn" in item["classes"] and
                  ("download-btn-blue" in item["classes"] or "download-btn-green" in item["classes"]
                   or "without watermark" in str(item["text"]).lower())]
    return [(url, "video") for url in candidates if allowed_media_url(url, "tiktokio")][:1]


def _embed_media(markup: str) -> list[tuple[str, str]]:
    """Read the full media list from the embed page's escaped contextJSON."""
    match = re.search(r'"contextJSON":"((?:[^"\\]|\\.)*)"', markup)
    if not match:
        return []
    try:
        media = json.loads(json.loads('"' + match.group(1) + '"'))["gql_data"]["shortcode_media"]
    except (ValueError, KeyError, TypeError):
        return []
    children = (media.get("edge_sidecar_to_children") or {}).get("edges") or []
    nodes = [edge.get("node") for edge in children if isinstance(edge, dict)] or [media]
    found: list[tuple[str, str]] = []
    for node in nodes:
        if not isinstance(node, dict):
            return []
        url = node.get("video_url") if node.get("is_video") else node.get("display_url")
        if not isinstance(url, str) or not allowed_media_url(url, "instagram"):
            return []  # a partial album is not worth winning the race with
        found.append((url, "video" if node.get("is_video") else "photo"))
        if len(found) == MAX_MEDIA_ITEMS:
            break
    return found


def _threads_page_urls(markup: str, post_id: str) -> list[tuple[str, str]]:
    """Extract every item of the requested Threads post from page JSON."""
    found: list[tuple[str, str]] = []

    def visit(value: object, depth: int = 0) -> bool:
        if depth > 40:
            return False
        if isinstance(value, list):
            return any(visit(item, depth + 1) for item in value)
        if not isinstance(value, dict):
            return False
        if value.get("code") == post_id and any(key in value for key in
                                                ("image_versions2", "video_versions", "carousel_media")):
            items = value.get("carousel_media") or [value]
            if not isinstance(items, list) or len(items) > MAX_MEDIA_ITEMS:
                return False
            candidate: list[tuple[str, str]] = []
            for item in items:
                if not isinstance(item, dict):
                    return False
                videos = item.get("video_versions") or []
                images = (item.get("image_versions2") or {}).get("candidates") or []
                if isinstance(videos, list) and videos:
                    url = next((v.get("url") for v in videos if isinstance(v, dict) and
                                isinstance(v.get("url"), str)), None)
                    kind = "video"
                elif isinstance(images, list) and images:
                    valid = [i for i in images if isinstance(i, dict) and isinstance(i.get("url"), str)]
                    best = max(valid, key=lambda i: (i.get("width") if isinstance(i.get("width"), int) else 0) *
                               (i.get("height") if isinstance(i.get("height"), int) else 0),
                               default=None)
                    url = best.get("url") if best else None
                    kind = "photo"
                else:
                    return False
                if not url or not allowed_media_url(url, "threads"):
                    return False
                candidate.append((url, kind))
            found.extend(candidate)
            return bool(found)
        return any(visit(item, depth + 1) for item in value.values())

    for match in re.finditer(r'<script\b[^>]*\btype=["\']application/json["\'][^>]*>(.*?)</script>',
                             markup, re.IGNORECASE | re.DOTALL):
        try:
            if visit(json.loads(match.group(1))):
                return found
        except (ValueError, TypeError):
            continue
        found.clear()
    return []


def _threadsdl_urls(markup: str) -> list[tuple[str, str]]:
    """Undo the download site's proxy prefix to reach the original CDN URL."""
    found: list[tuple[str, str]] = []
    for match in re.finditer(r'<(img|video)\b[^>]*\bsrc="([^"]+)"', markup, re.IGNORECASE):
        proxied = html.unescape(match.group(2))
        parts = urlsplit(proxied)
        if (parts.hostname or "").lower() != "cdn.threadsphotodownloader.com":
            continue
        host, _, path = parts.path.lstrip("/").partition("/")
        direct = urlunsplit(("https", host, "/" + path, parts.query, ""))
        if not allowed_media_url(direct, "threads"):
            continue
        # The site lists the author's avatar next to the post media; those URLs
        # use Instagram's profile-picture path types (-19 and t1.*-9).
        if re.search(r"(?:t51\.\d+-19|t1\.\d+-9)/", path):
            continue
        found.append((direct, "video" if match.group(1).lower() == "video" else "photo"))
        if len(found) == MAX_MEDIA_ITEMS:
            break
    return found


def _rapidsave_url(markup: str) -> str | None:
    parser = _MediaHTML()
    parser.feed(markup)
    for item in parser.anchors:
        url = str(item["href"])
        if "downloadbutton" in item["classes"] and allowed_media_url(url, "rapidsave"):
            return url
    return None


def _btch_urls(payload: dict, platform: str) -> list[tuple[str, str]]:
    normalized = payload.get("normalized") or {}
    if not payload.get("success") or normalized.get("kind") != "media":
        return []
    media = normalized.get("media") or []
    if not isinstance(media, list):
        return []
    # This API reports alternative video qualities as separate entries. It
    # does not promise a complete Facebook album or X mixed-media tweet.
    if platform in {"facebook", "x", "tiktok"}:
        for item in media:
            if isinstance(item, dict) and item.get("type") == "video" and isinstance(item.get("url"), str):
                return [(item["url"], "video")]
        return []
    return [(item["url"], "video" if item.get("type") == "video" else "photo")
            for item in media[:MAX_MEDIA_ITEMS] if isinstance(item, dict) and
            item.get("type") in {"video", "image"} and isinstance(item.get("url"), str)]


def _vette_urls(payload: dict, platform: str) -> list[tuple[str, str]]:
    if not payload.get("success"):
        return []
    metadata = payload.get("metadata") or {}
    images = metadata.get("images") or []
    if platform in {"instagram", "tiktok", "threads"} and isinstance(images, list) and images:
        urls = []
        for item in images[:MAX_MEDIA_ITEMS]:
            original = item.get("url") if isinstance(item, dict) else item
            kind = "video" if isinstance(item, dict) and item.get("kind") == "video" else "photo"
            if not isinstance(original, str) or not original:
                return []
            endpoint = "video" if kind == "video" else "image"
            if original.startswith(f"/api/{endpoint}?"):
                proxied = VETTE_BASE + original
            else:
                proxied = f"{VETTE_BASE}/api/{endpoint}?{urlencode({'url': original})}"
            urls.append((proxied, kind))
        return urls if len(urls) == min(len(images), MAX_MEDIA_ITEMS) else []
    video = payload.get("downloadUrl")
    parsed = urlsplit(video) if isinstance(video, str) else None
    if not parsed or parsed.path != "/api/video" or parsed.netloc not in {"", "www.socialdownloader.space"}:
        return []
    return [(f"{VETTE_BASE}{video}" if not parsed.netloc else video, "video")]


def _ssstik_urls(markup: str) -> list[tuple[str, str]]:
    """SSSTik result fragment: the ``without_watermark`` button links to a
    signed tikcdn URL; the HD button needs a second POST and the ``/m/``
    links are a mobile proxy of the same file, so both are ignored."""
    parser = _MediaHTML()
    parser.feed(markup)
    preferred: list[tuple[str, str]] = []
    fallback: list[tuple[str, str]] = []
    for item in parser.anchors:
        url = str(item["href"])
        parts = urlsplit(url)
        if (parts.hostname or "").lower() != "tikcdn.io" or "/ssstik/m/" in parts.path:
            continue
        if not allowed_media_url(url, "ssstik"):
            continue
        kind = "photo" if re.search(r"\.(?:jpg|jpeg|png|webp)(?:\?|$)", parts.path, re.IGNORECASE) else "video"
        (preferred if "without_watermark" in item["classes"] else fallback).append((url, kind))
    chosen = list(dict.fromkeys(preferred or fallback))
    if not chosen:
        return []
    if all(kind == "video" for _, kind in chosen):
        return chosen[:1]
    return chosen[:MAX_MEDIA_ITEMS]


def _threadster_urls(markup: str) -> list[tuple[str, str]]:
    """Threadster proxied links carry the original CDN URL inside a JWT
    payload; unwrap it so the stream goes straight to Instagram's CDN."""
    parser = _MediaHTML()
    parser.feed(markup)
    found: list[tuple[str, str]] = []
    for item in parser.anchors:
        url = str(item["href"])
        parts = urlsplit(url)
        if (parts.hostname or "").lower() != "downloads.acxcdn.com" or "/threadster/" not in parts.path:
            continue
        chosen = url
        token = parse_qs(parts.query).get("token", [""])[0]
        if token:
            segments = token.split(".")
            if len(segments) >= 2:
                padded = segments[1] + "=" * (-len(segments[1]) % 4)
                try:
                    payload = json.loads(base64.urlsafe_b64decode(padded))
                except (ValueError, TypeError):
                    payload = None
                original = str(payload.get("url") or "") if isinstance(payload, dict) else ""
                if original and allowed_media_url(original, "threadster"):
                    chosen = original
        if not allowed_media_url(chosen, "threadster"):
            continue
        if "/image" in parts.path:
            kind = "photo"
        elif "/video" in parts.path:
            kind = "video"
        else:
            kind = "video" if re.search(r"\.(?:mp4|mov|webm|m3u8)(?:\?|$)", urlsplit(chosen).path, re.IGNORECASE) else "photo"
        if (chosen, kind) not in found:
            found.append((chosen, kind))
        if len(found) == MAX_MEDIA_ITEMS:
            break
    return found


def _ctweb_urls(markup: str) -> list[tuple[str, str]]:
    """ctweb result fragment: direct CDN anchors (no proxy or JWT wrapper),
    one per media item. The kind comes from the file extension, falling
    back to the button label. A video-only post may list several quality
    variants, so only the first video is kept in that case."""
    parser = _MediaHTML()
    parser.feed(markup)
    found: list[tuple[str, str]] = []
    for item in parser.anchors:
        url = str(item["href"])
        if not allowed_media_url(url, "ctweb"):
            continue
        path = urlsplit(url).path.lower()
        label = str(item["text"]).lower()
        if path.endswith((".mp4", ".m4v", ".mov", ".webm")) or "video" in label:
            kind = "video"
        elif path.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif")) or "image" in label or "photo" in label:
            kind = "photo"
        else:
            continue
        if (url, kind) not in found:
            found.append((url, kind))
        if len(found) == MAX_MEDIA_ITEMS:
            break
    if found and all(kind == "video" for _, kind in found):
        return found[:1]
    return found


def _tvd_urls(markup: str) -> list[tuple[str, str]]:
    """TwitterVideoDownloader result page: one link per quality for the
    video plus one per photo; keep only the best video variant."""
    parser = _MediaHTML()
    parser.feed(markup)
    videos: list[tuple[int, str]] = []
    photos: list[str] = []
    for item in parser.anchors:
        url = str(item["href"])
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if not allowed_media_url(url, "tvd"):
            continue
        if host.endswith("video.twimg.com") and parts.path.lower().endswith(".mp4"):
            label = str(item["text"]) + " " + str(item["title"])
            match = re.search(r"(\d{3,4})\s*p\b", label, re.IGNORECASE)
            quality = int(match.group(1)) if match else 0
            if url not in [entry[1] for entry in videos]:
                videos.append((quality, url))
        elif host.endswith("pbs.twimg.com") and "/media/" in parts.path:
            if url not in photos:
                photos.append(url)
    found = [(url, "photo") for url in photos[:MAX_MEDIA_ITEMS]]
    if videos:
        found.append((max(videos, key=lambda entry: entry[0])[1], "video"))
    return found[:MAX_MEDIA_ITEMS]


def _savetwt_urls(markup: str) -> list[tuple[str, str]]:
    """SaveTWT result page lists one ``dl.savetwt.com`` button per quality
    (``Best`` first); photo tweets are rejected upstream with 422, so this
    route is video-only and keeps just the first (best) link."""
    parser = _MediaHTML()
    parser.feed(markup)
    for item in parser.anchors:
        url = str(item["href"])
        if "result__download__button" in item["classes"] and allowed_media_url(url, "savetwt"):
            return [(url, "video")]
    return []


def _snapsave_decode(markup: str) -> str:
    """Undo SnapSave's Dean Edwards packer without evaluating any JavaScript."""
    if len(markup) > 2_000_000:
        return markup
    match = re.search(
        r'eval\(function\(h,u,n,t,e,r\)\{.*?\}\("(.*?)",(\d+),"(.*?)",(\d+),(\d+),(\d+)\)\)',
        markup, re.DOTALL)
    if not match:
        return markup
    payload, alphabet = match.group(1), match.group(3)
    offset, base = int(match.group(4)), int(match.group(5))
    if base <= 0 or base >= len(alphabet):
        return markup
    delimiter = alphabet[base]
    decoded: list[str] = []
    for part in payload.split(delimiter):
        if not part:
            continue
        if len(part) > 24:
            return markup
        value = 0
        for position, char in enumerate(part):
            index = alphabet.find(char)  # JS indexOf: -1 when missing
            value += index * base ** (len(part) - 1 - position)
        code = value - offset
        if not 0 <= code <= 0x10FFFF:
            return markup
        decoded.append(chr(code))
    text = "".join(decoded)
    try:
        text = text.encode("latin-1").decode("utf-8")
    except (UnicodeDecodeError, UnicodeEncodeError):
        pass
    return text.replace('\\"', '"').replace("\\/", "/")


def _snapsave_original(url: str) -> str:
    """SnapSave proxy links are JWTs whose payload carries the original CDN
    URL; read it (when present) to classify photo vs. video items."""
    token = parse_qs(urlsplit(url).query).get("token", [""])[0]
    segments = token.split(".")
    if len(segments) < 2:
        return ""
    padded = segments[1] + "=" * (-len(segments[1]) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded))
    except (ValueError, TypeError):
        return ""
    return str(payload.get("url") or "") if isinstance(payload, dict) else ""


def _snapsave_urls(markup: str, platform: str = "facebook") -> list[tuple[str, str]]:
    """Decoded SnapSave table: the 720p row links straight to the rapidcdn
    proxy (with audio); the 1080p row is a JS ``render.php`` button for a
    video-only stream, so only plain anchors are used. Instagram posts
    instead list one proxy link per media item (carousels included)."""
    found: list[tuple[str, str]] = []
    for raw in re.findall(r'href="([^"]+)"', markup):
        url = html.unescape(raw)
        if not allowed_media_url(url, "snapsave"):
            continue
        if platform != "instagram":
            return [(url, "video")]
        original = _snapsave_original(url)
        kind = "video" if re.search(r"\.(?:mp4|mov|webm)(?:\?|$)",
                                     urlsplit(original).path, re.IGNORECASE) else "photo"
        if (url, kind) not in found:
            found.append((url, kind))
        if len(found) == MAX_MEDIA_ITEMS:
            break
    return found


def _tweeload_urls(markup: str) -> list[tuple[str, str]]:
    """TweeLoad result rows link through an acxcdn proxy whose JWT payload
    carries the original twimg URL; unwrap it like Threadster's links."""
    parser = _MediaHTML()
    parser.feed(markup)
    found: list[tuple[str, str]] = []
    for item in parser.anchors:
        if "download__item__info__actions__button" not in item["classes"]:
            continue
        url = str(item["href"])
        kind = "photo" if "/image" in urlsplit(url).path else "video"
        original = _snapsave_original(url)
        chosen = original if original and allowed_media_url(original, "tweeload") else url
        if not allowed_media_url(chosen, "tweeload") or (chosen, kind) in found:
            continue
        found.append((chosen, kind))
        if len(found) == MAX_MEDIA_ITEMS:
            break
    return found


def _tiktok_ajax_urls(markup: str, source: str) -> list[tuple[str, str]]:
    """TikDownloader/Savetik share one InDown-style backend: ``tik-button-dl``
    anchors per quality (HD, MP4 [1]/[2], MP3). The snapcdn proxy links carry
    the original TikTok CDN URL in a JWT; unwrap and keep the best video, or
    the photo list for slideshow posts."""
    parser = _MediaHTML()
    parser.feed(markup)
    videos: list[tuple[int, str]] = []
    for item in parser.anchors:
        if "tik-button-dl" not in item["classes"]:
            continue
        label = str(item["text"]).lower()
        if "mp3" in label or "audio" in label:
            continue
        url = str(item["href"])
        original = _snapsave_original(url)
        chosen = original if original and allowed_media_url(original, source) else url
        if not allowed_media_url(chosen, source) or chosen in [entry[1] for entry in videos]:
            continue
        if "hd" in label:
            rank = 3
        elif "[2]" in label:
            rank = 1
        else:
            rank = 2
        videos.append((rank, chosen))
    if videos:
        return [(max(videos, key=lambda entry: entry[0])[1], "video")]
    photos: list[tuple[str, str]] = []
    for item in parser.images:
        if not {"image-item", "photo-item"} & item["classes"]:
            continue
        url = str(item["src"])
        if allowed_media_url(url, source) and (url, "photo") not in photos:
            photos.append((url, "photo"))
        if len(photos) == MAX_MEDIA_ITEMS:
            break
    return photos


def _getfvid_urls(markup: str) -> list[tuple[str, str]]:
    """GetVid result page: one ``btn-download`` anchor per quality (HD/SD)
    pointing at Facebook CDN MP4s; keep the HD one."""
    parser = _MediaHTML()
    parser.feed(markup)
    ranked: list[tuple[int, str]] = []
    for item in parser.anchors:
        if "btn-download" not in item["classes"]:
            continue
        url = str(item["href"])
        if not allowed_media_url(url, "getfvid") or url in [entry[1] for entry in ranked]:
            continue
        rank = 2 if "hd" in str(item["text"]).lower() else 1
        ranked.append((rank, url))
    if not ranked:
        return []
    return [(max(ranked, key=lambda entry: entry[0])[1], "video")]


def _redditdownloader_urls(markup: str) -> list[tuple[str, str]]:
    """Result anchors point at the site's own ``/download?url=`` endpoint,
    which wraps an acxcdn stream link whose JWT payload is the original
    Reddit URL. For videos that original is an HLS playlist, so the acxcdn
    link (which serves the merged MP4) is used as-is; still images unwrap
    straight to redd.it."""
    parser = _MediaHTML()
    parser.feed(markup)
    videos: list[tuple[int, str]] = []
    photos: list[tuple[str, str]] = []
    for item in parser.anchors:
        href = str(item["href"])
        inner = parse_qs(urlsplit(href).query).get("url", [""])[0]
        if not inner or (urlsplit(href).hostname or "").lower() != "redditdownloader.com":
            continue
        label = str(item["text"]).lower()
        original = _snapsave_original(inner)
        if "image" in label or "photo" in label:
            chosen = original if original and allowed_media_url(original, "redditdownloader") else inner
            kind = "photo"
        else:
            chosen = inner
            kind = "video"
        if not allowed_media_url(chosen, "redditdownloader"):
            continue
        if kind == "video":
            rank = 2 if "mp4" in label and "audio" in label else 1
            if chosen not in [entry[1] for entry in videos]:
                videos.append((rank, chosen))
        elif (chosen, kind) not in photos:
            photos.append((chosen, kind))
    if videos:
        return [(max(videos, key=lambda entry: entry[0])[1], "video")]
    return photos[:MAX_MEDIA_ITEMS]


def _streamabledl_urls(payload: object) -> list[tuple[str, str]]:
    """The JSON API returns signed CloudFront MP4s in ``result.files``.
    Prefer the full-size ``mp4`` file and ignore the smaller mobile cut."""
    if not isinstance(payload, dict) or not payload.get("success"):
        return []
    result = payload.get("result")
    files = result.get("files") if isinstance(result, dict) else None
    if not isinstance(files, list):
        return []
    best = None
    fallback = None
    for item in files:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str) or not url.startswith("https://"):
            continue
        if item.get("type") == "mp4":
            best = url
            break
        if fallback is None:
            fallback = url
    chosen = best or fallback
    return [(chosen, "video")] if chosen else []


def _weibovideo_urls(payload: object) -> list[tuple[str, str]]:
    """Simple parse API: ``data.video_url`` / ``data.formats`` for video posts
    and ``data.images`` for image posts. A few sites return the first image as
    ``video_url`` too, so only explicit video-shaped URLs become videos."""
    if not isinstance(payload, dict) or not payload.get("success"):
        return []
    data = payload.get("data")
    if not isinstance(data, dict):
        return []
    video_exts = (".mp4", ".webm", ".mov", ".m4v")
    videos: list[tuple[int, str]] = []
    for fmt in data.get("formats") or []:
        if not isinstance(fmt, dict):
            continue
        url = fmt.get("url")
        if not isinstance(url, str) or not url.startswith("https://"):
            continue
        ext = str(fmt.get("ext") or "").lower()
        path = urlsplit(url).path.lower()
        if ext in {"mp4", "webm", "mov", "m4v"} or path.endswith(video_exts):
            try:
                height = int(fmt.get("height") or 0)
            except (TypeError, ValueError):
                height = 0
            videos.append((height, url))
    for key in ("download_url", "video_url"):
        url = data.get(key)
        if not isinstance(url, str) or not url.startswith("https://"):
            continue
        path = urlsplit(url).path.lower()
        if path.endswith(video_exts) and url not in {u for _, u in videos}:
            videos.append((0, url))
    if videos:
        # Prefer the tallest explicit video format; stable tie keeps first.
        best = max(range(len(videos)), key=lambda i: (videos[i][0], -i))
        return [(videos[best][1], "video")]
    photos: list[str] = []
    for url in data.get("images") or []:
        if isinstance(url, str) and url.startswith("https://") and url not in photos:
            photos.append(url)
    return [(photo, "photo") for photo in photos[:MAX_MEDIA_ITEMS]]


def _snapdouyin_urls(payload: object) -> list[tuple[str, str]]:
    """The Laravel endpoint returns direct douyinvod MP4s (and images for
    photo posts) under ``data.downloads``; audio tracks are ignored."""
    if not isinstance(payload, dict) or not payload.get("success"):
        return []
    data = payload.get("data")
    downloads = data.get("downloads") if isinstance(data, dict) else None
    if not isinstance(downloads, list):
        return []
    videos: list[str] = []
    photos: list[str] = []
    for item in downloads:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str) or not allowed_media_url(url, "snapdouyin"):
            continue
        kind = item.get("type")
        if kind == "video" and url not in videos:
            videos.append(url)
        elif kind == "image" and url not in photos:
            photos.append(url)
    if videos:
        return [(videos[0], "video")]
    return [(photo, "photo") for photo in photos[:MAX_MEDIA_ITEMS]]


def _curl_session():
    if _curl_requests is None:
        raise ValueError("curl_cffi unavailable")
    return _curl_requests.Session(impersonate="chrome120")


def _tikdownloader_markup(url: str) -> str:
    """Cloudflare rejects plain TLS fingerprints on this host, so the tokenless
    ajaxSearch POST goes through a curl_cffi (browser-shaped) session."""
    headers = {"User-Agent": AGENT, "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
               "X-Requested-With": "XMLHttpRequest", "Origin": TIKDOWNLOADER_BASE,
               "Referer": TIKDOWNLOADER_BASE + "/id"}
    with _curl_session() as session:
        response = session.post(TIKDOWNLOADER_BASE + "/api/ajaxSearch",
                                data={"q": url, "vt": "id"}, headers=headers, timeout=20)
    if response.status_code >= 400:
        raise ValueError(f"tikdownloader HTTP {response.status_code}")
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        message = str(payload.get("msg") or payload.get("message") or "") if isinstance(payload, dict) else ""
        raise ValueError(message[:200] or "no usable media")
    return str(payload.get("data") or "")


def _savetik_markup(url: str) -> str:
    headers = {"User-Agent": AGENT, "X-Requested-With": "XMLHttpRequest",
               "Origin": SAVETIK_BASE, "Referer": SAVETIK_BASE + "/"}
    with _curl_session() as session:
        home = session.get(SAVETIK_BASE + "/", headers={"User-Agent": AGENT}, timeout=20)
        if home.status_code >= 400:
            raise ValueError(f"savetik HTTP {home.status_code}")
        exp = re.search(r"k_exp\s*=\s*['\"]([^'\"]+)['\"]", home.text or "")
        tok = re.search(r"k_token\s*=\s*['\"]([^'\"]+)['\"]", home.text or "")
        if not exp or not tok:
            raise ValueError("no form token")
        response = session.post(SAVETIK_BASE + "/api/ajaxSearch",
                                data={"q": url, "vt": "tiktok", "t": "media", "lang": "en", "v": "v2",
                                      "k_exp": exp.group(1), "k_token": tok.group(1)},
                                headers=headers, timeout=20)
    if response.status_code >= 400:
        raise ValueError(f"savetik HTTP {response.status_code}")
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        message = str(payload.get("msg") or payload.get("message") or "") if isinstance(payload, dict) else ""
        raise ValueError(message[:200] or "no usable media")
    return str(payload.get("data") or "")


def _js_int(value: object) -> int:
    if isinstance(value, bool):
        raise ValueError("invalid SnapTik challenge value")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        try:
            return int(text)
        except ValueError:
            return int(float(text))
    raise ValueError("invalid SnapTik challenge value")


def _js_add(left: object, right: object) -> object:
    """JS ``+``: string concatenation when either operand is a string."""
    if isinstance(left, str) or isinstance(right, str):
        return f"{left}{right}"
    return _js_int(left) + _js_int(right)


def _snaptik_challenge_result(challenge: dict) -> str:
    """Solve SnapTik's arithmetic verification challenge (JS semantics)."""
    kind = challenge.get("t")
    if kind == "b":
        return str(((_js_int(challenge["a"]) ^ _js_int(challenge["b"])) >> _js_int(challenge["s"])) & 255)
    if kind == "r":
        total: object = 0
        for item in challenge["n"]:
            total = _js_add(total, item)
        return str(_js_int(total) * 2 + 1)
    if kind == "c":
        word = challenge["w"]
        if not isinstance(word, (str, list)):
            raise ValueError("invalid SnapTik challenge")
        char = word[_js_int(challenge["i"])]
        if not isinstance(char, str) or len(char) != 1:
            raise ValueError("invalid SnapTik challenge")
        return str(ord(char) * _js_int(challenge["m"]))
    if kind == "m":
        return str((_js_int(_js_add(challenge["a"], challenge["b"])) % 100) * _js_int(challenge["c"]))
    if kind == "n":
        base = (_js_int(_js_add(challenge["a"], challenge["b"])) % 100) * _js_int(challenge["c"])
        return str(_js_add(base, challenge["a"]))
    raise ValueError("unknown SnapTik challenge")


def _snaptik_decrypt_challenge(challenge_id: str, payload_b64: str) -> dict:
    """AES-256-CBC-decrypt the token payload (key = sha256(salt:id))."""
    try:
        from cryptography.hazmat.primitives import padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError as exc:  # pragma: no cover - requirements installs it
        raise ValueError("cryptography unavailable") from exc
    raw = base64.b64decode(payload_b64)
    if len(raw) <= 16:
        raise ValueError("invalid SnapTik token payload")
    key = hashlib.sha256(f"{SNAPTIK_SALT}:{challenge_id}".encode()).digest()
    decryptor = Cipher(algorithms.AES(key), modes.CBC(raw[:16])).decryptor()
    padded = decryptor.update(raw[16:]) + decryptor.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    plain = unpadder.update(padded) + unpadder.finalize()
    challenge = json.loads(plain.decode("utf-8"))
    if not isinstance(challenge, dict):
        raise ValueError("invalid SnapTik challenge")
    return challenge


def _snaptik_urls(payload: object) -> list[tuple[str, str]]:
    """SnapTik extract result: the direct rapidcdn link is reliable, while
    the ``/api/hd`` proxy answers 403 to non-browser clients, so it is kept
    only as a last resort. Photo posts expose an ``images`` list instead."""
    if not isinstance(payload, dict) or payload.get("success") is not True:
        return []
    data = payload.get("data")
    if not isinstance(data, dict):
        return []

    def media_url(value: object) -> str:
        if isinstance(value, dict):
            value = next((value.get(key) for key in ("url", "src", "image", "href")
                          if isinstance(value.get(key), str)), "")
        if not isinstance(value, str) or not value:
            return ""
        url = urljoin(SNAPTIK_BASE + "/", value)
        return url if allowed_media_url(url, "snaptik") else ""

    images: list[tuple[str, str]] = []
    raw_images = data.get("images")
    if isinstance(raw_images, list):
        for item in raw_images[:MAX_MEDIA_ITEMS]:
            url = media_url(item)
            if url and (url, "photo") not in images:
                images.append((url, "photo"))
    if images:
        return images
    for key in ("imageUrl", "image_url", "photoUrl", "photo_url"):
        url = media_url(data.get(key))
        if url:
            return [(url, "photo")]
    # The watermarked field is deliberately not considered.
    for key in ("downloadUrl", "sdDownloadUrl", "hdDownloadUrl", "url"):
        url = media_url(data.get(key))
        if url:
            return [(url, "video")]
    return []


async def _mux_video_audio(video: Path, audio: Path | None, output: Path) -> bool:
    """Combine a Reddit video-only track with its audio track without re-encoding."""
    from .video_fit import _command

    command = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(video)]
    if audio is not None:
        command += ["-i", str(audio), "-map", "0:v:0", "-map", "1:a:0"]
    else:
        command += ["-map", "0:v:0"]
    command += ["-c", "copy", "-movflags", "+faststart", str(output)]
    try:
        code, _ = await _command(*command, timeout=120)
    except (TimeoutError, OSError):
        return False
    return code == 0 and output.is_file() and output.stat().st_size > 0


async def _vreddit_download(client: httpx.AsyncClient, video_id: str, folder: Path,
                            max_bytes: int) -> tuple[int, str]:
    """Fetch Reddit's own v.redd.it CDN files directly (no Reddit API call).

    The CDN is reachable even when www.reddit.com blocks the server. Try the
    best progressive video first, then fall back to smaller renditions.

    Intermediate files live in a private temp directory. Streaming delivery
    watches ``folder`` and would otherwise send the audio track on its own
    before the muxed video exists. Only the finished file is moved in.
    """
    import shutil
    import tempfile

    with tempfile.TemporaryDirectory(prefix="vreddit-") as work_name:
        work = Path(work_name)
        audio = work / "audio.mp4"
        try:
            has_audio = await _stream(client, f"https://v.redd.it/{video_id}/CMAF_AUDIO_128.mp4",
                                      "reddit", audio, max_bytes)
        except httpx.HTTPError:
            has_audio = False
        for height in (1080, 720, 480, 360):
            raw = work / f"video_{height}.mp4"
            try:
                got = await _stream(client, f"https://v.redd.it/{video_id}/CMAF_{height}.mp4",
                                    "reddit", raw, max_bytes)
            except httpx.HTTPError:
                got = False
            if not got:
                continue
            output = work / f"vreddit_{height}.mp4"
            try:
                ok = await _mux_video_audio(raw, audio if has_audio else None, output)
            finally:
                raw.unlink(missing_ok=True)
            # Too big once audio is added (or mux failed): try the next smaller rendition.
            if not ok or output.stat().st_size > max_bytes:
                output.unlink(missing_ok=True)
                continue
            shutil.move(str(output), str(folder / output.name))
            return 1, ""
        return 0, "no v.redd.it rendition within size limit"


async def download_web(name: str, link: PostLink, folder: Path, max_bytes: int,
                       cookie_file: Path | None = None) -> tuple[int, str]:
    """Extract then stream a complete set; a partial set never wins the race."""
    stateful_csrf = name in {
        "threadsdl", "ssstik", "fastdl", "threadster", "tvd", "savetwt",
        "snapsave", "tweeload", "getfvid", "redditdownloader", "snapdouyin",
    }
    try:
        # Some networks drop roughly half of the TLS handshakes to these hosts,
        # so a fresh connection usually succeeds where the first one failed.
        async with shared_client(timeout=httpx.Timeout(15, connect=3), follow_redirects=False,
                                     trust_env=False, headers={"User-Agent": AGENT},
                                     cookies=_threads_cookies(cookie_file) if name == "threads-page" else None,
                                     retries=3, isolated_cookies=stateful_csrf) as client:
            if name == "embed" and link.platform == "instagram":
                # Instagram serves the login wall to desktop-browser UAs and the
                # public media JSON to short/bot UAs, exactly like the download sites.
                response = await client.get(link.url.rstrip("/") + "/embed/",
                                            headers={"User-Agent": "Mozilla/5.0"})
                response.raise_for_status()
                if "This account is private" in response.text or "is_private\":true" in response.text:
                    return 0, "login required: private account"
                urls = _embed_media(response.text)
                source = "instagram"
            elif name == "threads-page" and link.platform == "threads" and re.search(r"/post/([A-Za-z0-9_-]+)", link.url):
                response = await client.get(link.url.split("?")[0], headers=CONTENT_HEADERS)
                if response.is_redirect and "/login/" in response.headers.get("location", ""):
                    return 0, "login required"
                response.raise_for_status()
                post_id = re.search(r"/post/([A-Za-z0-9_-]+)", link.url).group(1)
                urls = _threads_page_urls(response.text, post_id)
                source = "threads"
            elif name == "threadsdl" and link.platform == "threads":
                # This site renders the post server-side, unlike threads.com
                # itself which redirects anonymous visitors to /login/.
                form = None
                for attempt in range(4):
                    try:
                        form = await client.get(THREADS_BASE + "/")
                        break
                    except httpx.ConnectError:
                        if attempt == 3:
                            raise
                        await asyncio.sleep(0.4 * (attempt + 1))
                form.raise_for_status()
                token = re.search(r'name="authenticity_token" value="([^"]+)"', form.text)
                if not token:
                    return 0, "no form token"
                job = None
                for attempt in range(4):
                    try:
                        job = await client.post(
                            THREADS_BASE + "/download",
                            data={"authenticity_token": token.group(1), "url": link.url.split("?")[0]},
                            headers={"Referer": THREADS_BASE + "/", "Origin": THREADS_BASE},
                        )
                        break
                    except httpx.ConnectError:
                        if attempt == 3:
                            raise
                        await asyncio.sleep(0.4 * (attempt + 1))
                location = job.headers.get("location") or ""
                if job.is_redirect and "/download/" in location:
                    safe_job = _same_origin_url(THREADS_BASE, location)
                    if not safe_job:
                        return 0, "unsafe redirect target"
                    job_url = safe_job.rstrip("/")
                elif "/download/" in job.url.path:
                    safe_job = _same_origin_url(THREADS_BASE, str(job.url))
                    if not safe_job:
                        return 0, "unsafe redirect target"
                    job_url = safe_job.rstrip("/")
                else:
                    return 0, "post media unavailable"
                urls = []
                for _ in range(8):
                    try:
                        status = await client.get(job_url + "/status",
                                                  headers={"Turbo-Frame": "media_resolution"})
                    except httpx.ConnectError:
                        # The network sometimes drops every handshake to this
                        # host for a few seconds; the next poll usually works.
                        await asyncio.sleep(0.5)
                        continue
                    if status.status_code >= 400:
                        break
                    urls = _threadsdl_urls(status.text)
                    if urls or "retrieve media" in status.text:
                        break
                    await asyncio.sleep(0.5)
                source = "threads"
            elif name == "indown" and link.platform == "instagram":
                response = await client.post("https://indown.net/api/ajaxSearch",
                    data={"q": link.url.split("?")[0], "vt": "reel", "t": "media", "lang": "en", "v": "v2"},
                    headers={"X-Requested-With": "XMLHttpRequest", "Origin": "https://indown.net", "Referer": "https://indown.net/"})
                response.raise_for_status()
                payload = response.json()
                urls = _indown_urls(payload.get("data") or "") if payload.get("status") == "ok" else []
                if "/reel/" in urlsplit(link.url).path and any(kind == "video" for _, kind in urls):
                    urls = [(url, kind) for url, kind in urls if kind == "video"]
                source = "indown"
            elif name == "tiktokio" and link.platform == "tiktok":
                response = await client.post("https://tiktokio.com/api/v1/tk/html",
                    json={"vid": link.url.split("?")[0], "prefix": "tiktokio.com"},
                    headers={"Origin": "https://tiktokio.com", "Referer": "https://tiktokio.com/"})
                response.raise_for_status()
                urls = _tiktokio_urls(response.text)
                source = "tiktokio"
            elif name == "rapidsave" and link.platform == "reddit":
                response = await client.get("https://rapidsave.com/info", params={"url": link.url},
                                            headers={"Referer": "https://rapidsave.com/"})
                response.raise_for_status()
                video = _rapidsave_url(response.text)
                urls = [(video, "video")] if video else []
                source = "rapidsave"
            elif name == "vreddit" and link.platform == "reddit":
                # The post page is blocked, but RapidSave's answer names the
                # v.redd.it video id, and that CDN is reachable directly.
                response = await client.get("https://rapidsave.com/info", params={"url": link.url},
                                            headers={"Referer": "https://rapidsave.com/"})
                response.raise_for_status()
                match = re.search(r"v\.redd\.it/([A-Za-z0-9]{6,40})/", response.text)
                if not match:
                    return 0, "no v.redd.it video id"
                return await _vreddit_download(client, match.group(1), folder, max_bytes)
            elif name == "vette" and link.platform in {"instagram", "tiktok", "facebook", "reddit", "threads"}:
                if link.platform == "facebook" and not any(segment in urlsplit(link.url).path
                    for segment in ("/videos/", "/watch/", "/reel/")):
                    return 0, "video links only"
                response = await client.post(f"{VETTE_BASE}/api/download", json={"url": link.url})
                response.raise_for_status()
                payload = response.json()
                if not payload.get("success"):
                    return 0, str(payload.get("error") or "no usable media")[:200]
                urls = _vette_urls(payload, link.platform)
                source = "vette"
            elif name == "btch" and (
                (link.platform == "instagram" and "/reel/" in urlsplit(link.url).path)
                or (link.platform == "tiktok" and "/video/" in urlsplit(link.url).path)
                or (link.platform == "facebook" and any(segment in urlsplit(link.url).path for segment in ("/videos/", "/watch/", "/reel/")))
            ):
                platform = "twitter" if link.platform == "x" else link.platform
                response = await client.get(f"{BTCH_BASE}/api/download/{platform}", params={"url": link.url})
                response.raise_for_status()
                urls = _btch_urls(response.json(), link.platform)
                source = "btch"
            elif name == "ssstik" and link.platform == "tiktok":
                home = await client.get(SSSTIK_BASE + "/")
                home.raise_for_status()
                token = re.search(r"s_tt\s*=\s*'([^']+)'", home.text)
                if not token:
                    return 0, "no form token"
                response = await client.post(SSSTIK_BASE + "/abc?url=dl",
                    data={"id": link.url.split("?")[0], "locale": "id", "tt": token.group(1)},
                    headers={"Referer": SSSTIK_BASE + "/id", "Origin": SSSTIK_BASE,
                             "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                             "HX-Request": "true", "HX-Trigger": "submit", "HX-Target": "target"})
                response.raise_for_status()
                urls = _ssstik_urls(response.text)
                source = "ssstik"
            elif name == "snaptik" and link.platform == "tiktok":
                # SnapTik gates extraction behind a server-issued AES token:
                # decrypt the arithmetic challenge, answer it, and send the
                # result back in X-Verify as id:answer:_e:_h.
                snaptik_headers = {"Origin": SNAPTIK_BASE, "Referer": SNAPTIK_BASE + "/",
                                   "X-Requested-With": "XMLHttpRequest"}
                token_response = await client.post(
                    SNAPTIK_BASE + "/api/token", json={},
                    headers={**snaptik_headers, "Content-Type": "application/json"})
                token_response.raise_for_status()
                token_payload = token_response.json()
                challenge_id = str(token_payload.get("id") or "") if isinstance(token_payload, dict) else ""
                token_b64 = str(token_payload.get("p") or "") if isinstance(token_payload, dict) else ""
                if not challenge_id or not token_b64:
                    return 0, "no verification token"
                challenge = _snaptik_decrypt_challenge(challenge_id, token_b64)
                marker_e = str(challenge.pop("_e", ""))
                marker_h = str(challenge.pop("_h", ""))
                x_verify = f"{challenge_id}:{_snaptik_challenge_result(challenge)}:{marker_e}:{marker_h}"
                response = await client.get(
                    SNAPTIK_BASE + "/api/extract",
                    params={"url": link.url.split("?")[0]},
                    headers={**snaptik_headers, "X-Verify": x_verify})
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict) or payload.get("success") is not True:
                    message = ""
                    if isinstance(payload, dict):
                        message = str(payload.get("message") or payload.get("error") or "")
                    return 0, message[:200] or "no usable media"
                urls = _snaptik_urls(payload)
                source = "snaptik"
            elif name == "fastdl" and link.platform == "instagram":
                home = await client.get(FASTDL_BASE + "/en")
                home.raise_for_status()
                exp = re.search(r"k_exp\s*=\s*['\"]([^'\"]+)['\"]", home.text)
                tok = re.search(r"k_token\s*=\s*['\"]([^'\"]+)['\"]", home.text)
                if not exp or not tok:
                    return 0, "no form token"
                response = await client.post(FASTDL_BASE + "/api/ajaxSearch",
                    data={"q": link.url.split("?")[0], "vt": "reel", "t": "media", "lang": "en", "v": "v2",
                          "k_exp": exp.group(1), "k_token": tok.group(1)},
                    headers={"X-Requested-With": "XMLHttpRequest", "Origin": FASTDL_BASE, "Referer": FASTDL_BASE + "/en"})
                response.raise_for_status()
                payload = response.json()
                urls = _indown_urls(payload.get("data") or "", "fastdl") if payload.get("status") == "ok" else []
                if "/reel/" in urlsplit(link.url).path and any(kind == "video" for _, kind in urls):
                    urls = [(url, kind) for url, kind in urls if kind == "video"]
                source = "fastdl"
            elif name == "threadster" and link.platform == "threads":
                home = await client.get(THREADSTER_BASE + "/",
                                        headers={"Origin": THREADSTER_BASE, "Referer": THREADSTER_BASE + "/"})
                home.raise_for_status()
                cookie = (home.headers.get("set-cookie", "") or "").split(";")[0]
                clean = link.url.split("?")[0].replace("threads.com", "threads.net")
                headers = {"Origin": THREADSTER_BASE, "Referer": THREADSTER_BASE + "/",
                           "Content-Type": "application/x-www-form-urlencoded"}
                if cookie:
                    headers["Cookie"] = cookie
                response = await client.post(THREADSTER_BASE + "/download", data={"url": clean}, headers=headers)
                response.raise_for_status()
                urls = _threadster_urls(response.text)
                source = "threadster"
            elif name == "ctweb" and link.platform == "threads":
                # The frontend at threads-video-downloader.com posts its two
                # rotating hidden tokens plus the post URL to a ctweb.in API
                # endpoint, which answers with direct CDN anchors.
                home = await _safe_provider_request(client, "GET", CTWEB_BASE + "/", CTWEB_BASE)
                home.raise_for_status()
                tokens: dict[str, str] = {}
                for field in ("key_h", "api_"):
                    match = (re.search(rf'name="{field}"[^>]*value="([^"]*)"', home.text)
                             or re.search(rf'value="([^"]*)"[^>]*name="{field}"', home.text))
                    if not match:
                        return 0, "no form token"
                    tokens[field] = match.group(1)
                response = await _safe_provider_request(client, "POST", CTWEB_API, "https://api.ctweb.in",
                    data={**tokens, "postUrl": link.url.split("?")[0]},
                    headers={"Origin": CTWEB_BASE, "Referer": CTWEB_BASE + "/",
                             "Content-Type": "application/x-www-form-urlencoded",
                             "X-Requested-With": "XMLHttpRequest"})
                response.raise_for_status()
                urls = _ctweb_urls(response.text)
                source = "ctweb"
            elif name == "tvd" and link.platform == "x":
                # The site 301s / to its canonical host; follow redirects only
                # within the provider's own HTTPS domain.
                home = await _safe_provider_request(client, "GET", TVD_BASE + "/", TVD_BASE)
                home.raise_for_status()
                csrf = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', home.text)
                if not csrf:
                    return 0, "no form token"
                gql = re.search(r'name="gql" value="([^"]*)"', home.text)
                response = await _safe_provider_request(client, "POST", TVD_BASE + "/download", TVD_BASE,
                    data={"tweet": link.url.split("?")[0].replace("x.com", "twitter.com"),
                          "csrfmiddlewaretoken": csrf.group(1), "gql": gql.group(1) if gql else ""},
                    headers={"Referer": TVD_BASE + "/"})
                response.raise_for_status()
                urls = _tvd_urls(response.text)
                source = "tvd"
            elif name == "savetwt" and link.platform == "x":
                home = await client.get(SAVETWT_BASE + "/",
                                        headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"})
                home.raise_for_status()
                token = (re.search(r'name="_token" value="([^"]+)"', home.text)
                         or re.search(r'name="csrf-token" content="([^"]+)"', home.text))
                if not token:
                    return 0, "no form token"
                response = await client.post(SAVETWT_BASE + "/download",
                    data={"_token": token.group(1), "return_locale": "en",
                          "url": link.url.split("?")[0]},
                    headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json",
                             "X-Requested-With": "XMLHttpRequest", "Referer": SAVETWT_BASE + "/",
                             "Origin": SAVETWT_BASE})
                response.raise_for_status()
                payload = response.json()
                redirect = str(payload.get("redirect") or "") if isinstance(payload, dict) else ""
                if not redirect:
                    message = str(payload.get("message") or payload.get("error") or "") if isinstance(payload, dict) else ""
                    return 0, message[:200] or "no usable media"
                safe_redirect = _same_origin_url(SAVETWT_BASE, redirect)
                if not safe_redirect:
                    return 0, "unsafe redirect target"
                result = await client.get(safe_redirect,
                                          headers={"Referer": SAVETWT_BASE + "/"})
                result.raise_for_status()
                urls = _savetwt_urls(result.text)
                source = "savetwt"
            elif name == "snapsave" and link.platform in {"facebook", "instagram"}:
                if link.platform == "facebook" and not any(
                        segment in urlsplit(link.url).path
                        for segment in ("/videos/", "/watch/", "/reel/")):
                    return 0, "video links only"
                # The Facebook form lives at /id with a lang parameter; the
                # Instagram legacy form posts to the bare action endpoint.
                referer = SNAPSAVE_BASE + ("/id" if link.platform == "facebook" else "/")
                action = SNAPSAVE_BASE + ("/action.php?lang=id" if link.platform == "facebook"
                                          else "/action.php")
                headers = {"Origin": SNAPSAVE_BASE, "Referer": referer}
                home = await client.get(SNAPSAVE_BASE + "/id", headers=headers)
                home.raise_for_status()
                response = await client.post(action,
                    data={"url": link.url.split("?")[0]},
                    headers={**headers, "Content-Type": "application/x-www-form-urlencoded"})
                response.raise_for_status()
                urls = _snapsave_urls(_snapsave_decode(response.text), link.platform)
                if link.platform == "instagram" and "/reel/" in urlsplit(link.url).path \
                        and any(kind == "video" for _, kind in urls):
                    urls = [(url, kind) for url, kind in urls if kind == "video"]
                source = "snapsave"
            elif name == "tweeload" and link.platform == "x":
                await _safe_provider_request(client, "GET", TWELOAD_BASE + "/en", TWELOAD_BASE,
                                             headers={"Referer": TWELOAD_BASE + "/"})
                response = await _safe_provider_request(client, "POST", TWELOAD_BASE + "/en/download", TWELOAD_BASE,
                    data={"url": link.url.split("?")[0]},
                    headers={"Content-Type": "application/x-www-form-urlencoded",
                             "Referer": TWELOAD_BASE + "/"})
                response.raise_for_status()
                urls = _tweeload_urls(response.text)
                source = "tweeload"
            elif name == "getfvid" and link.platform == "facebook":
                if not any(segment in urlsplit(link.url).path
                           for segment in ("/videos/", "/watch/", "/reel/")):
                    return 0, "video links only"
                home = await _safe_provider_request(client, "GET", GETVID_BASE + "/", GETVID_BASE)
                home.raise_for_status()
                token = re.search(r'name="_token" value="([^"]+)"', home.text)
                if not token:
                    return 0, "no form token"
                response = await _safe_provider_request(client, "POST", GETVID_BASE + "/downloader", GETVID_BASE,
                    data={"_token": token.group(1), "url": link.url.split("?")[0]},
                    headers={"Origin": GETVID_BASE, "Referer": GETVID_BASE + "/",
                             "Content-Type": "application/x-www-form-urlencoded"})
                response.raise_for_status()
                urls = _getfvid_urls(response.text)
                source = "getfvid"
            elif name == "facebed" and link.platform == "facebook":
                parts = urlsplit(link.url)
                if not (parts.hostname or "").lower().endswith("facebook.com"):
                    return 0, "unsupported Facebook URL"
                target_url = urlunsplit(("https", "www.facebed.com", parts.path, parts.query, ""))
                response = await _safe_provider_request(
                    client, "GET", target_url, FACEBED_BASE,
                    headers={"User-Agent": DISCORDBOT_AGENT},
                )
                response.raise_for_status()
                allow_img = any(seg in parts.path for seg in ("/photo", "/share/p/", "/posts/"))
                urls = _og_embed_urls(response.text, "facebed", allow_image=allow_img)
                source = "facebed"
            elif name == "tnktok" and link.platform == "tiktok":
                parts = urlsplit(link.url)
                target_url = urlunsplit(("https", "tnktok.com", parts.path, "", ""))
                response = await _safe_provider_request(
                    client, "GET", target_url, TNKTOK_BASE,
                    headers={"User-Agent": DISCORDBOT_AGENT},
                )
                response.raise_for_status()
                urls = _og_embed_urls(response.text, "tnktok", allow_image=False)
                source = "tnktok"
            elif name == "savepin" and link.platform == "pinterest":
                response = await _safe_provider_request(
                    client, "GET", SAVEPIN_BASE + "/download.php", SAVEPIN_BASE,
                    params={"url": link.url, "lang": "en", "type": "redirect"},
                    headers={"Referer": SAVEPIN_BASE + "/"},
                )
                response.raise_for_status()
                urls = _savepin_urls(response.text)
                source = "savepin"
            elif name == "x2twitter" and link.platform == "x":
                response = await client.post(
                    X2TWITTER_BASE + "/api/ajaxSearch",
                    data={"q": link.url.split("?")[0], "lang": "en"},
                    headers={"X-Requested-With": "XMLHttpRequest",
                             "Origin": X2TWITTER_BASE, "Referer": X2TWITTER_BASE + "/"},
                )
                response.raise_for_status()
                payload = response.json()
                urls = _x2twitter_urls(payload.get("data") or "") if isinstance(payload, dict) and payload.get("status") == "ok" else []
                source = "x2twitter"
            elif name == "lovethreads" and link.platform == "threads":
                response = await client.post(
                    LOVETHREADS_BASE + "/api/ajaxSearch",
                    data={"q": link.url.split("?")[0], "t": "media", "lang": "en"},
                    headers={"X-Requested-With": "XMLHttpRequest",
                             "Origin": LOVETHREADS_BASE, "Referer": LOVETHREADS_BASE + "/"},
                )
                response.raise_for_status()
                payload = response.json()
                urls = _indown_urls(payload.get("data") or "", "lovethreads") if isinstance(payload, dict) and payload.get("status") == "ok" else []
                source = "lovethreads"
            elif name == "redditdownloader" and link.platform == "reddit":
                # This form fetches the post server-side before answering, which
                # can take longer than the shared web client's read timeout.
                slow = httpx.Timeout(60, connect=4)
                home = await _safe_provider_request(client, "GET", REDDITDOWNLOADER_BASE + "/", REDDITDOWNLOADER_BASE, timeout=slow)
                home.raise_for_status()
                token = re.search(r'name="csrf_token" value="([^"]+)"', home.text)
                if not token:
                    return 0, "no form token"
                response = await _safe_provider_request(client, "POST", REDDITDOWNLOADER_BASE + "/", REDDITDOWNLOADER_BASE,
                    data={"csrf_token": token.group(1), "url": link.url.split("?")[0]},
                    headers={"Referer": REDDITDOWNLOADER_BASE + "/",
                             "Content-Type": "application/x-www-form-urlencoded"},
                    timeout=slow)
                response.raise_for_status()
                urls = _redditdownloader_urls(response.text)
                source = "redditdownloader"
            elif name == "streamabledl" and link.platform == "streamable":
                code = link.post_id or ""
                if not re.fullmatch(r"[A-Za-z0-9]+", code):
                    return 0, "unsupported Streamable URL"
                # The site passes the bare video code as a JSON string body.
                response = await client.post(STREAMABLEDL_BASE + "/api/streamable",
                    content=json.dumps(code.lower()),
                    headers={"Content-Type": "application/json",
                             "Origin": STREAMABLEDL_BASE,
                             "Referer": f"{STREAMABLEDL_BASE}/{code}"})
                response.raise_for_status()
                urls = _streamabledl_urls(response.json())
                source = "streamabledl"
            elif name == "weibovideo" and link.platform in {"weibo", "douyin"}:
                response = await _safe_provider_request(
                    client, "GET",
                    WEIBOVIDEO_BASE + "/api/parse.php",
                    WEIBOVIDEO_BASE,
                    params={"url": link.url},
                    headers={"Accept": "application/json", "Referer": WEIBOVIDEO_BASE + "/"},
                )
                response.raise_for_status()
                urls = _weibovideo_urls(response.json())
                source = "weibovideo"
            elif name == "snapdouyin" and link.platform == "douyin":
                # The Laravel form resolves the post server-side; give it the
                # same generous read budget as the Reddit form.
                slow = httpx.Timeout(60, connect=4)
                home = await _safe_provider_request(client, "GET", SNAPDOUYIN_BASE + "/", SNAPDOUYIN_BASE, timeout=slow)
                home.raise_for_status()
                token = re.search(r'name="_token" value="([^"]+)"', home.text)
                if not token:
                    return 0, "no form token"
                response = await _safe_provider_request(client, "POST", SNAPDOUYIN_BASE + "/download", SNAPDOUYIN_BASE,
                    data={"_token": token.group(1), "tool": "video",
                          "language": "en", "url": link.url.split("?")[0]},
                    headers={"Accept": "application/json",
                             "X-Requested-With": "XMLHttpRequest",
                             "Origin": SNAPDOUYIN_BASE,
                             "Referer": SNAPDOUYIN_BASE + "/"},
                    timeout=slow)
                response.raise_for_status()
                urls = _snapdouyin_urls(response.json())
                source = "snapdouyin"
            elif name in {"tikdownloader", "savetik"} and link.platform in {"tiktok", "douyin"}:
                # Both hosts sit behind Cloudflare; resolve the result markup
                # with a browser-shaped curl_cffi session, then stream the
                # unwrapped CDN files with the shared httpx client below.
                resolver = _tikdownloader_markup if name == "tikdownloader" else _savetik_markup
                try:
                    markup = await asyncio.to_thread(resolver, link.url.split("?")[0])
                except Exception as exc:  # curl_cffi has its own error hierarchy
                    LOG.info("Web provider %s failed for %s: %s", name, link.platform, error_text(exc))
                    return 0, error_text(exc)
                urls = _tiktok_ajax_urls(markup, name)
                source = name
            else:
                return 0, "unsupported platform"
            if not urls:
                return 0, "no usable media"
            items = []
            for index, (url, kind) in enumerate(urls, 1):
                if name == "btch":
                    # Use the API's protected streaming endpoint; never fetch an
                    # arbitrary URL supplied by a third-party JSON response.
                    url = str(client.build_request("GET", f"{BTCH_BASE}/api/fetch-media", params={"url": url}).url)
                if not allowed_media_url(url, source):
                    return 0, "untrusted media host"
                suffix_url = parse_qs(urlsplit(url).query).get("url", [url])[0] if name == "vette" else url
                items.append((index, url, kind, suffix_url))

            async def fetch(item: tuple[int, str, str, str]) -> bool:
                index, url, kind, suffix_url = item
                output = folder / f"{name}_{index}{_suffix(suffix_url, kind)}"
                if kind == "video" and link.platform == "instagram":
                    raw = folder / f"{name}_{index}_raw.mp4"
                    try:
                        if await _stream(client, url, source, raw, min(max_bytes * 4, 200 * 1024 * 1024)):
                            if await fit_video(raw, output, max_bytes):
                                return True
                    finally:
                        raw.unlink(missing_ok=True)
                    return False
                return await _stream(client, url, source, output, max_bytes)

            if len(items) <= 1:
                count = 0
                for item in items:
                    if await fetch(item):
                        count += 1
            else:
                semaphore = asyncio.Semaphore(3)

                async def limited_fetch(item: tuple[int, str, str, str]) -> bool:
                    async with semaphore:
                        return await fetch(item)

                results = await asyncio.gather(*(limited_fetch(item) for item in items), return_exceptions=True)
                count = sum(1 for ok in results if ok is True)
            if count != len(urls):
                return 0, f"incomplete gallery ({count}/{len(urls)}); media may exceed upload limit"
            return count, ""
    except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, OverflowError, OSError) as exc:
        LOG.info("Web provider %s failed for %s: %s", name, link.platform, error_text(exc))
        return 0, error_text(exc)
