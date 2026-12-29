"""Independent media download routes with fast, staggered fallbacks."""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import sys
import time
import httpx
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import urlsplit

from . import provider_memory
from .circuit_breaker import BREAKERS, is_permanent_error, provider_fault
from .cobalt import download_cobalt
from .cookiefile import netscape_jar
from .direct_providers import (
    canonical_facebook_post,
    download_direct,
    download_vxtwitter,
)
from .disk import LowDiskError, ensure_free_disk
from .gendownload import download_gendownload
from .highlight_state import HIGHLIGHTS, format_wait, highlight_id
from .indownio import download_indownio, is_rate_limited_message
from .limits import MAX_MEDIA_ITEMS
from .links import PostLink
from .media_cache import MEDIA_CACHE, wait_shared
from .provider_metrics import METRICS
from .race import first_success
from .sizes import estimate_reddit_media_bytes
from .threads_links import highlight_post_link
from .trace import attempt_failed, staged
from .web_providers import download_web

LOG = logging.getLogger(__name__)
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
MEDIA_SUFFIXES = {".mp4", ".mov", ".webm", ".m4v", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp3"}
PROCESS_TIMEOUT = 90
# A story/highlight is a single small file. Waiting too long for the first
# provider keeps the user's queue locked, so give up quickly and hedge/fallback.
STORY_FIRST_TIMEOUT = 12
# Highlight albums can contain many media items and take longer to finish than
# a single story. Let indown complete its whole gallery before falling back.
HIGHLIGHT_FIRST_TIMEOUT = 45
# Without a remembered provider every route used to start at once, so the two
# fastest ones downloaded the same files twice. Start them a little apart; a
# provider that has not started when another one claims the stream never runs.
STREAM_RACE_STAGGER = 0.5
NO_MEDIA_RESULTS = {"no usable media", "no uploadable media"}
PRIVATE_HINTS = ("login", "private", "authrequired")
BOT_CHECK_HINTS = (
    "sign in to confirm",
    "not a bot",
    "confirm you’re not a bot",
    "confirm you're not a bot",
    "use --cookies-from-browser",
    "use --cookies",
)


def looks_private(error: str) -> bool:
    """Providers say "login required" / "private" when the account is not public."""
    lowered = error.lower()
    return any(hint in lowered for hint in PRIVATE_HINTS)


def looks_bot_check(error: str) -> bool:
    """YouTube (and some sites) ask to prove the client is not automated."""
    text = error.casefold()
    return any(hint in text for hint in BOT_CHECK_HINTS)


class DownloadError(Exception):
    pass


def provider_variant(link: PostLink) -> str:
    """Short context key so a reel and a story learn providers separately."""
    path = urlsplit(link.url).path.lower()
    if link.platform == "instagram":
        if "highlights" in path:
            return "highlight"
        if "/stories/" in path:
            return "story"
        if "/reel" in path or "/reels" in path:
            return "reel"
        return "post"
    if link.platform == "threads":
        return "short" if re.search(r"/(?:share|t|s)/", link.url) else "post"
    return ""


def media_files(folder: Path, max_bytes: int) -> list[Path]:
    def natural_key(path: Path) -> list[tuple[int, str | int]]:
        return [(1, int(part)) if part.isdigit() else (0, part.lower())
                for part in re.split(r"(\d+)", str(path.relative_to(folder)))]

    files = sorted((p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in MEDIA_SUFFIXES), key=natural_key)
    return [p for p in files if 0 < p.stat().st_size <= max_bytes][:MAX_MEDIA_ITEMS]


async def _run(command: list[str], timeout: int = PROCESS_TIMEOUT, folder: Path | None = None, max_total_bytes: int | None = None) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    communication = asyncio.create_task(proc.communicate())
    deadline = asyncio.get_running_loop().time() + timeout
    try:
        while not communication.done():
            try:
                await asyncio.wait_for(asyncio.shield(communication), timeout=1)
            except TimeoutError:
                if asyncio.get_running_loop().time() >= deadline:
                    if proc.returncode is None:
                        try:
                            proc.kill()
                        except ProcessLookupError:
                            pass
                    await communication
                    return -1, "zaman aşımı"
                if folder and max_total_bytes:
                    try:
                        total = sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())
                    except OSError:
                        total = 0
                    if total > max_total_bytes:
                        if proc.returncode is None:
                            try:
                                proc.kill()
                            except ProcessLookupError:
                                pass
                        await communication
                        return -1, "geçici dosya sınırı aşıldı"
    except asyncio.CancelledError:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await communication
        raise
    _, stderr = communication.result()
    return proc.returncode or 0, stderr.decode("utf-8", "replace")[-1200:]


def _cookies(cookie_file: Path | None) -> list[str]:
    jar = netscape_jar(cookie_file)
    return ["--cookies", str(jar)] if jar else []


