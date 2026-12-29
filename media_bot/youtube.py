"""YouTube format selection and three free download routes."""

from __future__ import annotations

import asyncio
import html
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from . import provider_memory
from .circuit_breaker import BREAKERS, is_permanent_error, provider_fault
from .cobalt import download_cobalt
from .cookiefile import netscape_jar
from .direct_providers import _stream, allowed_media_url
from .disk import LowDiskError, ensure_free_disk
from .download import DownloadError, _run
from .http import shared_client
from .links import PostLink
from .media_cache import MEDIA_CACHE
from .provider_metrics import METRICS
from .race import first_success
from .safety import ensure_public_url
from .trace import staged
from .video_fit import fit_video

LOG = logging.getLogger(__name__)
CHOICES = {"mp3", "360", "720", "1080"}


def suggest_choice(choice: str, max_bytes: int) -> str:
    """Cap requested video quality to what is likely to fit or be compressible.

    Very low upload limits still force a lower resolution, but mid-range limits
    may keep the requested resolution and rely on ffmpeg fitting when needed.
    """
    if choice == "mp3":
        return choice
    try:
        height = int(choice)
    except (TypeError, ValueError):
        return choice
    mb = 1024 * 1024
    if height >= 1080 and max_bytes < 45 * mb:
        height = 720
    if height >= 720 and max_bytes < 8 * mb:
        height = 360
    if height >= 360 and max_bytes < 3 * mb:
        height = 360
    return str(height) if str(height) in CHOICES else choice


def suggest_quality(kind: str, width: int | None, height: int | None,
                    duration: float | None, max_bytes: int) -> str:
    """Generalized quality suggestion for image/video posts (IG/Reddit/X/YouTube).

    Returns a textual quality hint that downstream providers can use to
    pick a smaller variant upfront, avoiding downloads that will ultimately
    be truncated or rejected.
    """
    mb = 1024 * 1024
    # Video-first logic (youTube-style)
    if duration is not None and duration > 0:
        if height is not None:
            if height >= 1080 and max_bytes < 45 * mb:
                return "720"
            if height >= 720 and max_bytes < 8 * mb:
                return "360"
            if height >= 360 and max_bytes < 3 * mb:
                return "360"
        # If we only have width, be conservative
        if width is not None and width > 1920 and max_bytes < 15 * mb:
            return "720"
        return str(height) if height else "720"
    # Image logic
    if kind == "image":
        if height is not None and width is not None:
            pixels = height * width
            if pixels > 4_000_000 and max_bytes < 8 * mb:
                return "small"  # downsized variant
            if pixels > 2_000_000 and max_bytes < 3 * mb:
                return "small"
        return "original"
    # Fallback
    return "original"




async def fetch_youtube_meta(url: str) -> tuple[str | None, str | None]:
    """Return ``(title, channel)`` from the public oEmbed endpoint (no API key)."""
    try:
        async with shared_client(timeout=httpx.Timeout(6, connect=3), trust_env=False) as client:
            response = await client.get("https://www.youtube.com/oembed", params={"url": url, "format": "json"})
            response.raise_for_status()
            data = response.json()
            title = data.get("title")
            author = data.get("author_name")
            return (
                title[:180] if isinstance(title, str) and title else None,
                author[:90] if isinstance(author, str) and author else None,
            )
    except (httpx.HTTPError, ValueError, TypeError):
        return None, None


async def fetch_youtube_title(url: str) -> str | None:
    """The public oEmbed endpoint supplies a title without a Google API key."""
    title, _ = await fetch_youtube_meta(url)
    return title


_UNSAFE_FILENAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
_NOISE = re.compile(
    r"\s*[\(\[][^)\]]*\b(?:official|officiel|video|audio|lyrics?|lyric|music|m/?v|mv|hd|hq|4k|8k|"
    r"remaster(?:ed)?|visuali[sz]er|clip|premiere)\b[^)\]]*[\)\]]",
    re.IGNORECASE,
)


def clean_song_name(text: str) -> str:
    text = _NOISE.sub(" ", text or "")
    text = _UNSAFE_FILENAME.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip(" .-_")


