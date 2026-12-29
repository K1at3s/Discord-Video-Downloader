"""Match a Spotify track or episode to a full-length public audio source."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from html.parser import HTMLParser

import httpx

from .download import DownloadError
from .http import shared_client
from .links import PostLink
from .trace import staged


@dataclass(frozen=True)
class SpotifyTrack:
    """Represents a Spotify track or episode."""
    title: str
    artists: str
    duration: int | None
    is_episode: bool = False


class _Meta(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        if tag != "meta":
            return
        attributes = dict(attrs)
        name = attributes.get("property") or attributes.get("name")
        if name and attributes.get("content"):
            self.values[name] = attributes["content"]


def parse_track_page(html: str, *, is_episode: bool = False) -> SpotifyTrack | None:
    parser = _Meta()
    parser.feed(html[:1_000_000])
    title = parser.values.get("og:title", "").strip()
    # Some pages carry the player suffix in og:title; keep only the work name.
    title = re.sub(r"\s*\|\s*Listen to.*$", "", title).strip()

    # Tracks expose the artist; episodes only name the show in og:description
    # ("<show> • Episode"). Fall back to that so matching has a channel hint.
    artists = (
        parser.values.get("music:musician_description")
        or parser.values.get("music:artist")
        or parser.values.get("music:performer")
        or ""
    ).strip()
    if not artists:
        description = parser.values.get("og:description", "")
        if "episode" in description.casefold():
            artists = re.split(r"\s*[•·|]\s*", description)[0].strip()

    raw_duration = parser.values.get("music:duration", "")
    duration = int(raw_duration) if raw_duration.isdecimal() else None

    if not title or len(title) > 200 or len(artists) > 300:
        return None
    return SpotifyTrack(title, artists, duration, is_episode)


@staged("lookup")
async def fetch_track(link: PostLink) -> SpotifyTrack:
    if not re.fullmatch(r"https://open\.spotify\.com/(track|episode)/[A-Za-z0-9]+", link.url):
        raise DownloadError("Spotify tekil parça veya bölüm bağlantısı gerekli.")
    try:
        async with shared_client(timeout=httpx.Timeout(10, connect=4), trust_env=False, retries=4) as client:
            response = await client.get(link.url)
            response.raise_for_status()
        track = parse_track_page(response.text, is_episode="/episode/" in link.url.lower())
    except (httpx.HTTPError, ValueError) as exc:
        raise DownloadError("Spotify parça/bilgi alınamadı.") from exc
    if track is None:
        raise DownloadError("Spotify parça ve sanatçı bilgisi bulunamadı.")
    return track


def _words(value: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", value.casefold(), re.UNICODE))


def choose_match(entries: list[dict], track: SpotifyTrack) -> str | None:
    title_words = _words(track.title)
    artist_names = [name.strip() for name in track.artists.split(",") if name.strip()]
    candidates: list[tuple[float, str]] = []
    for entry in entries[:8]:
        if not isinstance(entry, dict):
            continue
        video_id = entry.get("id")
        video_title = entry.get("title")
        duration = entry.get("duration")
        if not isinstance(video_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            continue
        if not isinstance(video_title, str):
            continue
        video_words = _words(video_title)
        title_overlap = title_words & video_words
        # Separators differ between services ("Wegh x EGE!" vs "WEGH & EGE!"),
        # so require most title words, not an exact subset. Short titles
        # still effectively require every word (75% of 1-3 words is all).
        if not title_words or len(title_overlap) < len(title_words) * 0.75:
            continue
        if not any(len(word) > 1 for word in title_overlap):
            continue
        if not isinstance(duration, (int, float)) or duration < 45:
            continue
        # Episodes routinely run far past a song; only songs get the 15 min cap.
        if duration > (14400 if track.is_episode else 900):
            continue
        if track.duration:
            tolerance = max(30, track.duration * 0.2) if track.is_episode else max(15, track.duration * 0.1)
            if abs(duration - track.duration) > tolerance:
                continue
        matched_artists = sum(bool(_words(name) & _words(video_title + " " + str(entry.get("channel") or "")))
                              for name in artist_names)
        # Songs require an artist match; episodes may only carry a show-name
        # hint that the upload need not repeat, so title + duration decide.
        if artist_names and not matched_artists and not track.is_episode:
            continue
        score = matched_artists * 10 + (5 if track.duration else 0)
        score -= abs(duration - track.duration) / 10 if track.duration else 0
        if entry.get("channel_is_verified") is True:
            score += 3
        if "official" in video_title.casefold() or "topic" in str(entry.get("channel") or "").casefold():
            score += 2
        if track.is_episode and "episode" in video_title.casefold():
            score += 2
        candidates.append((score, video_id))
    return max(candidates)[1] if candidates else None


async def _search_entries(query: str) -> list:
    command = [sys.executable, "-m", "yt_dlp", "--no-config", "--flat-playlist",
               "--dump-single-json", "--playlist-end", "8", f"ytsearch8:{query}"]
    proc = await asyncio.create_subprocess_exec(
        *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
    except asyncio.CancelledError:
        proc.kill()
        await proc.communicate()
        raise
    except TimeoutError:
        proc.kill()
        await proc.communicate()
        raise DownloadError("Ses kaynağı araması zaman aşımına uğradı.")
    try:
        entries = json.loads(stdout).get("entries") or []
    except (ValueError, TypeError, AttributeError):
        entries = []
    return entries if isinstance(entries, list) else []


@staged("lookup")
async def find_audio_source(track: SpotifyTrack) -> PostLink:
    # A heavily decorated query ("... episode official audio") can return zero
    # results even when the exact title is on YouTube, so fall back to simpler
    # queries until one yields a confident match. Cookie-free throughout.
    if track.is_episode:
        candidates = [
            f"{track.title} {track.artists} episode official audio"[:300],
            f"{track.title} {track.artists}"[:300],
            track.title[:300],
        ]
    else:
        candidates = [
            f"{track.artists} {track.title} official audio"[:300],
            f"{track.artists} {track.title}"[:300],
            track.title[:300],
        ]
    for query in dict.fromkeys(q.strip() for q in candidates if q.strip()):
        video_id = choose_match(await _search_entries(query), track)
        if video_id:
            return PostLink("youtube", f"https://www.youtube.com/watch?v={video_id}", video_id)
    raise DownloadError("Parçayla eşleşen tam uzunlukta ses kaydı bulunamadı.")
