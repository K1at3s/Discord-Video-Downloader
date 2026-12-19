# Changelog

## Unreleased

- Reordered provider fallbacks using live per-provider latency measurements (X: `vxtwitter`, Threads: `threadsdl`, TikTok: `ssstik`/`savetik`, Facebook: `gallery-dl`, Douyin: `savetik`).
- Added a persistent SQLite job queue (`media_bot/job_queue.py`) to recover interrupted downloads on restart.
- Added proactive video compression before upload when a video exceeds the guild's Discord upload limit.
- Added `/playlist` command and `fetch_playlist_links()` helper for YouTube playlists (up to 5 videos per run).
- Expanded `/info` (`RequestLog.format_user`) with total transferred file/byte counts and top outcome/detail breakdown.
- Added message action buttons (`🎵 MP3` on videos and `🗑️ Sil` for the poster/moderator/owner), right-click context menu (*"Medyayı indir"*), spoiler link support (`||link||`), and `/mp3` slash command.
- Added per-channel enable/disable (`!ayar kanal #kanal ac|kapat`, `/ayar kanal: kanal_acik:`) and 10-minute in-channel duplicate link detection (dedup).
- Added explicit `id INTEGER PRIMARY KEY` migration in `request_log.py` so `VACUUM` cannot shift pending IDs.
- Added local HTML status dashboard at `/dashboard` (and `/status`), extractor update checker (`scripts/check_updates.py`), and Windows smoke scheduler helper (`scripts/register-smoke-task.ps1`).
- Added live-verified providers: `facebed` (Facebook), `tnktok` (TikTok), `x2twitter` (X), `lovethreads` (Threads), `savepin` (Pinterest), plus direct extractors for Vimeo, Twitch clips, Loom, Bilibili, Tumblr, Snapchat, and SoundCloud MP3 / VK support.
- Added CSRF cookie isolation, YouTube singleflight deduplication, Weibo visitor cookie TTL caching, 30s metrics read cache, `/healthz` TTL cache, and `DISABLE_COBALT=1` fallback fix.
- Added unit tests for low-coverage modules (`bot_runtime`, `captions`, `indownio`, `job_queue`, `playlist`, proactive compression).
- Added a per-guild request log channel (`!ayar log #channel`, `/ayar log_kanal:`) that posts an embed for each download result.
- Skipped yt-dlp for Reddit image/gifv hosts and direct image URLs; `v.redd.it` videos keep using it.
- Raised the coverage gate from 60% to 70% (measured coverage is 74%).
- Removed tracked debris (`phantom_threads_probe.py`, `test_metrics.db`) and fixed the stale Docker entry in this changelog.
- Added `weibovideo.com` as a keyless fallback for Weibo and Douyin (live-verified).
- Added `streamabledl.com` as a keyless Streamable fallback (live-verified).
- Added `snapdouyin.com` as a Douyin fallback (live-verified; rate-limited fallback).
- Removed Docker packaging (`Dockerfile`, `docker-compose.yml`, `.dockerignore`); local runs use `start-bot.ps1` / `start-cobalt.ps1` without WSL.
- Added oversized-video transcode fallback when a provider download exceeds the Discord upload limit.
- Added provider failure summary logging (`provider_summary ...`) for easier diagnosis.
- Persisted circuit-breaker open state across restarts (`data/circuit_breaker.json`).
- Added `PyNaCl` dependency to silence discord.py voice warning.
- Provider research rounds documented in `PROVIDERS.md` / `TASKS.md`; non-viable/quota-walled candidates rejected.