def song_filename(author: str | None, title: str | None, *, fallback: str = "youtube",
                  limit: int = 90) -> str:
    """Build ``Artist - Title.mp3`` while avoiding duplicated artist names."""
    clean_title = clean_song_name(title or "")
    clean_author = clean_song_name(author or "")
    if not clean_title:
        base = clean_song_name(fallback) or "youtube"
    elif clean_author and clean_author.casefold() not in clean_title.casefold():
        base = f"{clean_author} - {clean_title}"
    else:
        base = clean_title
    if len(base) > limit:
        base = base[:limit].rstrip(" .-_")
    return f"{base or 'youtube'}.mp3"

def gendownload_options(data: dict, choice: str, max_bytes: int) -> list[tuple[str, str]]:
    """Return candidate streams; prefer those likely to fit, but allow oversized for later ffmpeg fit."""
    preferred: list[tuple[int, str, str]] = []
    fallback: list[tuple[int, str, str]] = []
    for item in (data.get("formats") or [])[:40]:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str) or not allowed_media_url(url, "gendownload") or urlsplit(url).path != "/api/stream":
            continue
        size = item.get("filesize")
        oversized = isinstance(size, (int, float)) and size > max_bytes
        extension = item.get("ext")
        if choice == "mp3":
            if item.get("type") == "audio" and extension in {"mp3", "m4a", "webm"}:
                bucket = fallback if oversized else preferred
                bucket.append((1 if extension == "mp3" else 0, url, extension))
        elif item.get("type") == "video" and extension == "mp4":
            match = re.search(r"(\d{3,4})p", str(item.get("label", "")), re.IGNORECASE)
            height = int(match.group(1)) if match else 0
            if height and height <= int(choice):
                bucket = fallback if oversized else preferred
                bucket.append((height, url, "mp4"))
    preferred.sort(key=lambda entry: entry[0], reverse=True)
    fallback.sort(key=lambda entry: entry[0], reverse=True)
    ordered = preferred + fallback
    return [(url, ext) for _, url, ext in ordered[:5]]


async def _to_mp3(source: Path, target: Path, max_bytes: int) -> bool:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(source),
        "-vn", "-b:a", "128k", str(target),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        await asyncio.wait_for(proc.communicate(), timeout=60)
    except (TimeoutError, asyncio.CancelledError):
        proc.kill()
        await proc.communicate()
        if target.exists():
            target.unlink()
        raise
    valid = proc.returncode == 0 and target.is_file() and 0 < target.stat().st_size <= max_bytes
    if not valid:
        target.unlink(missing_ok=True)
    return valid


async def _gendownload(link: PostLink, folder: Path, choice: str, upload_limit: int,
                        download_ceiling: int) -> tuple[int, str]:
    for attempt in range(2):
        try:
            # The stream endpoint generates the file on demand; headers can
            # take >15s on a cold cache, so the read timeout must allow that.
            async with shared_client(timeout=httpx.Timeout(30, connect=5), follow_redirects=False, trust_env=False) as client:
                response = await client.post("https://gendownload.com/api/extract", json={"url": link.url})
                response.raise_for_status()
                options = gendownload_options(response.json(), choice, upload_limit)
                for index, (url, ext) in enumerate(options, 1):
                    downloaded = folder / f"source_{index}.{ext}"
                    # Allow saving up to download_ceiling; final fit/acceptance happens later.
                    if not await _stream(client, url, "gendownload", downloaded, download_ceiling):
                        continue
                    if choice == "mp3" and ext != "mp3":
                        if await _to_mp3(downloaded, folder / "youtube.mp3", upload_limit):
                            return 1, ""
                    else:
                        downloaded.rename(folder / ("youtube.mp3" if choice == "mp3" else "youtube.mp4"))
                        return 1, ""
                return 0, "uygun kalite bulunamadı"
        except (httpx.ConnectError, httpx.ReadError, httpx.TimeoutException) as exc:
            if attempt == 0:
                await asyncio.sleep(1)
                continue
            return 0, (str(exc) or type(exc).__name__)[:180]
        except (httpx.HTTPError, ValueError, TypeError, OSError) as exc:
            return 0, (str(exc) or type(exc).__name__)[:180]
    return 0, "medya bulunamadı"