def _yt_dlp_format(max_bytes: int) -> str:
    mb = max(8, max_bytes // (1024 * 1024))
    # Prefer formats that are likely to fit the Discord upload limit before download.
    return (
        f"bv*[ext=mp4][filesize<{mb}M]+ba[ext=m4a][filesize<{max(2, mb // 8)}M]/"
        f"b[ext=mp4][filesize<{mb}M]/"
        f"bv*[filesize<{mb}M]+ba/best[filesize<{mb}M]/bv*+ba/best"
    )


async def _yt_dlp(link: PostLink, folder: Path, max_bytes: int, cookie_file: Path | None) -> tuple[int, str]:
    format_args = (
        ["-f", "ba/b", "-x", "--audio-format", "mp3", "--audio-quality", "128K"]
        if link.platform == "soundcloud"
        else ["--merge-output-format", "mp4", "-f", _yt_dlp_format(max_bytes)]
    )
    command = [
        sys.executable, "-m", "yt_dlp", "--no-config",
        "--yes-playlist" if link.platform == "threads" else "--no-playlist",
        "--playlist-end", str(MAX_MEDIA_ITEMS), "--max-filesize", str(max_bytes),
        "--socket-timeout", "15", "--retries", "2", "--fragment-retries", "2", "--extractor-retries", "1",
        "--concurrent-fragments", "4", "--no-part",
        "--restrict-filenames", "--no-write-thumbnail",
        *format_args,
        "-o", str(folder / "%(id)s_%(playlist_index)s.%(ext)s"),
        *_cookies(cookie_file), link.url,
    ]
    return await _run(command, folder=folder, max_total_bytes=max_bytes * MAX_MEDIA_ITEMS)


async def _gallery_dl(link: PostLink, folder: Path, max_bytes: int, cookie_file: Path | None) -> tuple[int, str]:
    command = [
        sys.executable, "-m", "gallery_dl", "--ignore-config", "--no-input", "--directory", str(folder),
        "--range", f"1-{MAX_MEDIA_ITEMS}", "--filesize-max", str(max_bytes),
        "--no-mtime", "--retries", "1", "--http-timeout", "15", *_cookies(cookie_file), link.url,
    ]
    return await _run(command, folder=folder, max_total_bytes=max_bytes * MAX_MEDIA_ITEMS)


async def _instaloader(link: PostLink, folder: Path, max_bytes: int,
                       cookie_file: Path | None = None) -> tuple[int, str]:
    shortcode = link.url.rstrip("/").split("/")[-1]
    command = [
        sys.executable, "-m", "instaloader", "--dirname-pattern", str(folder),
        "--no-captions", "--no-metadata-json", "--no-video-thumbnails",
        "--max-connection-attempts", "1", "--request-timeout", "15",
    ]
    if jar := netscape_jar(cookie_file):
        command += ["--cookiefile", str(jar)]
    command += ["--", "-" + shortcode]
    return await _run(command, folder=folder, max_total_bytes=max_bytes * MAX_MEDIA_ITEMS)


async def _you_get(link: PostLink, folder: Path, max_bytes: int) -> tuple[int, str]:
    command = [sys.executable, "-m", "you_get", "-o", str(folder), link.url]
    return await _run(command, timeout=60, folder=folder, max_total_bytes=max_bytes * MAX_MEDIA_ITEMS)


async def _gallery_rs(link: PostLink, folder: Path, max_bytes: int, cookie_file: Path | None, executable: Path) -> tuple[int, str]:
    command = [str(executable), "--extractor", "native", "--native-config-ignore", "-d", str(folder)]
    if jar := netscape_jar(cookie_file):
        command += ["-C", str(jar)]
    command.append(link.url)
    return await _run(command, folder=folder, max_total_bytes=max_bytes * MAX_MEDIA_ITEMS)


def provider_order(platform: str, cobalt_enabled: bool = False, gallery_rs_enabled: bool = False) -> tuple[str, ...]:
    supported = {
        "instagram", "facebook", "reddit", "x", "tiktok", "threads", "douyin", "weibo", "streamable",
        "pinterest", "vimeo", "twitch", "soundcloud", "tumblr", "snapchat", "loom", "vk", "bilibili",
    }
    if platform not in supported:
        raise ValueError("Desteklenmeyen platform")
    if platform == "instagram":
        providers = ("embed", "vette", "indown", "fastdl", "snapsave", "indownio", "gallery-dl", "yt-dlp", "instaloader")
    elif platform == "tiktok":
        providers = ("direct", "ssstik", "savetik", "tnktok", "gallery-dl", "yt-dlp", "snaptik", "tikdownloader")
    elif platform == "facebook":
        providers = ("direct", "gallery-dl", "facebed", "yt-dlp", "getfvid", "snapsave", "vette")
    elif platform == "x":
        providers = ("direct", "vxtwitter", "tvd", "x2twitter", "tweeload", "gallery-dl", "yt-dlp")
    elif platform == "threads":
        providers = ("threadsdl", "threadster", "lovethreads", "ctweb", "threads-page", "yt-dlp", "vette")
    elif platform == "douyin":
        providers = ("direct", "savetik", "tikdownloader", "weibovideo", "snapdouyin", "yt-dlp")
    elif platform == "weibo":
        providers = ("direct", "weibovideo", "gallery-dl", "yt-dlp")
    elif platform == "streamable":
        providers = ("direct", "streamabledl", "yt-dlp")
    elif platform == "pinterest":
        providers = ("savepin", "direct", "gallery-dl", "yt-dlp")
    elif platform == "vimeo":
        providers = ("direct", "yt-dlp", "gallery-dl")
    elif platform == "twitch":
        providers = ("direct", "yt-dlp", "gallery-dl")
    elif platform == "soundcloud":
        providers = ("yt-dlp", "gallery-dl")
    elif platform == "tumblr":
        providers = ("direct", "gallery-dl", "yt-dlp")
    elif platform == "snapchat":
        providers = ("direct", "yt-dlp")
    elif platform == "loom":
        providers = ("direct", "yt-dlp")
    elif platform == "vk":
        providers = ("yt-dlp", "gallery-dl")
    elif platform == "bilibili":
        providers = ("direct", "yt-dlp", "gallery-dl")
    else:
        # Reddit's anonymous .json endpoint frequently returns 403; try the
        # video services first and leave JSON as a last-resort legacy route.
        providers = ("rapidsave", "vreddit", "redditdownloader", "vette", "gallery-dl", "yt-dlp", "direct")
    cobalt_platforms = {
        "instagram", "facebook", "reddit", "x", "tiktok", "streamable",
        "pinterest", "vimeo", "twitch", "soundcloud", "tumblr", "snapchat", "loom", "vk", "bilibili",
    }
    if cobalt_enabled and platform in cobalt_platforms:
        providers = providers[:1] + ("cobalt",) + tuple(p for p in providers[1:] if p != "cobalt")
    if platform == "x":
        providers += ("you-get",)
    elif platform == "instagram":
        providers += ("you-get",)
    if gallery_rs_enabled and platform in {"instagram", "facebook", "reddit", "x", "tiktok", "threads", "weibo"}:
        providers += ("gallery-dl-rs",)
    return providers


def provider_skip(link: PostLink, name: str) -> bool:
    """Return True for provider/link pairs that cannot produce media."""
    parts = urlsplit(link.url)
    path = parts.path.lower()
    if name == "yt-dlp":
        if link.platform == "tiktok" and "/photo/" in path:
            # yt-dlp's TikTok extractor does not support photo/slideshow URLs.
            return True
        if link.platform == "reddit":
            host = (parts.hostname or "").lower()
            if "/gallery/" in path:
                # Reddit gallery pages are image albums, not yt-dlp entries.
                return True
            if (host in {"i.redd.it", "preview.redd.it", "external-preview.redd.it"}
                    or path.endswith((".gifv", ".jpg", ".jpeg", ".png", ".gif", ".webp"))):
                # Direct image/gifv hosts are handled by gallery-dl/direct routes.
                return True
    if link.platform == "instagram" and re.search(r"/(?:stories|highlights)/", path):
        # Story/highlight links are not post pages, so post-only routes cannot win.
        if name in {"embed", "instaloader", "fastdl", "snapsave"}:
            return True
    if name == "threads-page" and link.platform == "threads" and re.search(r"/(?:share|t|s)/", link.url):
        # A short URL has no post page to parse until it is resolved.
        return True
    return False


async def _execute_provider(name: str, link: PostLink, target: Path, max_bytes: int,
                             cookie_file: Path | None, cobalt_url: str | None,
                             cobalt_key: str | None, gallery_rs_path: Path | None) -> tuple[int, str]:
    if name == "gallery-dl":
        return await _gallery_dl(link, target, max_bytes, cookie_file)
    if name == "yt-dlp":
        return await _yt_dlp(link, target, max_bytes, cookie_file)
    if name == "instaloader":
        return await _instaloader(link, target, max_bytes, cookie_file)
    if name == "direct":
        try:
            count, error = await asyncio.wait_for(download_direct(link, target, max_bytes), timeout=150)
            return (0 if count else 1), error
        except TimeoutError:
            return -1, "zaman aşımı"
    if name == "gallery-dl-rs":
        return await _gallery_rs(link, target, max_bytes, cookie_file, gallery_rs_path)
    if name == "you-get":
        return await _you_get(link, target, max_bytes)
    if name == "gendownload":
        try:
            count, error = await asyncio.wait_for(download_gendownload(link, target, max_bytes), timeout=90)
            return (0 if count else 1), error
        except TimeoutError:
            return -1, "zaman aşımı"
    if name == "vxtwitter":
        try:
            count, error = await asyncio.wait_for(download_vxtwitter(link.post_id or "", target, max_bytes), timeout=120)
            return (0 if count else 1), error
        except TimeoutError:
            return -1, "zaman aşımı"
    if name in {"redditdownloader", "snapdouyin"}:
        try:
            count, error = await asyncio.wait_for(download_web(name, link, target, max_bytes, cookie_file), timeout=120)
            return (0 if count else 1), error
        except TimeoutError:
            return -1, "zaman aşımı"
    if name == "indownio":
        try:
            count, error = await asyncio.wait_for(download_indownio(link, target, max_bytes), timeout=150)
            return (0 if count else 1), error
        except TimeoutError:
            return -1, "zaman aşımı"
    if name in {"indown", "tiktokio", "rapidsave", "vreddit", "btch", "vette", "embed", "threads-page", "threadsdl",
                "ssstik", "tnktok", "snaptik", "fastdl", "threadster", "lovethreads", "tvd", "savetwt",
                "snapsave", "tweeload", "x2twitter", "tikdownloader", "savetik", "getfvid", "facebed",
                "savepin", "ctweb", "streamabledl", "weibovideo"}:
        try:
            timeout = (40 if name == "indown" and link.platform == "instagram"
                       and highlight_id(link.url) else 30)
            count, error = await asyncio.wait_for(
                download_web(name, link, target, max_bytes, cookie_file), timeout=timeout
            )
            return (0 if count else 1), error
        except TimeoutError:
            return -1, "zaman aşımı"
    try:
        count, error = await asyncio.wait_for(
            download_cobalt(link.url, target, max_bytes, cobalt_url, cobalt_key, audio=link.platform == "soundcloud"),
            timeout=45,
        )
        return (0 if count else 1), error
    except TimeoutError:
        return -1, "zaman aşımı"


@staged("download")
async def download_media(link: PostLink, folder: Path, max_bytes: int, cookie_file: Path | None = None,
                         cobalt_url: str | None = None, cobalt_key: str | None = None,
                         gallery_rs_path: Path | None = None, user_id: int | None = None,
                         on_file: Callable[[list[Path]], Awaitable[None]] | None = None) -> tuple[list[Path], str]:
    """Return uploadable files and the successful provider name.

    Each provider gets its own directory so a partial failure cannot be
    mistaken for a successful extraction. The caller owns the temp folder.
    """
    try:
        ensure_free_disk(folder)
    except LowDiskError as exc:
        raise DownloadError(str(exc)) from exc
    original_link = link
    canonical = await canonical_facebook_post(link) if link.platform == "facebook" else None
    if canonical:
        link = canonical
    if link.platform == "threads":
        if highlight := highlight_post_link(link.url):
            # Threads-only short links like /s/highlight:<ig_id> point at an
            # Instagram highlight album, so hand off to the Instagram flow.
            link = highlight
    providers = provider_order(link.platform, bool(cobalt_url), bool(gallery_rs_path))
    providers = tuple(name for name in providers if not provider_skip(link, name))
    try:
        fault_rates = await asyncio.to_thread(METRICS.failure_rates, link.platform, 24)
    except Exception:
        fault_rates = {}
    if fault_rates and len(providers) > 2:
        head = list(providers[:1])
        tail = list(providers[1:])
        tail.sort(key=lambda name: (1 if fault_rates.get(name, 0.0) >= 0.8 else 0, round(fault_rates.get(name, 0.0), 2)))
        providers = tuple(head + tail)
    failures: list[str] = []
    oversize = False
    private = False
    rate_limited = False
    bot_check = False

    # Early size estimate: if the media is likely to exceed Discord's upload
    # limit, return a clear error rather than wastefully downloading then
    # rejecting.  This applies to platforms where we can quickly estimate
    # without a full provider attempt.
    try:
        if link.platform == "reddit" and link.post_id:
            est = await estimate_reddit_media_bytes(link)
            if est is not None and est > max_bytes:
                raise DownloadError(
                    f"Bu submitin ortalama medya boyutu ({est // (1024*1024)} MB) "
                    f"Discord yükleme sınırını ({max_bytes // (1024*1024)} MB) aşar. "
                    f"Lütfen güncel COOKIE_FILE kullanın veya daha küçük bir seçenek deneyin."
                )
        elif link.platform in {"instagram", "x"}:
            # Quick head-check on the post URL; if we can't estimate, continue
            # (providers will apply their own max_bytes guard).
            pass
    except (httpx.HTTPError, OSError, ValueError):
        # If the estimate fails, press on – providers have their own size guards.
        pass
    except DownloadError:
        raise
    except Exception as exc:
        LOG.warning("Early size estimate failed for %s: %s", link.platform, exc)
    stream_claim: dict[str, str | None] = {"winner": None}
    stream_emitted: set[Path] = set()
    stream_lock = asyncio.Lock()
    stream_race_tasks: dict[str, asyncio.Task] = {}
    stream_progress: dict[str, tuple[int, float]] = {}

    async def _emit_stream_files(name: str, paths: list[Path], *, allow_claim: bool = True) -> bool:
        if on_file is None or not paths:
            return False
        async with stream_lock:
            if stream_claim["winner"] is None:
                if not allow_claim:
                    return False
                stream_claim["winner"] = name
                for other, task in list(stream_race_tasks.items()):
                    if other != name and not task.done():
                        task.cancel()
            if stream_claim["winner"] != name:
                return False
            to_send = []
            for path in paths:
                if path not in stream_emitted:
                    stream_emitted.add(path)
                    to_send.append(path)
        if not to_send:
            return stream_claim["winner"] == name
        await on_file(to_send)
        return True

    async def _stream_ready(target: Path, sizes: dict[Path, tuple[int, float]]) -> tuple[list[Path], int]:
        """Return stable files and total tracked bytes in a single stat pass."""
        now = time.monotonic()
        ready: list[Path] = []
        total_bytes = 0
        for path in target.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in MEDIA_SUFFIXES:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            size = stat.st_size
            if size <= 0 or size > max_bytes:
                continue
            total_bytes += size
            prev = sizes.get(path)
            if not prev or prev[0] != size:
                sizes[path] = (size, now)
                continue
            # Images are written in one go; a 0.5 s unchanged size is enough.
            # Video/audio keep 1 s since encoders can pause between writes.
            settle = 0.5 if path.suffix.lower() in IMAGE_SUFFIXES else 1.0
            if now - prev[1] >= settle:
                ready.append((stat.st_mtime, str(path), path))
        ready.sort()
        return [item[2] for item in ready], total_bytes

    async def attempt(name: str, *, stream: bool | None = None,
                      allow_claim: bool = True) -> tuple[list[Path], str] | None:
        nonlocal oversize, private, rate_limited, bot_check
        started = time.monotonic()
        if not BREAKERS.allow(name, link.platform):
            LOG.info("Skipping %s for %s during provider cooldown", name, link.platform)
            await asyncio.to_thread(METRICS.record, link.platform, name, "skipped", 0)
            attempt_failed(name, "cooldown")
            failures.append(f"{name} (cooldown)")
            return None
        target = folder / name
        reported = False
        try:
            target.mkdir(parents=True, exist_ok=True)
            do_stream = on_file is not None if stream is None else (stream and on_file is not None)
            if do_stream:
                exec_task = asyncio.create_task(
                    _execute_provider(name, link, target, max_bytes, cookie_file,
                                      cobalt_url, cobalt_key, gallery_rs_path)
                )
                sizes: dict[Path, tuple[int, float]] = {}
                try:
                    while not exec_task.done():
                        ready, total_bytes = await _stream_ready(target, sizes)
                        if ready:
                            await _emit_stream_files(name, ready, allow_claim=allow_claim)
                        if total_bytes:
                            prev = stream_progress.get(name, (0, 0.0))
                            if total_bytes >= prev[0]:
                                stream_progress[name] = (max(total_bytes, prev[0]), time.monotonic())
                        await asyncio.sleep(0.25)
                except BaseException:
                    if not exec_task.done():
                        exec_task.cancel()
                    await asyncio.gather(exec_task, return_exceptions=True)
                    raise
                try:
                    code, error = await exec_task
                except BaseException:
                    raise
                # Emit files that were already stable by completion time.
                ready, _ = await _stream_ready(target, sizes)
                if ready:
                    await _emit_stream_files(name, ready, allow_claim=allow_claim)
            else:
                code, error = await _execute_provider(name, link, target, max_bytes, cookie_file,
                                                     cobalt_url, cobalt_key, gallery_rs_path)
            files = media_files(target, max_bytes)
            if files and code == 0:
                BREAKERS.success(name, link.platform)
                reported = True
                await asyncio.to_thread(METRICS.record, link.platform, name, "success", int((time.monotonic() - started) * 1000))
                LOG.info("Downloaded %s using %s (%d files)", link.platform, name, len(files))
                # Emit any remaining files (e.g. stabilized only at final check).
                if on_file is not None and stream_claim["winner"] in (None, name):
                    await _emit_stream_files(name, files, allow_claim=True)
                return files, name
            # If files were already streamed to user from this provider, prefer partial success
            # over discarding delivered content when the provider exits non-zero.
            if on_file is not None and stream_claim["winner"] == name and stream_emitted and files:
                BREAKERS.success(name, link.platform)
                reported = True
                await asyncio.to_thread(METRICS.record, link.platform, name, "success", int((time.monotonic() - started) * 1000))
                LOG.warning("Provider %s for %s exited with code %s after streaming %d file(s); delivering partial result",
                            name, link.platform, code, len(files))
                await _emit_stream_files(name, files, allow_claim=True)
                return files, name
            fault = provider_fault(error)
            # Permanent errors (4xx, "unsupported platform", etc.) open the
            # circuit immediately to prevent retries in the same session.
            _is_permanent = is_permanent_error(error)
            if _is_permanent:
                BREAKERS.failure(name, link.platform, permanent=True)
                opened = True
            else:
                opened = BREAKERS.failure(name, link.platform) if fault else None
            if opened is None:
                BREAKERS.neutral(name, link.platform)
            elif opened:
                LOG.warning("Provider cooldown opened: %s/%s", name, link.platform)
            reported = True
            oversized = [p for p in target.rglob("*")
                         if p.is_file() and p.suffix.lower() in MEDIA_SUFFIXES and p.stat().st_size > max_bytes]
            if oversized:
                # Last-resort: transcode a single oversized video down to the upload limit.
                from .video_fit import fit_video

                rescued: list[Path] = []
                for src in oversized[:1]:
                    if src.suffix.lower() not in {".mp4", ".mov", ".webm", ".mkv"}:
                        continue
                    dst = src.with_name(src.stem + ".fit.mp4")
                    if await fit_video(src, dst, max_bytes):
                        src.unlink(missing_ok=True)
                        rescued.append(dst)
                if rescued:
                    files = media_files(target, max_bytes)
                    if files:
                        BREAKERS.success(name, link.platform)
                        reported = True
                        await asyncio.to_thread(METRICS.record, link.platform, name, "success", int((time.monotonic() - started) * 1000))
                        LOG.info("Oversized media transcoded to fit limit via %s (%d files)", name, len(files))
                        return files, name
                oversize = True
            if not error or error.strip().lower() in NO_MEDIA_RESULTS:
                LOG.info("%s found no media for %s", name, link.platform)
            else:
                LOG.warning("%s failed for %s (exit %s): %s", name, link.platform, code, error)
                private = private or looks_private(error)
                rate_limited = rate_limited or "hourly request limit" in error.lower()
                bot_check = bot_check or bool(error and looks_bot_check(error))
            outcome = ("quota" if is_rate_limited_message(error or "") else
                       "bot_check" if error and looks_bot_check(error) else
                       "fault" if fault else "private" if error and looks_private(error) else
                       "no_media" if not error or error.strip().lower() in NO_MEDIA_RESULTS else "error")
            await asyncio.to_thread(METRICS.record, link.platform, name, outcome, int((time.monotonic() - started) * 1000))
            attempt_failed(name, outcome, error)
            failures.append(name)
        except OSError as exc:
            BREAKERS.neutral(name, link.platform)
            reported = True
            await asyncio.to_thread(METRICS.record, link.platform, name, "unavailable", int((time.monotonic() - started) * 1000))
            LOG.warning("%s unavailable: %s", name, exc)
            attempt_failed(name, "unavailable")
            failures.append(name)
        except Exception as exc:
            fault = provider_fault(exc)
            # Permanent errors (4xx, "unsupported platform", etc.) open the
            # circuit immediately to prevent retries in the same session.
            _is_permanent = is_permanent_error(exc)
            if _is_permanent:
                BREAKERS.failure(name, link.platform, permanent=True)
                fault = True  # ensure outcome is recorded as fault in metrics
                opened = True
            else:
                opened = BREAKERS.failure(name, link.platform) if fault else None
            if opened is None:
                BREAKERS.neutral(name, link.platform)
            elif opened:
                LOG.warning("Provider cooldown opened: %s/%s", name, link.platform)
            reported = True
            await asyncio.to_thread(METRICS.record, link.platform, name,
                                    "fault" if fault else "error",
                                    int((time.monotonic() - started) * 1000))
            LOG.exception("Unexpected %s failure for %s", name, link.platform)
            attempt_failed(name, "error", exc)
            failures.append(name)
        finally:
            if not reported:
                BREAKERS.abandon(name, link.platform)
                outcome = "cancelled" if asyncio.current_task().cancelling() else "error"
                await asyncio.to_thread(METRICS.record, link.platform, name, outcome, int((time.monotonic() - started) * 1000))
        return None

    # General short-lived media cache (post-normalization). Exclude Instagram
    # highlights handled by HIGHLIGHTS quota/cache flow to avoid bypassing limits.
    hid = highlight_id(link.url) if link.platform == "instagram" else None
    cache_eligible = MEDIA_CACHE.enabled and not (hid and HIGHLIGHTS.enabled and HIGHLIGHTS.cache)
    cache_key = MEDIA_CACHE.key_for(link.platform, link.url, bool(cookie_file)) if cache_eligible else ""
    cache_leader = False
    cache_fut = None
    if cache_eligible:
        cached = await asyncio.to_thread(MEDIA_CACHE.get, link.platform, link.url, bool(cookie_file))
        if cached:
            await asyncio.to_thread(MEDIA_CACHE.copy_to, cached, folder)
            files = media_files(folder, max_bytes)
            if files:
                await asyncio.to_thread(METRICS.record_winner, link.platform, f"{cached.provider}-cache")
                LOG.info("Served %s from media cache via %s (%d files)", link.platform, cached.provider, len(files))
                return files, cached.provider
        cache_leader, cache_fut = await MEDIA_CACHE.singleflight_start(cache_key)
        if not cache_leader:
            await wait_shared(cache_fut)
            cached = await asyncio.to_thread(MEDIA_CACHE.get, link.platform, link.url, bool(cookie_file))
            if cached:
                await asyncio.to_thread(MEDIA_CACHE.copy_to, cached, folder)
                files = media_files(folder, max_bytes)
                if files:
                    await asyncio.to_thread(METRICS.record_winner, link.platform, f"{cached.provider}-cache")
                    return files, cached.provider
            # leader failed; continue with normal download path as fallback

    async def _finish(result: tuple[list[Path], str] | None = None, exc: Exception | None = None):
        nonlocal cache_leader
        if cache_leader:
            await MEDIA_CACHE.singleflight_finish(cache_key, result[1] if result else None, exc)
            cache_leader = False
        if exc is not None:
            raise exc
        return result

    def _cache_store(files: list[Path], provider: str) -> None:
        if not cache_eligible:
            return
        src_dir = folder / provider
        candidates: list[Path] = []
        if src_dir.is_dir():
            candidates.extend(p for p in src_dir.rglob("*") if p.is_file())
        candidates.extend(p for p in files if p.is_file())
        seen: set[str] = set()
        src_files: list[Path] = []
        for p in candidates:
            try:
                key = str(p.resolve())
            except OSError:
                key = str(p)
            if key in seen:
                continue
            seen.add(key)
            src_files.append(p)
        if src_files:
            MEDIA_CACHE.put(link.platform, link.url, bool(cookie_file), provider, src_files)

    async def _success(files: list[Path], provider: str) -> tuple[list[Path], str]:
        await asyncio.to_thread(METRICS.record_winner, link.platform, provider, provider_variant(link))
        await asyncio.to_thread(_cache_store, files, provider)
        await _finish((files, provider))
        return files, provider

    async def race_providers(names: tuple[str, ...], *, stream: bool | None = None) -> tuple[list[Path], str] | None:
        """Preferred provider first; hedge with the rest only if it is slow/fails."""
        variant = provider_variant(link)
        key = f"{link.platform}:{variant}" if variant else link.platform
        preferred = await provider_memory.preferred(key, link.platform, variant)
        ordered = await provider_memory.ranked(link.platform, names)
        grace = await asyncio.to_thread(provider_memory.hedge_seconds, 4.0,
                                        platform=link.platform, provider=preferred)
        do_stream = on_file is not None if stream is None else (stream and on_file is not None)
        if not do_stream:
            result = await first_success(ordered, attempt, stagger=0, priority=preferred, grace=grace)
            if result is not None:
                provider_memory.remember(key, result[1])
            else:
                provider_memory.forget(key)
            return result
        result = await _race_streaming(ordered, preferred, grace)
        if result is not None:
            provider_memory.remember(key, result[1])
        else:
            provider_memory.forget(key)
        return result

    def _partial_stream_result() -> tuple[list[Path], str] | None:
        winner = stream_claim["winner"]
        if not winner or not stream_emitted:
            return None
        files = [p for p in sorted(stream_emitted) if p.is_file() and p.stat().st_size > 0]
        if files:
            return files, winner
        # fall back to whatever is in winner directory
        target = folder / winner
        if target.is_dir():
            files = media_files(target, max_bytes)
            if files:
                return files, winner
        return None

    async def _race_all_streaming(names: list[str], *, stagger: float = 0.0) -> tuple[list[Path], str] | None:
        tasks: dict[str, asyncio.Task] = {}

        async def run(index: int, name: str) -> tuple[list[Path], str] | None:
            if index and stagger:
                await asyncio.sleep(index * stagger)
            # if someone already claimed, don't start new competitors
            if stream_claim["winner"] and stream_claim["winner"] != name:
                return None
            task = asyncio.current_task()
            if task is not None:
                tasks[name] = task
                stream_race_tasks[name] = task
            try:
                return await attempt(name, stream=True, allow_claim=True)
            finally:
                tasks.pop(name, None)
                stream_race_tasks.pop(name, None)

        created = [asyncio.create_task(run(i, name)) for i, name in enumerate(names)]
        try:
            pending = set(created)
            while pending:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    try:
                        result = task.result()
                    except BaseException:
                        result = None
                    if result is not None:
                        return result
                    # if winner claimed but this task failed, check if winner is still running
                    winner = stream_claim["winner"]
                    if winner:
                        winner_task = tasks.get(winner) or stream_race_tasks.get(winner)
                        if winner_task and not winner_task.done():
                            if winner_task in pending:
                                continue
                            # external winner (e.g. primary in hedge) still running
                            while pending:
                                _, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                            if not winner_task.done():
                                await asyncio.wait({winner_task})
                            try:
                                wres = winner_task.result()
                            except BaseException:
                                wres = None
                            return wres or _partial_stream_result()
                        if winner_task and winner_task.done():
                            try:
                                wres = winner_task.result()
                            except BaseException:
                                wres = None
                            return wres or _partial_stream_result()
                        # winner task not in our tracking but claimed - partial
                        return _partial_stream_result()
            return _partial_stream_result()
        finally:
            for task in created:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*created, return_exceptions=True)

    async def _race_streaming(ordered: list[str], priority: str | None, grace: float) -> tuple[list[Path], str] | None:
        providers = list(ordered)
        if priority is None or priority not in providers:
            return await _race_all_streaming(providers, stagger=STREAM_RACE_STAGGER)

        rest = [name for name in providers if name != priority]
        primary = asyncio.create_task(attempt(priority, stream=True, allow_claim=True))
        stream_race_tasks[priority] = primary
        try:
            if grace > 0:
                done, _ = await asyncio.wait({primary}, timeout=grace)
            else:
                await asyncio.wait({primary})
                done = {primary}
            if primary in done:
                try:
                    result = primary.result()
                except BaseException:
                    result = None
                if result is not None:
                    return result
                if stream_claim["winner"] == priority and stream_emitted:
                    return _partial_stream_result()
                if not rest:
                    return _partial_stream_result()
                # reset claim state only if nothing was emitted
                if not stream_emitted:
                    stream_claim["winner"] = None
                return await _race_all_streaming(rest, stagger=STREAM_RACE_STAGGER)

            # grace expired, primary still running
            if stream_claim["winner"] == priority:
                try:
                    result = await primary
                except BaseException:
                    result = None
                return result or _partial_stream_result()

            # If the preferred provider is actively downloading but hasn't emitted a
            # stable file yet (e.g. large single video), give it a bit more time
            # before hedging to avoid duplicate work.
            extra_waited = 0.0
            while extra_waited < 8.0 and stream_claim["winner"] != priority:
                _, last = stream_progress.get(priority, (0, 0.0))
                if not last or (time.monotonic() - last) > 3.0:
                    break
                step = min(2.0, 8.0 - extra_waited)
                done, _ = await asyncio.wait({primary}, timeout=step)
                if primary in done:
                    try:
                        result = primary.result()
                    except BaseException:
                        result = None
                    if result is not None:
                        return result
                    if stream_claim["winner"] == priority and stream_emitted:
                        return _partial_stream_result()
                    if not rest:
                        return _partial_stream_result()
                    if not stream_emitted:
                        stream_claim["winner"] = None
                    return await _race_all_streaming(rest, stagger=STREAM_RACE_STAGGER)
                extra_waited += step

            if stream_claim["winner"] == priority:
                try:
                    result = await primary
                except BaseException:
                    result = None
                return result or _partial_stream_result()

            # hedge: run rest in parallel with primary
            if not rest:
                try:
                    result = await primary
                except BaseException:
                    result = None
                return result or _partial_stream_result()
            others = asyncio.create_task(_race_all_streaming(rest, stagger=STREAM_RACE_STAGGER))
            try:
                pending = {primary, others}
                while pending:
                    finished, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                    for task in finished:
                        try:
                            result = task.result()
                        except BaseException:
                            result = None
                        if result is not None:
                            return result
                return _partial_stream_result()
            finally:
                others.cancel()
                await asyncio.gather(others, return_exceptions=True)
        finally:
            stream_race_tasks.pop(priority, None)
            if not primary.done():
                primary.cancel()
                await asyncio.gather(primary, return_exceptions=True)

    try:
        if canonical and "/share/p/" in original_link.url:
            # The fast Open Graph path contains only the cover photo. Give the
            # gallery extractor first chance at the complete album.
            result = await attempt("gallery-dl")
            if result is not None:
                return await _success(result[0], result[1])
            providers = tuple(name for name in providers if name != "gallery-dl")
        if link.platform == "threads" and "threadsdl" in providers:
            # The provider race otherwise lets a faster logged-in page win even
            # when the anonymous downloader works. Bound the first try so a slow
            # hosted service cannot hold up the other routes indefinitely.
            try:
                result = await asyncio.wait_for(attempt("threadsdl"), timeout=12)
            except TimeoutError:
                result = None
            if result is not None:
                return await _success(result[0], result[1])
            providers = tuple(name for name in providers if name != "threadsdl")
        if link.platform == "instagram" and re.search(r"/(?:stories|highlights)/", link.url):
            # Story and highlight links are not post pages, so the post viewers
            # would only expose the video poster. indown.net reads stories item by
            # item without a quota; it is tried first for both stories and
            # highlights. Highlights often return empty from indown.net, in which
            # case indown.io (keyless but 20/hour rate limited) is the fallback.
            hid = highlight_id(link.url)
            if hid and HIGHLIGHTS.enabled and HIGHLIGHTS.cache:
                # Cache hit: copy to caller folder (no quota/user-limit consumption).
                cached = await asyncio.to_thread(HIGHLIGHTS.cache.get, hid)
                if cached:
                    await asyncio.to_thread(HIGHLIGHTS.cache.copy_to, cached, folder)
                    files = media_files(folder, max_bytes)
                    if files:
                        await asyncio.to_thread(METRICS.record_winner, link.platform, "indownio-cache")
                        LOG.info("Highlight %s served from cache (%d files)", hid, len(files))
                        return files, "indownio"
                # Single-flight: only one download per highlight ID.
                leader, fut = await HIGHLIGHTS.cache.singleflight_start(hid)
                if not leader:
                    await wait_shared(fut)
                    cached = await asyncio.to_thread(HIGHLIGHTS.cache.get, hid)
                    if cached:
                        await asyncio.to_thread(HIGHLIGHTS.cache.copy_to, cached, folder)
                        files = media_files(folder, max_bytes)
                        if files:
                            await asyncio.to_thread(METRICS.record_winner, link.platform, "indownio-cache")
                            return files, "indownio"
                    # Leader failed or produced nothing usable; continue with normal attempt below.
                else:
                    claimed = False
                    try:
                        # Per-user hourly+daily limits for highlight requests.
                        if user_id is not None and HIGHLIGHTS.user_quota:
                            ok, msg = await HIGHLIGHTS.user_quota.aclaim(user_id)
                            if not ok:
                                raise DownloadError(msg or "Öne çıkan indirme limitine ulaştın.")
                            claimed = True
                        # Try quota-free indown.net first.
                        try:
                            first_timeout = HIGHLIGHT_FIRST_TIMEOUT if hid else STORY_FIRST_TIMEOUT
                            result = await asyncio.wait_for(attempt("indown"), timeout=first_timeout)
                        except TimeoutError:
                            result = None
                        if result is None:
                            # Fallback to indown.io with token bucket.
                            # Bucket is a local sliding-window estimate; service may reset earlier,
                            # so allow a short single-flight probe near window end.
                            allowed, wait = HIGHLIGHTS.bucket.try_consume()
                            probed = False
                            if not allowed and wait <= 300:
                                async with HIGHLIGHTS.probe_lock:
                                    allowed, wait = HIGHLIGHTS.bucket.try_consume()
                                    if not allowed:
                                        wait = HIGHLIGHTS.bucket.wait_seconds()
                                        if wait <= 300:
                                            allowed, probed = True, True
                            if not allowed:
                                await asyncio.to_thread(METRICS.record, link.platform, "indownio", "quota", 0)
                                raise DownloadError(
                                    f"Öne çıkan indirme kotası doldu (indown.io, 20/saat). Yaklaşık {format_wait(wait)} sonra tekrar dene."
                                )
                            result = await attempt("indownio")
                            if result is None and rate_limited:
                                wait = HIGHLIGHTS.bucket.mark_exhausted()
                                await asyncio.to_thread(METRICS.record, link.platform, "indownio", "quota", 0)
                                raise DownloadError(
                                    f"Öne çıkan indirme kotası doldu (indown.io, 20/saat). Yaklaşık {format_wait(wait)} sonra tekrar dene."
                                )
                            if probed and result is not None:
                                # Probe succeeded although local bucket thought full; record actual use.
                                HIGHLIGHTS.bucket.try_consume()
                        if result is not None:
                            files, provider = result
                            src = folder / provider
                            if src.is_dir():
                                await asyncio.to_thread(HIGHLIGHTS.cache.put, hid, src)
                            await HIGHLIGHTS.cache.singleflight_finish(hid, provider)
                            await asyncio.to_thread(METRICS.record_winner, link.platform, provider)
                            return result
                        await HIGHLIGHTS.cache.singleflight_finish(hid, None)
                    except BaseException as exc:
                        await HIGHLIGHTS.cache.singleflight_finish(hid, None, exc if isinstance(exc, Exception) else None)
                        if claimed and user_id is not None and HIGHLIGHTS.user_quota:
                            await HIGHLIGHTS.user_quota.arelease(user_id)
                        raise
                    # Leader failed without raising (no result); release claim and continue fallback.
                    if claimed and user_id is not None and HIGHLIGHTS.user_quota:
                        await HIGHLIGHTS.user_quota.arelease(user_id)
                    providers = tuple(name for name in providers if name not in {"indown", "indownio"})
                    result = await race_providers(providers)
                    if result is not None:
                        return await _success(result[0], result[1])
                    partial = _partial_stream_result()
                    if partial:
                        return await _success(partial[0], partial[1])
                    if oversize:
                        raise DownloadError("Medya Discord yükleme sınırını aşıyor.")
                    if bot_check:
                        raise DownloadError(
                            "Sağlayıcılar oturum/bot doğrulaması istedi. Güncel COOKIE_FILE deneyin. "
                            f"(denenen: {', '.join(failures)})"
                        )
                    if private:
                        raise DownloadError("Bu gönderi gizli veya giriş gerektiriyor; medya indirilemedi. (Hesap gizliyse/giriş gerekiyorsa geçerli COOKIE_FILE ile denenebilir.)")
                    if rate_limited and link.platform == "instagram":
                        wait = HIGHLIGHTS.bucket.wait_seconds()
                        raise DownloadError(
                            f"Öne çıkan indirme kotası doldu (indown.io, 20/saat). Yaklaşık {format_wait(wait)} sonra tekrar dene."
                        )
                    raise DownloadError("Bu gönderiden medya alınamadı (" + ", ".join(failures) + "). Gönderi özel olabilir veya sağlayıcılar geçici olarak çalışmıyor olabilir.")
            else:
                # Stories or highlights without cache/quota state: original behavior.
                first = "indown"
                try:
                    first_timeout = (HIGHLIGHT_FIRST_TIMEOUT
                                     if highlight_id(link.url) else STORY_FIRST_TIMEOUT)
                    result = await asyncio.wait_for(attempt(first), timeout=first_timeout)
                except TimeoutError:
                    result = None
                if result is not None:
                    return await _success(result[0], result[1])
                providers = tuple(name for name in providers if name != first)
        result = await race_providers(providers)
        if result is not None:
            return await _success(result[0], result[1])
        partial = _partial_stream_result()
        if partial:
            return await _success(partial[0], partial[1])
        LOG.info("provider_summary platform=%s providers=%s failures=%s oversize=%s private=%s bot_check=%s rate_limited=%s",
                 link.platform, len(providers), ",".join(failures[:8]), oversize, private, bot_check, rate_limited)
        if oversize:
            raise DownloadError("Medya Discord yükleme sınırını aşıyor. Daha düşük kalite seçmeyi deneyin veya dosyayı küçültün.")
        if bot_check and link.platform == "youtube":
            raise DownloadError(
                "YouTube bu isteği otomatik trafik olarak işaretledi (bot doğrulaması). "
                "Tarayıcıda oturum açmış güncel bir Netscape cookie dosyasını COOKIE_FILE "
                "olarak ayarlayıp botu yeniden başlatın."
            )
        if private:
            raise DownloadError("Bu gönderi gizli veya giriş gerektiriyor; medya indirilemedi. (Hesap gizliyse/giriş gerekiyorsa geçerli COOKIE_FILE ile denenebilir.)")
        if rate_limited and link.platform == "instagram":
            wait = HIGHLIGHTS.bucket.wait_seconds() if HIGHLIGHTS.enabled else 0
            if wait > 0:
                raise DownloadError(f"Instagram indirme kotası/sınırı aşıldı. Yaklaşık {format_wait(wait)} sonra tekrar dene.")
            raise DownloadError("Instagram görüntüleyicisi saatlik istek sınırına takıldı. Bir süre sonra tekrar dene.")
        if link.platform == "threads" and re.search(r"/(?:share|t|s)/", link.url):
            # threads.com answers these short links with a /login/ redirect unless a
            # valid session cookie is configured, so no provider can see the post.
            raise DownloadError("Threads paylaşım bağlantısı oturum olmadan çözülemedi. COOKIE_FILE ayarlayın veya gönderinin tam /@kullanıcı/post/... bağlantısını paylaşın.")
        detail = ", ".join(failures[:6])
        if bot_check:
            raise DownloadError(
                f"Sağlayıcılar oturum/bot doğrulaması istedi. Güncel COOKIE_FILE deneyin. (denenen: {detail})"
            )
        if failures:
            raise DownloadError(
                "Bu gönderiden medya alınamadı. Gönderi silinmiş/özel olabilir, giriş gerekebilir "
                "ya da sağlayıcılar geçici olarak yanıt vermiyor olabilir. "
                f"(denenen: {detail})"
            )
        raise DownloadError("Bu gönderiden medya alınamadı. Gönderi silinmiş/özel olabilir veya sağlayıcılar geçici olarak yanıt vermiyor olabilir.")
    except Exception as exc:
        await _finish(None, exc)
        raise
    finally:
        # Ensure singleflight released if we somehow exit without finishing.
        if cache_leader:
            await MEDIA_CACHE.singleflight_finish(cache_key, None, None)
