# Changelog

## Unreleased

- Added `weibovideo.com` as a keyless fallback for Weibo and Douyin (live-verified).
- Added `streamabledl.com` as a keyless Streamable fallback (live-verified).
- Added `snapdouyin.com` as a Douyin fallback (live-verified; rate-limited fallback).
- Added Docker packaging (`Dockerfile`, `docker-compose.yml`, `.dockerignore`) and Docker Desktop install note.
- Added oversized-video transcode fallback when a provider download exceeds the Discord upload limit.
- Added provider failure summary logging (`provider_summary ...`) for easier diagnosis.
- Persisted circuit-breaker open state across restarts (`data/circuit_breaker.json`).
- Added `PyNaCl` dependency to silence discord.py voice warning.
- Provider research rounds documented in `PROVIDERS.md` / `TASKS.md`; non-viable/quota-walled candidates rejected.