CONVERT1S_BASE = "https://hub.convert1s.com"
CONVERT1S_ORIGIN = "https://media.ytmp3.gg"
CONVERT1S_FALLBACK_HOST = "mmmnmmnmmmnmrnm.shop"
CONVERT1S_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"


def _convert1s_host_ok(host: str, declared: str) -> bool:
    """The download host is issued per conversion (the start response names
    it in ``domain``); only that exact host is trusted, never a bare suffix
    taken from a third-party payload."""
    host = host.lower().rstrip(".")
    declared = declared.lower().rstrip(".")
    if declared:
        return host == declared
    return host == CONVERT1S_FALLBACK_HOST or host.endswith("." + CONVERT1S_FALLBACK_HOST)


async def _stream_convert1s(client: httpx.AsyncClient, url: str, declared_host: str,
                            output: Path, max_bytes: int) -> bool:
    first_host = (urlsplit(url).hostname or "").lower()
    if not _convert1s_host_ok(first_host, declared_host):
        return False
    for _ in range(4):
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.username or parts.password
                or parts.port not in {None, 443} or (parts.hostname or "").lower() != first_host):
            return False
        if not await ensure_public_url(url):
            return False
        async with client.stream("GET", url, follow_redirects=False) as response:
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
            with output.open("wb") as file:
                async for chunk in response.aiter_bytes(64 * 1024):
                    size += len(chunk)
                    if size > max_bytes:
                        file.close()
                        output.unlink(missing_ok=True)
                        return False
                    file.write(chunk)
            if size:
                return True
            output.unlink(missing_ok=True)
            return False
    return False


async def _convert1s(link: PostLink, folder: Path, choice: str, upload_limit: int,
                     download_ceiling: int) -> tuple[int, str]:
    """Convert1s (media.ytmp3.gg hub): POST a conversion job, poll its
    per-job status URL until complete, then stream the finished file."""
    headers = {"Origin": CONVERT1S_ORIGIN, "Referer": CONVERT1S_ORIGIN + "/",
               "Content-Type": "application/json", "User-Agent": CONVERT1S_UA}
    if choice == "mp3":
        output = {"type": "audio", "format": "mp3", "quality": "320kbps"}
    else:
        output = {"type": "video", "format": "mp4", "quality": f"{choice}p"}
    payload = {"url": link.url, "os": "macos", "output": output, "audio": {"bitrate": "128k"}}
    try:
        async with shared_client(timeout=httpx.Timeout(30, connect=5), follow_redirects=False, trust_env=False) as client:
            response = await client.post(CONVERT1S_BASE + "/api/download", json=payload, headers=headers)
            response.raise_for_status()
            start = response.json()
            status_url = start.get("statusUrl")
            declared = str(start.get("domain") or "")
            if not isinstance(status_url, str):
                return 0, "uygun kalite bulunamadı"
            sp = urlsplit(status_url)
            if (sp.scheme != "https" or sp.username or sp.password
                    or sp.port not in {None, 443}
                    or not _convert1s_host_ok(sp.hostname or "", declared)
                    or not await ensure_public_url(status_url)):
                return 0, "uygun kalite bulunamadı"
            download_url = ""
            # Poll quickly at first (short jobs finish in a second or two), then
            # back off to 2.5 s. Same ~50 s overall budget as the old fixed 2 s loop.
            delay = 0.5
            waited = 0.0
            while waited < 50.0:
                await asyncio.sleep(delay)
                waited += delay
                delay = min(delay * 1.5, 2.5)
                poll = await client.get(status_url, headers=headers)
                poll.raise_for_status()
                state = poll.json()
                status = state.get("status")
                if status == "completed":
                    candidate = state.get("downloadUrl")
                    if not isinstance(candidate, str) or not _convert1s_host_ok(urlsplit(candidate).hostname or "", declared):
                        return 0, "uygun kalite bulunamadı"
                    download_url = candidate
                    break
                if status in {"error", "failed"}:
                    return 0, str(state.get("error") or "medya bulunamadı")[:180]
            if not download_url:
                return 0, "zaman aşımı"
            raw_ext = Path(urlsplit(download_url).path).suffix.lower().lstrip(".")
            ext = raw_ext if raw_ext in {"mp3", "mp4", "m4a", "webm", "mkv", "mov"} else ("mp3" if choice == "mp3" else "mp4")
            source = folder / f"source.{ext}"
            if not await _stream_convert1s(client, download_url, declared, source, download_ceiling):
                return 0, "medya alınamadı"
            if choice == "mp3" and ext != "mp3":
                if await _to_mp3(source, folder / "youtube.mp3", upload_limit):
                    return 1, ""
                return 0, "ses alınamadı"
            source.rename(folder / ("youtube.mp3" if choice == "mp3" else "youtube.mp4"))
            return 1, ""
    except (httpx.HTTPError, ValueError, TypeError, OSError) as exc:
        return 0, (str(exc) or type(exc).__name__)[:180]


