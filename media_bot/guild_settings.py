"""Per-guild preferences such as auto-threading and the default YouTube quality."""

from __future__ import annotations

import logging
import threading
import time
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

from .sqlite_util import open_db

LOG = logging.getLogger(__name__)

QUALITY_CHOICES = ("sor", "mp3", "360", "720", "1080")
LOCALE_CHOICES = ("auto", "tr", "en")
PLATFORM_CHOICES = (
    "instagram", "tiktok", "facebook", "reddit", "spotify", "youtube",
    "x", "threads", "douyin", "weibo", "streamable", "bluesky",
    "pinterest", "vimeo", "twitch", "soundcloud", "tumblr", "snapchat", "loom", "vk", "bilibili",
)


@dataclass(frozen=True)
class GuildSettings:
    auto_thread: bool = False
    youtube_quality: str = "sor"
    reply_messages: bool = True
    locale: str = "tr"
    disabled_platforms: tuple[str, ...] = ()
    log_channel_id: int = 0
    disabled_channels: tuple[int, ...] = ()

    def platform_enabled(self, platform: str) -> bool:
        return (platform or "").lower() not in self.disabled_platforms

    def channel_enabled(self, channel_id: int) -> bool:
        return int(channel_id or 0) not in self.disabled_channels


class GuildSettingsStore:
    def __init__(self, path: Path | None = None):
        self.path = path
        self._lock = threading.Lock()
        self._cache: dict[int, GuildSettings] = {}
        if path is not None:
            self._migrate()

    def configure(self, path: Path | None) -> None:
        with self._lock:
            self.path = path
            self._cache.clear()
        if path is not None:
            self._migrate()

    def _migrate(self) -> None:
        if self.path is None:
            return
        with self._lock, closing(open_db(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS guild_settings ("
                "guild_id INTEGER PRIMARY KEY, "
                "auto_thread INTEGER NOT NULL DEFAULT 0, "
                "youtube_quality TEXT NOT NULL DEFAULT 'sor', "
                "reply_messages INTEGER NOT NULL DEFAULT 1, "
                "locale TEXT NOT NULL DEFAULT 'tr', "
                "disabled_platforms TEXT NOT NULL DEFAULT '', "
                "log_channel_id INTEGER NOT NULL DEFAULT 0, "
                "disabled_channels TEXT NOT NULL DEFAULT '', "
                "updated_at INTEGER NOT NULL DEFAULT 0)"
            )
            columns = {row[1] for row in db.execute("PRAGMA table_info(guild_settings)")}
            if "reply_messages" not in columns:
                db.execute("ALTER TABLE guild_settings ADD COLUMN reply_messages INTEGER NOT NULL DEFAULT 1")
            if "locale" not in columns:
                db.execute("ALTER TABLE guild_settings ADD COLUMN locale TEXT NOT NULL DEFAULT 'tr'")
            if "disabled_platforms" not in columns:
                db.execute("ALTER TABLE guild_settings ADD COLUMN disabled_platforms TEXT NOT NULL DEFAULT ''")
            if "log_channel_id" not in columns:
                db.execute("ALTER TABLE guild_settings ADD COLUMN log_channel_id INTEGER NOT NULL DEFAULT 0")
            if "disabled_channels" not in columns:
                db.execute("ALTER TABLE guild_settings ADD COLUMN disabled_channels TEXT NOT NULL DEFAULT ''")

    def _get_locked(self, guild_id: int) -> GuildSettings:
        if self.path is None or not guild_id:
            return GuildSettings()
        cached = self._cache.get(guild_id)
        if cached is not None:
            return cached
        try:
            with closing(open_db(self.path)) as db:
                row = db.execute(
                    "SELECT auto_thread, youtube_quality, reply_messages, locale, disabled_platforms, "
                    "log_channel_id, disabled_channels FROM guild_settings WHERE guild_id = ?",
                    (guild_id,),
                ).fetchone()
        except Exception as exc:
            LOG.warning("Sunucu ayarları okunamadı: %s", exc)
            return GuildSettings()
        if not row:
            result = GuildSettings()
        else:
            quality = row[1] if row[1] in QUALITY_CHOICES else "sor"
            reply_messages = True if row[2] is None else bool(row[2])
            locale = row[3] if row[3] in LOCALE_CHOICES else "tr"
            raw_disabled = str(row[4] or "")
            disabled = tuple(p for p in (part.strip().lower() for part in raw_disabled.split(",")) if p in PLATFORM_CHOICES)
            raw_channels = str(row[6] or "") if len(row) > 6 else ""
            disabled_channels = tuple(
                int(part.strip()) for part in raw_channels.split(",") if part.strip().isdecimal()
            )
            result = GuildSettings(auto_thread=bool(row[0]), youtube_quality=quality,
                                   reply_messages=reply_messages, locale=locale,
                                   disabled_platforms=disabled,
                                   log_channel_id=int(row[5] or 0),
                                   disabled_channels=disabled_channels)
        self._cache[guild_id] = result
        return result

    def get(self, guild_id: int) -> GuildSettings:
        if self.path is None or not guild_id:
            return GuildSettings()
        with self._lock:
            return self._get_locked(guild_id)

    def update(self, guild_id: int, **fields) -> GuildSettings:
        """Validate and persist a partial change, returning the new settings."""
        with self._lock:
            current = self._get_locked(guild_id)
            changes = {}
            if "auto_thread" in fields and fields["auto_thread"] is not None:
                changes["auto_thread"] = bool(fields["auto_thread"])
            if "youtube_quality" in fields and fields["youtube_quality"] is not None:
                quality = str(fields["youtube_quality"]).strip().lower()
                if quality not in QUALITY_CHOICES:
                    raise ValueError(f"Geçersiz kalite: {quality}")
                changes["youtube_quality"] = quality
            if "reply_messages" in fields and fields["reply_messages"] is not None:
                changes["reply_messages"] = bool(fields["reply_messages"])
            if "locale" in fields and fields["locale"] is not None:
                locale = str(fields["locale"]).strip().lower()
                if locale not in LOCALE_CHOICES:
                    raise ValueError(f"Geçersiz dil: {locale}")
                changes["locale"] = locale
            if "disabled_platforms" in fields and fields["disabled_platforms"] is not None:
                raw = fields["disabled_platforms"]
                if isinstance(raw, str):
                    items = [part.strip().lower() for part in raw.split(",")]
                else:
                    items = [str(part).strip().lower() for part in raw]
                disabled = tuple(sorted({p for p in items if p}))
                invalid = [p for p in disabled if p not in PLATFORM_CHOICES]
                if invalid:
                    raise ValueError(f"Geçersiz platform: {', '.join(invalid)}")
                changes["disabled_platforms"] = disabled
            if "log_channel_id" in fields and fields["log_channel_id"] is not None:
                raw = fields["log_channel_id"]
                if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
                    raise ValueError(f"Geçersiz kanal: {raw}")
                changes["log_channel_id"] = raw
            if "disabled_channels" in fields and fields["disabled_channels"] is not None:
                raw = fields["disabled_channels"]
                if isinstance(raw, str):
                    parts = [part.strip() for part in raw.split(",") if part.strip()]
                else:
                    parts = [str(part).strip() for part in raw if str(part).strip()]
                parsed_channels: list[int] = []
                for part in parts:
                    cleaned = part.strip("<#>")
                    if not cleaned.isdecimal():
                        raise ValueError(f"Geçersiz kanal: {part}")
                    parsed_channels.append(int(cleaned))
                changes["disabled_channels"] = tuple(sorted(set(parsed_channels)))
            if not changes:
                return current
            updated = replace(current, **changes)
            if self.path is not None and guild_id:
                try:
                    with closing(open_db(self.path)) as db, db:
                        db.execute(
                            "INSERT INTO guild_settings (guild_id, auto_thread, youtube_quality, reply_messages, locale, disabled_platforms, log_channel_id, disabled_channels, updated_at) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(guild_id) DO UPDATE SET "
                            "auto_thread = excluded.auto_thread, "
                            "youtube_quality = excluded.youtube_quality, "
                            "reply_messages = excluded.reply_messages, "
                            "locale = excluded.locale, "
                            "disabled_platforms = excluded.disabled_platforms, "
                            "log_channel_id = excluded.log_channel_id, "
                            "disabled_channels = excluded.disabled_channels, "
                            "updated_at = excluded.updated_at",
                            (guild_id, int(updated.auto_thread), updated.youtube_quality,
                             int(updated.reply_messages), updated.locale,
                             ",".join(updated.disabled_platforms), updated.log_channel_id,
                             ",".join(str(cid) for cid in updated.disabled_channels),
                             int(time.time())),
                        )
                    self._cache[guild_id] = updated
                except Exception as exc:
                    LOG.warning("Sunucu ayarları yazılamadı: %s", exc)
                    raise
            return updated


SETTINGS = GuildSettingsStore()


def describe(settings: GuildSettings) -> str:
    thread = "açık" if settings.auto_thread else "kapalı"
    reply = "açık" if settings.reply_messages else "kapalı"
    disabled = ", ".join(settings.disabled_platforms) if settings.disabled_platforms else "yok"
    log_channel = f"<#{settings.log_channel_id}>" if settings.log_channel_id else "kapalı"
    return (f"🧵 Otomatik thread: **{thread}**\n"
            f"🎬 YouTube varsayılanı: **{settings.youtube_quality}**\n"
            f"↩️ Mesaja yanıt (reply): **{reply}**\n"
            f"🚫 Kapalı platformlar: **{disabled}**\n"
            f"📝 İşlem günlüğü kanalı: **{log_channel}**")
