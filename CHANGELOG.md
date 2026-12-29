# Changelog

## Unreleased

- Reddit: app share links (`/r/<name>/s/<code>`) are resolved to the post first, so the text and maturity fallbacks work for them too.
- Spotify: the page lookup retries short DNS and connection failures.
- Added `scripts/check.py` (ruff plus the full suite in parallel) and a pre-push hook that runs it.
- Tests no longer write to the bot's real log files or need working DNS.
- X: the media race now starts together with the card metadata lookup instead of after it, the size estimate runs in the background, the card and the `direct` route share one in-flight `fetch_post`, slow metadata sources are dropped 0.8 s after the first answer, and `cdn.syndication.twimg.com` is skipped for 10 minutes after 3 consecutive 401/403/429 answers (metadata ~4.5 s → ~0.9 s).
- Streaming provider races start routes 0.5 s apart (`STREAM_RACE_STAGGER`), so a fast winner no longer means every provider downloads the same files.
- Removed dead routes from default orders: `gendownload` (social platforms, 0/7), `savetwt` (0/2), `btch` (404).
- Reddit: the handler and `download_media` share one size-estimate request, and the handler no longer blocks on it.
- Added a periodic live provider probe (`media_bot/provider_probe.py`, `PROVIDER_PROBE_DAYS`, default 7) reported in `/healthz` and by owner DM for newly dead routes; `scripts/provider_speed.py` reuses it and gives Weibo/Douyin longer limits.
- Fixed: YouTube Shorts skip the quality menu, YouTube singleflight key, slash replies with `view=None`, Instagram highlight partial re-sends; added regression tests.
- Tests no longer hit Reddit over the network (suite 119 s → 81 s, no leaked sockets).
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