async def _yt_dlp(link: PostLink, folder: Path, choice: str, upload_limit: int,
                   download_ceiling: int, cookie_file: Path | None) -> tuple[int, str]:
    base = [sys.executable, "-m", "yt_dlp", "--no-config", "--no-playlist",
               "--socket-timeout", "15",
               "--retries", "2", "--fragment-retries", "2", "--extractor-retries", "1",
               "--concurrent-fragments", "4", "--no-part",
               "--max-filesize", str(download_ceiling),
               "-o", str(folder / "youtube.%(ext)s")]
    if os.getenv("YTDLP_REMOTE_EJS", "0") == "1":
        base.extend(("--remote-components", "ejs:github"))
    if cookie_file:
        jar = netscape_jar(cookie_file)
        if jar:
            base.extend(("--cookies", str(jar)))
    if choice == "mp3":
        audio_args = ["-f", "ba/b", "-x", "--audio-format", "mp3", "--audio-quality", "128K"]
        last = (1, "ses alınamadı")
        for client in ("tv,web_embedded", "web_embedded,web,tv", "web_safari,web_embedded,tv"):
            command = [*base, "--extractor-args", f"youtube:player-client={client}",
                       *audio_args, link.url]
            last = await _run(command, timeout=60, folder=folder, max_total_bytes=download_ceiling * 2)
            if last[0] == 0 or "HTTP Error 403" not in last[1]:
                return last
            for partial in folder.glob("youtube.*"):
                if partial.is_file():
                    partial.unlink(missing_ok=True)
        return last
    else:
        # Prefer the requested height, then step down only when the result is
        # missing/oversize. A failed 403/network attempt is not retried lower.
        heights = [int(choice)]
        for lower in (720, 480, 360):
            if lower < heights[0]:
                heights.append(lower)
        last = (1, "uygun kalite bulunamadı")
        # Prefer formats likely to fit upload limit, but allow larger sources up to
        # download_ceiling so we can try ffmpeg fitting when needed.
        video_budget = int(upload_limit * 0.75)
        audio_budget = max(upload_limit - video_budget, 128 * 1024)
        size_hints = ("max-filesize", "larger than", "requested format", "no video formats")
        for height in heights:
            format_candidates = [
                (f"bv[vcodec^=avc1][height<={height}][filesize<{video_budget}]"
                 f"+ba[ext=m4a][filesize<{audio_budget}]"
                 f"/b[ext=mp4][height<={height}][filesize<{upload_limit}]"),
                (f"bv[vcodec^=avc1][height<={height}][filesize<{download_ceiling}]"
                 f"+ba[ext=m4a]/b[ext=mp4][height<={height}][filesize<{download_ceiling}]"),
                f"bv*[height<={height}]+ba/b[height<={height}]/b",
            ]
            for formats in format_candidates:
                command = [*base, "-f", formats, "--merge-output-format", "mp4", link.url]
                code, error = await _run(command, timeout=90, folder=folder,
                                         max_total_bytes=download_ceiling * 2)
                last = (code, error)
                if await _pick_uploadable(folder, choice, upload_limit, download_ceiling):
                    return (0, "")
                for partial in folder.glob("youtube.*"):
                    if partial.is_file() and not partial.name.startswith("youtube_fit_"):
                        partial.unlink(missing_ok=True)
                if code != 0 and not any(hint in (error or "").lower() for hint in size_hints):
                    break
        return last


def _selected_file(folder: Path, choice: str, max_bytes: int) -> Path | None:
    suffix = ".mp3" if choice == "mp3" else ".mp4"
    for path in folder.glob("*"):
        if path.is_file() and path.suffix.lower() == suffix and 0 < path.stat().st_size <= max_bytes:
            return path
    return None


