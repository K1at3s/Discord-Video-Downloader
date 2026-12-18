# Changelog

## Unreleased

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
