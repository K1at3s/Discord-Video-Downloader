"""Discord gateway entry point."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path

import discord

from .adult import AdultQuota, reddit_adult_status  # noqa: F401
from .backup import backup_databases, copy_snapshot, database_paths, latest_backup
from .bluesky import download_bluesky_media, fetch_bluesky_post  # noqa: F401
from .captions import _clean, display_chunks, fetch_caption  # noqa: F401
from .card_cache import CARD_CACHE
from .circuit_breaker import BREAKERS
from .cookiefile import cookie_report, cookie_warning
from .cooldowns import BurstLimiter, Cooldowns
from .direct_providers import x_media_urls  # noqa: F401
from .disk import disk_status, free_mb, min_free_mb
from .download import DownloadError, download_media  # noqa: F401
from . import i18n
from .health import start_health_server
from .highlight_state import HIGHLIGHTS, format_wait
from .http import close_shared_clients
from .indownio import is_rate_limited_message, resolve_indownio
from .job_queue import JOB_QUEUE
from .job_slots import JobSlots
from .links import PostLink, find_links, parse_link  # noqa: F401
from .maintenance import MAINTENANCE, env_enabled
from .media_cache import MEDIA_CACHE
from .metadata_fallback import Preview, fetch_preview, preview_embeds  # noqa: F401
from .provider_metrics import METRICS
from .reddit_card import render_reddit_cards  # noqa: F401
from .reddit_fallback import configure_post_cache
from .reddit_post import RedditPost, fetch_reddit_post  # noqa: F401
from .request_log import REQUESTS  # noqa: F401
from .sizes import estimate_reddit_media_bytes, estimate_urls_bytes  # noqa: F401
from .spotify import fetch_track, find_audio_source  # noqa: F401
from .threads_links import highlight_post_link, resolve_threads_link  # noqa: F401
from .user_quota import GuildQuota, UserQuota
from .video_fit import fit_video  # noqa: F401
from .x_card import create_card, fetch_post  # noqa: F401
from .youtube import download_youtube  # noqa: F401
from .youtube_view import YoutubeChoiceView, deliver_youtube, status_view  # noqa: F401

from .bot_runtime import _bounded_int
from .bot_slash_commands import BotTranslator, register_commands
from .bot_commands_mixin import AdminCommandsMixin
from .bot_link_handlers_mixin import LinkHandlersMixin
from .bot_orchestration_mixin import OrchestrationMixin
from .discord_support import (
    COLORS as COLORS,  # noqa: F401
    InteractionMessage as InteractionMessage,  # noqa: F401
    ThreadMessage as ThreadMessage,  # noqa: F401
    UPLOAD_CEILING as UPLOAD_CEILING,  # noqa: F401
    VIDEO_SUFFIXES as VIDEO_SUFFIXES,  # noqa: F401
    _instagram_story_meta as _instagram_story_meta,  # noqa: F401
    media_gallery_view as media_gallery_view,  # noqa: F401
    reddit_embed_preview as reddit_embed_preview,  # noqa: F401
    source_button as source_button,  # noqa: F401
    upload_limit as upload_limit,  # noqa: F401
)

LOG = logging.getLogger(__name__)


# Load .env before the owner ID is read at import time. The entrypoint only calls
# load_dotenv() after importing this module, so without this the owner was 0.
from dotenv import load_dotenv as _load_dotenv  # noqa: E402

_load_dotenv()


def _parse_owner_id() -> int:
    raw = os.getenv("STATS_OWNER_ID", "").strip()
    if not raw:
        return 0
    try:
        return int(raw)
    except ValueError:
        LOG.warning("Geçersiz STATS_OWNER_ID değeri yoksayıldı: %r", raw)
        return 0


STATS_OWNER_ID = _parse_owner_id()
# Discord'da "Oynuyor: made by hakixld" olarak görünür; kimlik doğrulama
# yüküne eklenir ve yeniden bağlanmalarda korunur.
PRESENCE_TEXT = "made by hakixld"


def _probe_summary(directory: Path) -> dict | None:
    """Last periodic provider probe, without per-sample rows, for /healthz."""
    from .provider_probe import load_summary

    summary = load_summary(directory)
    if not summary:
        return None
    return {"ran_at": summary.get("ran_at"), "dead": summary.get("dead") or []}


def _has_media(post: dict) -> bool:
    """True when the post or its quoted post carries downloadable media."""
    quoted = post.get("quote") if isinstance(post.get("quote"), dict) else {}
    media = post.get("media") or {}
    quote_media = quoted.get("media") or {}
    return any(media.get(key) or quote_media.get(key)
               for key in ("all", "photos", "videos", "external"))


def _is_admin(message: discord.Message) -> bool:
    permissions = getattr(getattr(message, "author", None), "guild_permissions", None)
    return bool(getattr(permissions, "administrator", False) or getattr(permissions, "manage_guild", False))


def _extract_download_caption(folder: Path) -> str | None:
    for info_file in folder.rglob("*.info.json"):
        try:
            data = json.loads(info_file.read_text(encoding="utf-8", errors="replace"))
            desc = (data.get("description") or data.get("title") or "").strip()
            cleaned = _clean(desc)
            if cleaned:
                return cleaned
        except Exception:
            pass
    return None


class MediaBot(AdminCommandsMixin, LinkHandlersMixin, OrchestrationMixin, discord.Client):
    def __init__(self, *, channel_ids: set[int], upload_bytes: int, max_links: int, concurrency: int, cookie_file: Path | None, cobalt_url: str | None, cobalt_key: str | None, gallery_rs_path: Path | None, database_path: Path | None = None, command_guild_id: int | None = None, user_hourly_limit: int = 30, user_daily_limit: int = 200, guild_hourly_limit: int = 0, guild_daily_limit: int = 0):
        intents = discord.Intents.default()
        intents.message_content = True
        # Presence is part of the IDENTIFY payload, so it applies on every
        # reconnect without an extra gateway round-trip.
        super().__init__(
            intents=intents,
            allowed_mentions=discord.AllowedMentions.none(),
            activity=discord.Activity(type=discord.ActivityType.playing, name=PRESENCE_TEXT),
            status=discord.Status.idle,
        )
        self._background_tasks: set[asyncio.Task] = set()
        self.channel_ids = channel_ids
        self.upload_bytes = upload_bytes
        self.max_links = max_links
        self.jobs = asyncio.Semaphore(concurrency)
        self.job_slots = JobSlots(self.jobs)
        self.cookie_file = cookie_file
        self.cobalt_url = cobalt_url
        self.cobalt_key = cobalt_key
        self.gallery_rs_path = gallery_rs_path
        self.owner_id = STATS_OWNER_ID
        self.database_path = database_path or Path(__file__).resolve().parent.parent / "data" / "bot.sqlite3"
        BREAKERS.configure(self.database_path.parent / "circuit_breaker.json")
        from .adult_override import configure as configure_adult_overrides
        configure_adult_overrides(self.database_path.parent / "adult_overrides.json")
        self.concurrency = concurrency
        self.started_at = time.time()
        self.adult_quota = AdultQuota(self.database_path)
        configure_post_cache(self.database_path)
        self.user_quota = UserQuota(self.database_path, user_hourly_limit, user_daily_limit)
        self.guild_quota = GuildQuota(self.database_path, guild_hourly_limit, guild_daily_limit)
        self._health_task: asyncio.Task | None = None
        self._health_skips = 0
        self._backup_task: asyncio.Task | None = None
        self._backup_copy_ok: bool | None = None  # None: no second location, or not tried yet
        self._temp_cleanup_task: asyncio.Task | None = None
        self._health_server = None
        self._cookie_checked = False
        self._disk_warned_at = 0.0
        self._last_vacuum_at = 0.0
        self._last_db_maintenance_at = 0.0
        self._last_db_maintenance: dict[str, dict[str, str | bool]] = {}
        try:
            cooldown = float(os.getenv("COMMAND_COOLDOWN_SECONDS", "2") or 2)
        except ValueError:
            cooldown = 2.0
        self.command_cooldowns = Cooldowns(max(0.0, min(cooldown, 60.0)))
        burst_limit = _bounded_int("LINK_BURST_LIMIT", 6, 0, 100)
        try:
            burst_window = float(os.getenv("LINK_BURST_WINDOW_SECONDS", "20") or 20)
        except ValueError:
            burst_window = 20.0
        self.link_burst = BurstLimiter(burst_limit, max(1.0, min(burst_window, 300.0)))
        self.command_guild_id = command_guild_id
        self._register_commands()

    async def setup_hook(self) -> None:
        try:
            await self.tree.set_translator(BotTranslator())
            if self.command_guild_id:
                guild = discord.Object(id=self.command_guild_id)
                self.tree.copy_global_to(guild=guild)
                await self.tree.sync(guild=guild)
                LOG.info("Slash komutları %s sunucusuna eşitlendi", self.command_guild_id)
            else:
                await self.tree.sync()
                LOG.info("Slash komutları global olarak eşitlendi")
        except discord.HTTPException as exc:
            LOG.warning("Slash komutları eşitlenemedi: %s", exc)

    def _command_allowed(self, interaction: discord.Interaction) -> bool:
        if interaction.user and interaction.user.id == self.owner_id:
            return True
        return bool(interaction.user and self.command_cooldowns.allow(interaction.user.id))

    async def _owner_command(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            locale = i18n.locale_code(interaction)
            await interaction.response.send_message(i18n.t("owner_only", locale), ephemeral=True)
            return False
        return True

    def _register_commands(self) -> None:
        register_commands(self)
    async def close(self) -> None:
        tasks = [
            task for task in (self._health_task, self._backup_task, self._temp_cleanup_task, *tuple(self._background_tasks))
            if task is not None and not task.done()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._health_task = None
        self._backup_task = None
        self._temp_cleanup_task = None
        self._background_tasks.clear()
        if self._health_server is not None:
            server = self._health_server
            self._health_server = None
            try:
                await asyncio.to_thread(server.shutdown)
                server.server_close()
            except OSError:
                pass
        try:
            await close_shared_clients()
        finally:
            await super().close()

    async def on_ready(self) -> None:
        LOG.info("Hazır: %s (%s)", self.user, self.user.id if self.user else "?")
        if self._health_server is None:
            self._health_server = start_health_server(
                os.getenv("HEALTH_HOST", "127.0.0.1").strip() or "127.0.0.1",
                _bounded_int("HEALTH_PORT", 0, 0, 65535),
                self.health_payload,
                self.metrics_payload,
                cache_ttl=10.0,
            )
        if self._backup_task is None or self._backup_task.done():
            if env_enabled("BACKUP_ENABLED") is not False:
                self._backup_task = asyncio.create_task(self._backup_loop())
        if getattr(self, "_temp_cleanup_task", None) is None or self._temp_cleanup_task.done():
            self._temp_cleanup_task = asyncio.create_task(self._temp_cleanup_loop())
        if not self._cookie_checked:
            self._cookie_checked = True
            await self._warn_cookie_expiry()
        await self._warn_disk_space()
        if (HIGHLIGHTS.enabled and HIGHLIGHTS.health_check_enabled
                and (self._health_task is None or self._health_task.done())):
            self._health_task = asyncio.create_task(self._highlight_health_loop())
        if not getattr(self, "_probe_started", False):
            self._probe_started = True
            if _bounded_int("PROVIDER_PROBE_DAYS", 7, 0, 90):
                task = asyncio.create_task(self._provider_probe_loop())
                self._background_tasks.add(task)
                task.add_done_callback(self._background_tasks.discard)
        if not getattr(self, "_jobs_recovered", False):
            self._jobs_recovered = True
            task = asyncio.create_task(self._recover_pending_jobs())
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)

    async def _recover_pending_jobs(self) -> None:
        jobs = await asyncio.to_thread(JOB_QUEUE.claim_recoverable, limit=10)
        if not jobs:
            return
        LOG.info("Recovering %d interrupted job(s) from persistent queue", len(jobs))
        for job in jobs:
            try:
                channel = self.get_channel(job.channel_id) or await self.fetch_channel(job.channel_id)
                msg = await channel.fetch_message(job.message_id)
                link = parse_link(job.url)
                if link is None:
                    await asyncio.to_thread(JOB_QUEUE.mark_failed, job.id)
                    continue
                async with self.job_slots.slot(job.author_id):
                    result = await self._handle_link(msg, link)
                outcome = result[0] if isinstance(result, tuple) else (result or "success")
                if outcome in {"success", "pending"}:
                    await asyncio.to_thread(JOB_QUEUE.mark_done, job.id)
                else:
                    await asyncio.to_thread(JOB_QUEUE.mark_failed, job.id)
            except Exception as exc:
                LOG.warning("Could not recover job %s: %s", job.id, exc)
                await asyncio.to_thread(JOB_QUEUE.mark_failed, job.id)

    def health_payload(self) -> dict:
        """Machine-readable status for the local ``/healthz`` endpoint."""
        cookies = cookie_report(self.cookie_file)
        breakers = BREAKERS.snapshot()
        try:
            ready = self.is_ready()
        except (AttributeError, RuntimeError):
            ready = False
        cache = MEDIA_CACHE.stats()
        cards = CARD_CACHE.stats()
        slots = self.job_slots.snapshot()
        backup = latest_backup(self.database_path.parent / "backups")
        backup_info: dict[str, str | float | bool | None] = {
            "last": None, "age_hours": None, "copy_ok": getattr(self, "_backup_copy_ok", None),
        }
        if backup is not None:
            backup_info["last"] = backup.name
            try:
                backup_info["age_hours"] = round((time.time() - backup.stat().st_mtime) / 3600, 1)
            except OSError:
                pass
        db_maintenance = {
            "last_check_at": int(self._last_db_maintenance_at) if self._last_db_maintenance_at else None,
            "last_vacuum_at": int(self._last_vacuum_at) if self._last_vacuum_at else None,
            "ok": all(info.get("integrity_ok", True) for info in self._last_db_maintenance.values()) if self._last_db_maintenance else None,
            "databases": {
                Path(path).name: {
                    "integrity_ok": bool(info.get("integrity_ok", False)),
                    "vacuumed": bool(info.get("vacuumed", False)),
                }
                for path, info in self._last_db_maintenance.items()
            },
        }
        try:
            provider_metrics = METRICS.format_text(24)
        except Exception:
            provider_metrics = ""
        try:
            recent_requests = REQUESTS.recent(24, 20)
        except Exception:
            recent_requests = []
        try:
            recent_errors = REQUESTS.recent(24, 10, outcome="failure")
        except Exception:
            recent_errors = []
        return {
            "status": "ok" if ready else "starting",
            "uptime_seconds": int(time.time() - self.started_at),
            "user": str(self.user) if self.user else None,
            "guilds": len(self.guilds),
            "latency_ms": int(self.latency * 1000) if self.latency and self.latency == self.latency else 0,
            "concurrency": self.concurrency,
            "queue": {
                "active": slots["active"],
                "waiting": slots["waiting"],
                "capacity": self.concurrency,
            },
            "disk": disk_status(self.database_path.parent),
            "backup": backup_info,
            "db_maintenance": db_maintenance,
            "providers": breakers,
            "provider_metrics_24h": provider_metrics[:4000],
            "recent_requests": recent_requests,
            "recent_errors": recent_errors,
            "cobalt": bool(self.cobalt_url),
            "maintenance": MAINTENANCE.active,
            "provider_probe": _probe_summary(self.database_path.parent),
            "cookies": {key: cookies[key] for key in ("total", "expired", "expiring", "netscape")},
            "cache": {
                "enabled": cache.get("enabled"),
                "entries": cache.get("entries", 0),
                "bytes": cache.get("bytes", 0),
                "hits": cache.get("hits", 0),
                "misses": cache.get("misses", 0),
                "stores": cache.get("stores", 0),
            },
            "card_cache": {
                "enabled": cards.get("enabled"),
                "entries": cards.get("entries", 0),
                "bytes": cards.get("bytes", 0),
                "hits": cards.get("hits", 0),
                "misses": cards.get("misses", 0),
                "stores": cards.get("stores", 0),
            },
        }

    def metrics_payload(self) -> str:
        """Prometheus text exposition for the local ``/metrics`` endpoint."""
        payload = self.health_payload()
        lines: list[str] = []

        def gauge(name: str, value: float | int, help_text: str) -> None:
            lines.append(f"# HELP {name} {help_text}")
            lines.append(f"# TYPE {name} gauge")
            lines.append(f"{name} {float(value)}")

        gauge("discord_video_bot_up", 1 if payload.get("status") == "ok" else 0,
              "Whether the bot is ready.")
        gauge("discord_video_bot_uptime_seconds", payload.get("uptime_seconds", 0),
              "Process uptime in seconds.")
        gauge("discord_video_bot_guilds", payload.get("guilds", 0),
              "Number of guilds the bot is in.")
        gauge("discord_video_bot_latency_ms", payload.get("latency_ms", 0),
              "Discord gateway latency in milliseconds.")
        queue = payload.get("queue") or {}
        gauge("discord_video_bot_queue_active", queue.get("active", 0),
              "Active download jobs.")
        gauge("discord_video_bot_queue_waiting", queue.get("waiting", 0),
              "Waiting download jobs.")
        gauge("discord_video_bot_queue_capacity", queue.get("capacity", 0),
              "Maximum concurrent download jobs.")
        disk = payload.get("disk") or {}
        if disk.get("ok") and disk.get("free_bytes") is not None:
            gauge("discord_video_bot_disk_free_bytes", disk["free_bytes"],
                  "Free disk bytes on the data volume.")
            if disk.get("total_bytes") is not None:
                gauge("discord_video_bot_disk_total_bytes", disk["total_bytes"],
                      "Total disk bytes on the data volume.")
        for cache_name, key in (("media_cache", "cache"), ("card_cache", "card_cache")):
            cache = payload.get(key) or {}
            for field in ("entries", "bytes", "hits", "misses", "stores"):
                gauge(f"discord_video_bot_{cache_name}_{field}", cache.get(field, 0),
                      f"{cache_name} {field}.")
            lookups = int(cache.get("hits", 0)) + int(cache.get("misses", 0))
            ratio = (int(cache.get("hits", 0)) / lookups) if lookups else 0.0
            gauge(f"discord_video_bot_{cache_name}_hit_ratio", ratio, f"{cache_name} hit ratio (0..1).")
        breakers = (payload.get("providers") or {}).get("open") or {}
        gauge("discord_video_bot_open_circuits", len(breakers), "Number of open provider circuits.")
        quota = getattr(self, "user_quota", None)
        if quota is not None and quota.enabled:
            try:
                summary = quota.summary()
            except Exception:
                summary = {}
            gauge("discord_video_bot_quota_hourly_used", summary.get("hourly", 0),
                  "Hourly quota usage across users.")
            gauge("discord_video_bot_quota_daily_used", summary.get("daily", 0),
                  "Daily quota usage across users.")
            gauge("discord_video_bot_quota_hourly_limit", summary.get("hourly_limit", 0),
                  "Configured hourly quota limit.")
            gauge("discord_video_bot_quota_daily_limit", summary.get("daily_limit", 0),
                  "Configured daily quota limit.")
        guild_quota = getattr(self, "guild_quota", None)
        if guild_quota is not None and guild_quota.enabled:
            try:
                summary = guild_quota.summary()
            except Exception:
                summary = {}
            gauge("discord_video_bot_guild_quota_hourly_used", summary.get("hourly", 0),
                  "Hourly quota usage across guilds.")
            gauge("discord_video_bot_guild_quota_daily_used", summary.get("daily", 0),
                  "Daily quota usage across guilds.")
            gauge("discord_video_bot_guild_quota_hourly_limit", summary.get("hourly_limit", 0),
                  "Configured guild hourly quota limit.")
            gauge("discord_video_bot_guild_quota_daily_limit", summary.get("daily_limit", 0),
                  "Configured guild daily quota limit.")
        dbm = payload.get("db_maintenance") or {}
        if dbm.get("last_check_at") is not None:
            gauge("discord_video_bot_db_maintenance_last_check_timestamp", dbm["last_check_at"],
                  "Unix timestamp of last DB maintenance check.")
        if dbm.get("last_vacuum_at") is not None:
            gauge("discord_video_bot_db_maintenance_last_vacuum_timestamp", dbm["last_vacuum_at"],
                  "Unix timestamp of last DB vacuum.")
        if dbm.get("ok") is not None:
            gauge("discord_video_bot_db_integrity_ok", 1 if dbm["ok"] else 0,
                  "Whether all SQLite integrity checks passed.")
        lines.append("")
        return "\n".join(lines)

    async def _warn_cookie_expiry(self) -> None:
        warning = cookie_warning(self.cookie_file)
        if not warning:
            return
        LOG.warning(warning)
        try:
            owner = await self.fetch_user(self.owner_id)
            await owner.send(f"⚠️ {warning}")
        except (discord.HTTPException, AttributeError):
            LOG.warning("Çerez uyarısı sahibine gönderilemedi")

    async def _temp_cleanup_loop(self) -> None:
        interval_hours = _bounded_int("TEMP_CLEANUP_INTERVAL_HOURS", 1, 1, 24)
        max_age_hours = _bounded_int("TEMP_CLEANUP_MAX_AGE_HOURS", 2, 1, 168)
        await asyncio.sleep(30)
        while not self.is_closed():
            try:
                from .backup import cleanup_stale_temp_dirs
                removed = await asyncio.to_thread(cleanup_stale_temp_dirs, "discord-", max_age_hours)
                if removed:
                    LOG.info("Temp cleanup removed=%d max_age_h=%d", removed, max_age_hours)
            except asyncio.CancelledError:
                raise
            except Exception:
                LOG.exception("Temp cleanup failed")
            await asyncio.sleep(interval_hours * 3600)

    async def _provider_probe_loop(self) -> None:
        """Re-measure every provider periodically and report routes that died."""
        from .provider_probe import load_summary, run_probe, write_report

        interval = _bounded_int("PROVIDER_PROBE_DAYS", 7, 1, 90) * 86400
        directory = self.database_path.parent
        await asyncio.sleep(600)  # stay out of the way of startup traffic
        while not self.is_closed():
            last = load_summary(directory) or {}
            due_in = (last.get("ran_at") or 0) + interval - time.time()
            if due_in > 0:
                await asyncio.sleep(min(due_in, 86400))
                continue
            try:
                results = await run_probe()
                summary = await asyncio.to_thread(write_report, results, directory)
                dead = summary.get("dead") or []
                LOG.info("provider_probe finished providers=%d dead=%s",
                         len(summary.get("providers") or {}), ",".join(dead) or "-")
                previous = set(last.get("dead") or [])
                newly_dead = [name for name in dead if name not in previous]
                if newly_dead:
                    try:
                        owner = await self.fetch_user(self.owner_id)
                        await owner.send(
                            "⚠️ Haftalık sağlayıcı testi: hiçbir örnekte çalışmayan rotalar: "
                            + ", ".join(f"`{name}`" for name in newly_dead)
                        )
                    except Exception:
                        LOG.warning("Provider probe notice could not be sent")
            except asyncio.CancelledError:
                raise
            except Exception:
                LOG.exception("Provider probe failed")
                await asyncio.sleep(3600)

    async def _backup_loop(self) -> None:
        interval_hours = _bounded_int("BACKUP_INTERVAL_HOURS", 24, 1, 168)
        keep = _bounded_int("BACKUP_KEEP", 7, 1, 90)
        max_age_days = _bounded_int("BACKUP_MAX_AGE_DAYS", 30, 0, 3650)
        vacuum_hours = _bounded_int("DB_VACUUM_HOURS", 168, 0, 24 * 30)
        root = self.database_path.parent / "backups"
        copy_dir = os.getenv("BACKUP_COPY_DIR", "").strip()
        # Give startup work (migrations, log panel) a moment before touching disks.
        await asyncio.sleep(60)
        while not self.is_closed():
            try:
                paths = database_paths(self.database_path)
                snapshot = await asyncio.to_thread(backup_databases, paths, root, keep, max_age_days=max_age_days)
                if snapshot and copy_dir:
                    copied = await asyncio.to_thread(copy_snapshot, snapshot, Path(copy_dir), keep,
                                                     max_age_days=max_age_days)
                    self._backup_copy_ok = copied is not None
                from .backup import cleanup_stale_temp_dirs
                await asyncio.to_thread(cleanup_stale_temp_dirs, "discord-", _bounded_int("TEMP_CLEANUP_MAX_AGE_HOURS", 2, 1, 168))
                now = time.time()
                vacuum_due = bool(vacuum_hours) and (now - self._last_vacuum_at >= vacuum_hours * 3600)
                from .sqlite_util import maintain_databases
                results = await asyncio.to_thread(maintain_databases, paths, vacuum_enabled=vacuum_due)
                self._last_db_maintenance = results
                self._last_db_maintenance_at = now
                if vacuum_due and any(info.get("vacuumed") for info in results.values()):
                    self._last_vacuum_at = now
                for db_path, info in results.items():
                    if not info.get("integrity_ok", True):
                        LOG.warning("SQLite integrity_check failed: %s -> %s", db_path, info.get("integrity"))
                        MAINTENANCE.set(True)
                        try:
                            owner = await self.fetch_user(self.owner_id)
                            await owner.send(f"⚠️ SQLite integrity_check başarısız: `{db_path}` -> `{info.get('integrity')}`. Bakım modu açıldı.")
                        except Exception:
                            LOG.warning("Integrity failure notice could not be sent")
            except asyncio.CancelledError:
                raise
            except Exception:
                LOG.exception("Veritabanı yedeği/bakımı başarısız")
            await self._warn_disk_space()
            await asyncio.sleep(interval_hours * 3600)

    async def _warn_disk_space(self) -> None:
        now = time.time()
        if now - self._disk_warned_at < 12 * 3600:
            return
        minimum = min_free_mb()
        available = free_mb(self.database_path.parent)
        if available is None or minimum <= 0 or available >= minimum:
            return
        self._disk_warned_at = now
        warning = (
            f"Boş disk alanı az: {available} MB kaldı (eşik {minimum} MB). "
            "Yeni indirmeler reddedilecek."
        )
        LOG.warning(warning)
        try:
            owner = await self.fetch_user(self.owner_id)
            await owner.send(f"⚠️ {warning}")
        except (discord.HTTPException, AttributeError):
            LOG.warning("Disk uyarısı sahibine gönderilemedi")

    async def _highlight_health_loop(self) -> None:
        # Periodic health check: natgeo highlight 18023864549864045 (expects ~8 videos).
        # Resolve-only (no media download). Consumes indown.io quota once per run.
        interval = HIGHLIGHTS.health_check_interval
        reserve = HIGHLIGHTS.health_check_reserve
        await asyncio.sleep(interval)
        url = "https://www.instagram.com/stories/highlights/18023864549864045/"
        link = PostLink("instagram", url)
        while not self.is_closed() and HIGHLIGHTS.enabled and HIGHLIGHTS.health_check_enabled:
            try:
                # Reserve tokens for user requests; this probe also consumes quota.
                if HIGHLIGHTS.bucket.remaining() < reserve:
                    wait = HIGHLIGHTS.bucket.wait_seconds()
                    self._health_skips += 1
                    METRICS.record("instagram", "indownio-health", "skipped", 0)
                    LOG.info("Highlight health check skipped: low quota reserve (~%s kaldı)", format_wait(wait))
                    if self._health_skips >= 3:
                        LOG.warning("Highlight health check art arda %d kez atlandı; servis durumu doğrulanamıyor", self._health_skips)
                    await asyncio.sleep(interval)
                    continue
                allowed, wait = HIGHLIGHTS.bucket.try_consume()
                if not allowed:
                    self._health_skips += 1
                    METRICS.record("instagram", "indownio-health", "skipped", 0)
                    LOG.info("Highlight health check skipped: quota reserve exhausted (~%s kaldı)", format_wait(wait))
                    if self._health_skips >= 3:
                        LOG.warning("Highlight health check art arda %d kez atlandı; servis durumu doğrulanamıyor", self._health_skips)
                else:
                    self._health_skips = 0
                    count, detail = await resolve_indownio(link)
                    if detail and is_rate_limited_message(detail):
                        HIGHLIGHTS.bucket.mark_exhausted()
                        METRICS.record("instagram", "indownio-health", "quota", 0)
                        LOG.info("Highlight health check: quota/rate-limited by service")
                    elif detail:
                        METRICS.record("instagram", "indownio-health", "error", 0)
                        LOG.warning("Highlight health check failed: %s", detail)
                    else:
                        ok = count >= 8
                        METRICS.record("instagram", "indownio-health", "success" if ok else "error", 0)
                        LOG.info("Highlight health check: resolved=%d ok=%s", count, ok)
            except Exception as exc:
                self._health_skips = 0
                METRICS.record("instagram", "indownio-health", "error", 0)
                LOG.warning("Highlight health check failed: %s", exc)
            await asyncio.sleep(interval)


def main() -> None:
    from .bot_entrypoint import main as _main
    _main()


if __name__ == "__main__":
    main()