async def _pick_uploadable(folder: Path, choice: str, upload_limit: int, download_ceiling: int) -> Path | None:
    selected = _selected_file(folder, choice, upload_limit)
    if selected:
        return selected
    if choice == "mp3":
        return None
    suffix = ".mp4"
    candidates = [
        p for p in folder.glob("*")
        if p.is_file() and p.suffix.lower() == suffix and upload_limit < p.stat().st_size <= download_ceiling
    ]
    if not candidates:
        return None
    source = max(candidates, key=lambda p: p.stat().st_size)
    for max_height in (720, 480, 360):
        target = folder / f"youtube_fit_{max_height}p.mp4"
        target.unlink(missing_ok=True)
        if await fit_video(source, target, upload_limit, force=True, max_height=max_height):
            return target
    return None


async def video_height(path: Path) -> int | None:
    """Read the delivered video's actual height without blocking Discord's event loop."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=height", "-of", "default=nokey=1:noprint_wrappers=1",
            str(path), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            output, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
        except (TimeoutError, asyncio.CancelledError):
            proc.kill()
            await proc.communicate()
            raise
        height = int(output.strip()) if proc.returncode == 0 else 0
        return height if height > 0 else None
    except (TimeoutError, OSError, ValueError):
        return None


@staged("download")
async def download_youtube(link: PostLink, folder: Path, choice: str, max_bytes: int,
                           cookie_file: Path | None, cobalt_url: str | None,
                           cobalt_key: str | None) -> tuple[Path, str]:
    if choice not in CHOICES:
        raise ValueError("Geçersiz YouTube seçeneği")
    upload_limit = max_bytes
    download_ceiling = min(max(upload_limit * 4, upload_limit + 40 * 1024 * 1024), 250 * 1024 * 1024)
    try:
        ensure_free_disk(folder)
    except LowDiskError as exc:
        raise DownloadError(str(exc)) from exc
    effective = suggest_choice(choice, upload_limit)
    if effective != choice:
        LOG.info("YouTube kalite ön tahmini: %sp -> %sp (limit ~%d MB)", choice, effective, upload_limit // (1024 * 1024))
    choice = effective
    cache_variant = f"{choice}|{upload_limit}"
    sf_key: str | None = None
    if MEDIA_CACHE.enabled:
        cached = await asyncio.to_thread(MEDIA_CACHE.get, "youtube", link.url, bool(cookie_file), cache_variant)
        if cached:
            copied = await asyncio.to_thread(MEDIA_CACHE.copy_to, cached, folder)
            usable = [p for p in copied if p.is_file() and 0 < p.stat().st_size <= upload_limit]
            if usable:
                await asyncio.to_thread(METRICS.record_winner, "youtube", f"{cached.provider}-cache")
                LOG.info("YouTube %s served from media cache via %s", choice, cached.provider)
                return usable[0], cached.provider
        if hasattr(MEDIA_CACHE, "singleflight_start"):
            sf_key = MEDIA_CACHE.key_for("youtube", link.url, bool(cookie_file), cache_variant)
            leader, fut = await MEDIA_CACHE.singleflight_start(sf_key)
            if not leader:
                try:
                    await asyncio.wait_for(asyncio.shield(fut), timeout=160)
                except Exception:
                    pass
                cached = await asyncio.to_thread(MEDIA_CACHE.get, "youtube", link.url, bool(cookie_file), cache_variant)
                if cached:
                    copied = await asyncio.to_thread(MEDIA_CACHE.copy_to, cached, folder)
                    usable = [p for p in copied if p.is_file() and 0 < p.stat().st_size <= upload_limit]
                    if usable:
                        await asyncio.to_thread(METRICS.record_winner, "youtube", f"{cached.provider}-cache")
                        LOG.info("YouTube %s served from singleflight cache via %s", choice, cached.provider)
                        return usable[0], cached.provider
            else:
                pass
    providers = ["cobalt", "gendownload"] if cobalt_url else ["gendownload"]
    providers += ["convert1s", "yt-dlp"]
    failures = []

    async def attempt(name: str) -> tuple[Path, str] | None:
        started = time.monotonic()
        if not BREAKERS.allow(name, "youtube"):
            await asyncio.to_thread(METRICS.record, "youtube", name, "skipped", 0)
            failures.append(f"{name}: geçici olarak atlandı")
            return None
        target = folder / name
        reported = False
        try:
            target.mkdir(parents=True, exist_ok=True)
            if name == "gendownload":
                count, error = await asyncio.wait_for(
                    _gendownload(link, target, choice, upload_limit, download_ceiling), timeout=90,
                )
            elif name == "convert1s":
                count, error = await asyncio.wait_for(
                    _convert1s(link, target, choice, upload_limit, download_ceiling), timeout=90,
                )
            elif name == "cobalt":
                # Let cobalt download up to ceiling; compress to upload limit if needed.
                count, error = await asyncio.wait_for(
                    download_cobalt(link.url, target, download_ceiling, cobalt_url, cobalt_key,
                                    audio=choice == "mp3", video_quality=720 if choice == "mp3" else int(choice)),
                    timeout=45,
                )
            else:
                count, error = await asyncio.wait_for(
                    _yt_dlp(link, target, choice, upload_limit, download_ceiling, cookie_file),
                    timeout=150,
                )
            selected = await _pick_uploadable(target, choice, upload_limit, download_ceiling)
            if selected:
                BREAKERS.success(name, "youtube")
                reported = True
                await asyncio.to_thread(METRICS.record, "youtube", name, "success", int((time.monotonic() - started) * 1000))
                await asyncio.to_thread(MEDIA_CACHE.put, "youtube", link.url, bool(cookie_file), name, [selected], cache_variant)
                LOG.info("YouTube %s from %s", choice, name)
                return selected, name
            fault = provider_fault(error)
            permanent = is_permanent_error(error)
            opened = BREAKERS.failure(name, "youtube", permanent=permanent) if (fault or permanent) else None
            if opened is None:
                BREAKERS.neutral(name, "youtube")
            elif opened:
                LOG.warning("Provider cooldown opened: %s/youtube", name)
            reported = True
            fault = fault or permanent
            outcome = ("fault" if fault else "private" if error and
                       any(hint in error.casefold() for hint in ("private", "login")) else
                       "no_media" if not error else "error")
            await asyncio.to_thread(METRICS.record, "youtube", name, outcome, int((time.monotonic() - started) * 1000))
            failures.append(f"{name}: {error or 'uygun dosya yok'}")
        except TimeoutError as exc:
            if BREAKERS.failure(name, "youtube"):
                LOG.warning("Provider cooldown opened: %s/youtube", name)
            reported = True
            await asyncio.to_thread(METRICS.record, "youtube", name, "fault", int((time.monotonic() - started) * 1000))
            failures.append(f"{name}: {type(exc).__name__}")
        except OSError as exc:
            BREAKERS.neutral(name, "youtube")
            reported = True
            await asyncio.to_thread(METRICS.record, "youtube", name, "unavailable", int((time.monotonic() - started) * 1000))
            failures.append(f"{name}: {type(exc).__name__}")
        finally:
            if not reported:
                BREAKERS.abandon(name, "youtube")
                outcome = "cancelled" if asyncio.current_task().cancelling() else "error"
                await asyncio.to_thread(METRICS.record, "youtube", name, outcome, int((time.monotonic() - started) * 1000))
        return None

    key = f"youtube:{choice}"
    preferred = await provider_memory.preferred(key, "youtube", choice)
    # Preferred provider runs alone; the rest only start if it fails or is slow.
    ordered = await provider_memory.ranked("youtube", providers)
    grace = await asyncio.to_thread(
        provider_memory.hedge_seconds, 5.0 if choice == "mp3" else 8.0,
        platform="youtube", provider=preferred,
    )
    try:
        result = await first_success(ordered, attempt, priority=preferred, grace=grace)
        if result is not None:
            if sf_key is not None:
                await MEDIA_CACHE.singleflight_finish(sf_key, result[1])
                sf_key = None
            provider_memory.remember(key, result[1])
            await asyncio.to_thread(METRICS.record_winner, "youtube", result[1], choice)
            return result
        if sf_key is not None:
            await MEDIA_CACHE.singleflight_finish(sf_key, None)
            sf_key = None
        provider_memory.forget(key)
        raise DownloadError("Seçilen format alınamadı. " + "; ".join(failures)[:400])
    except BaseException as exc:
        if sf_key is not None:
            await MEDIA_CACHE.singleflight_finish(sf_key, None, exc if isinstance(exc, Exception) else None)
            sf_key = None
        raise


async def fetch_playlist_links(url: str, *, limit: int = 5) -> list[PostLink]:
    """Return up to ``limit`` public YouTube video links from a playlist URL."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme != "https" or host not in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        return []
    if "list=" not in parts.query:
        return []
    cap = max(1, min(int(limit), 10))
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "yt_dlp", "--no-config",
        "--flat-playlist", "--playlist-end", str(cap),
        "--print", "https://www.youtube.com/watch?v=%(id)s",
        url.strip(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
    except (TimeoutError, asyncio.CancelledError) as exc:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.communicate()
        if isinstance(exc, asyncio.CancelledError):
            raise
        return []
    if proc.returncode != 0:
        return []
    links: list[PostLink] = []
    seen: set[str] = set()
    for line in stdout.decode("utf-8", "replace").splitlines():
        candidate = line.strip()
        vid = re.search(r"v=([A-Za-z0-9_-]{11})(?:&|$)", candidate)
        if not vid:
            continue
        video_id = vid.group(1)
        if video_id in seen:
            continue
        seen.add(video_id)
        links.append(PostLink("youtube", f"https://www.youtube.com/watch?v={video_id}", video_id))
        if len(links) >= cap:
            break
    return links


_VTT_TAG_RE = re.compile(r"<[^>]+>")


def _parse_vtt(text: str) -> str:
    """Strip WebVTT headers, timestamps, tags, and rolling duplicates."""
    lines: list[str] = []
    skip_block = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            skip_block = False
            continue
        if skip_block:
            continue
        upper = line.upper()
        if upper.startswith(("WEBVTT", "KIND:", "LANGUAGE:")):
            continue
        if upper.startswith(("NOTE", "STYLE", "REGION")):
            skip_block = True
            continue
        if "-->" in line or line.isdigit():
            continue
        clean = html.unescape(_VTT_TAG_RE.sub("", line)).strip()
        clean = re.sub(r"\s+", " ", clean)
        if not clean:
            continue
        if lines and lines[-1] == clean:
            continue
        lines.append(clean)
    return "\n".join(lines)


async def fetch_youtube_transcript(url: str, *, lang: str = "tr,en",
                                   cookie_file: Path | None = None) -> str | None:
    """Download and clean YouTube subtitles/auto-captions as plain text."""
    raw_url = (url or "").strip()
    parts = urlsplit(raw_url)
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme != "https" or host not in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}:
        return None
    sub_lang = re.sub(r"[^A-Za-z0-9_.,-]", "", (lang or "tr,en").strip())[:40] or "tr,en"
    preferred = [item.strip().lower() for item in sub_lang.split(",") if item.strip()]
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        cmd = [
            sys.executable, "-m", "yt_dlp", "--no-config", "--no-playlist",
            "--skip-download", "--write-sub", "--write-auto-sub",
            "--sub-lang", sub_lang, "--sub-format", "vtt",
            "--socket-timeout", "15",
            "-o", str(folder / "sub.%(ext)s"),
        ]
        if cookie_file:
            jar = netscape_jar(cookie_file)
            if jar:
                cmd.extend(("--cookies", str(jar)))
        cmd.append(raw_url)
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            await asyncio.wait_for(proc.communicate(), timeout=35)
        except (TimeoutError, asyncio.CancelledError) as exc:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await proc.communicate()
            if isinstance(exc, asyncio.CancelledError):
                raise
            return None
        vtt_files = sorted(folder.glob("*.vtt"))
        if not vtt_files:
            return None

        def _rank(path: Path) -> int:
            name = path.name.lower()
            for idx, code in enumerate(preferred):
                if f".{code}." in name or name.endswith(f".{code}.vtt"):
                    return idx
            return len(preferred)

        chosen = min(vtt_files, key=_rank)
        try:
            text = _parse_vtt(chosen.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            return None
        return text or None
