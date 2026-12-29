"""Fit an oversized downloaded video into one Discord attachment."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from pathlib import Path

from .trace import staged


def _ffmpeg_slots() -> int:
    """Parallel ffmpeg jobs; default 2 keeps CPU/GPU usage as before."""
    try:
        return max(1, min(int(os.getenv("FFMPEG_CONCURRENCY", "2") or 2), 8))
    except ValueError:
        return 2


VIDEO_SLOTS = asyncio.Semaphore(_ffmpeg_slots())
_UNAVAILABLE_HW_ENCODERS: set[str] = set()


async def _command(*args: str, timeout: int) -> tuple[int, bytes]:
    process = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), timeout)
    except (TimeoutError, asyncio.CancelledError):
        try:
            process.kill()
        except ProcessLookupError:
            pass
        await process.communicate()
        raise
    return process.returncode or 0, stdout


@staged("compress")
async def fit_video(source: Path, target: Path, max_bytes: int, *,
                    force: bool = False, max_height: int = 720) -> bool:
    """Reencode only when needed; keep the result below the upload limit.

    ``force`` is used after Discord rejects an upload: even an apparently small
    file is reencoded at a lower bitrate so the retry has a real chance.
    """
    if not source.is_file() or source.stat().st_size == 0:
        return False
    if not force and source.stat().st_size <= max_bytes:
        source.replace(target)
        return True
    async with VIDEO_SLOTS:
        try:
            code, output = await _command(
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "json", str(source), timeout=20,
            )
            if code or not output:
                return False
            duration = float(json.loads(output)["format"]["duration"])
            if duration <= 0:
                return False
            audio_rate = 96_000
            # Leave room for container overhead and variable rate peaks.
            video_rate = int(max_bytes * 8 * 0.78 / duration) - audio_rate
            if video_rate < 150_000:
                return False
            hw = os.getenv("FFMPEG_HWACCEL", "auto").strip().lower()
            encoders = [("libx264", ["-preset", "veryfast"])]
            if hw in {"auto", "nvenc"} and "h264_nvenc" not in _UNAVAILABLE_HW_ENCODERS:
                encoders.insert(0, ("h264_nvenc", ["-preset", "p4"]))
            if hw == "qsv" and "h264_qsv" not in _UNAVAILABLE_HW_ENCODERS:
                encoders.insert(0, ("h264_qsv", ["-preset", "veryfast"]))
            # At most two encodes that produced output. The first pass uses the
            # estimated bitrate; if the result is still too big, the second pass
            # scales the bitrate by the measured overshoot instead of a fixed guess,
            # and reuses only the encoder that already worked.
            factor = 1.0
            for _pass in range(2):
                produced_size = 0
                for encoder, preset in list(encoders):
                    target.unlink(missing_ok=True)
                    code, _ = await _command(
                        "ffmpeg", "-nostdin", "-loglevel", "error", "-y",
                        "-i", str(source), "-map", "0:v:0", "-map", "0:a?",
                        "-vf", f"scale=-2:'min({max_height},ih)'",
                        "-c:v", encoder, *preset, "-b:v", str(int(video_rate * factor)),
                        "-c:a", "aac", "-b:a", str(audio_rate),
                        "-movflags", "+faststart", str(target), timeout=180,
                    )
                    if code == 0 and target.is_file() and target.stat().st_size > 0:
                        size = target.stat().st_size
                        if size <= max_bytes:
                            return True
                        produced_size = size
                        encoders = [(encoder, preset)]
                        break
                    # If hardware encoder failed to run (non-zero exit), remember so we don't probe it again.
                    if code != 0 and encoder != "libx264":
                        _UNAVAILABLE_HW_ENCODERS.add(encoder)
                        encoders = [item for item in encoders if item[0] != encoder]
                if not produced_size:
                    break
                # Bitrate scales roughly linearly with size; aim ~8% under the limit.
                factor = min(factor * 0.95, factor * (max_bytes * 0.92) / produced_size)
                if factor * video_rate < 100_000:
                    break

        except (TimeoutError, OSError, ValueError, KeyError, TypeError):
            return False
        finally:
            if not target.is_file() or target.stat().st_size > max_bytes:
                target.unlink(missing_ok=True)
    return False


async def extract_audio_mp3(source: Path, target: Path, max_bytes: int) -> bool:
    """Extract 128k MP3 audio track from any downloaded video file."""
    if not source.is_file() or source.stat().st_size == 0:
        return False
    if source.suffix.lower() == ".mp3" and source.stat().st_size <= max_bytes:
        if source != target:
            source.replace(target)
        return True
    async with VIDEO_SLOTS:
        try:
            target.unlink(missing_ok=True)
            code, _ = await _command(
                "ffmpeg", "-nostdin", "-loglevel", "error", "-y",
                "-i", str(source), "-vn", "-c:a", "libmp3lame", "-b:a", "128k",
                str(target), timeout=120,
            )
            return code == 0 and target.is_file() and 0 < target.stat().st_size <= max_bytes
        except (TimeoutError, OSError):
            return False
        finally:
            if not target.is_file() or target.stat().st_size > max_bytes:
                target.unlink(missing_ok=True)
