"""Per-request activity log with URL/user/guild context and summaries."""

from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .sqlite_util import open_db
from .trace import format_stages

LOG = logging.getLogger(__name__)
OUTCOMES = {"success", "failure", "pending", "skipped"}
RETENTION_SECONDS = 30 * 86400
MAX_HOURS = RETENTION_SECONDS // 3600
ISTANBUL = timezone(timedelta(hours=3))

PLATFORM_LABELS = {
    "instagram": "instagram",
    "tiktok": "tiktok",
    "facebook": "facebook",
    "reddit": "reddit",
    "spotify": "müzik",
    "youtube": "youtube",
    "x": "twitter",
    "threads": "threads",
    "douyin": "douyin",
    "weibo": "weibo",
    "streamable": "streamable",
    "bluesky": "bluesky",
}


def _human_bytes(value: int) -> str:
    size = float(max(0, value))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} TB"


def _human_duration(ms: int) -> str:
    if ms <= 0:
        return "0 sn"
    if ms < 1000:
        return f"{ms} ms"
    seconds = ms / 1000
    if seconds < 60:
        return f"{seconds:.1f} sn"
    minutes, sec = divmod(int(seconds), 60)
    return f"{minutes} dk {sec} sn"


def _human_date(timestamp: float | None) -> str:
    if not timestamp:
        return "-"
    moment = datetime.fromtimestamp(float(timestamp), ISTANBUL)
    return moment.strftime("%d.%m.%Y %H:%M")


def _pct(success: int, failure: int) -> float:
    done = success + failure
    return (100.0 * success / done) if done else 0.0


_RANGE_RE = re.compile(r"(\d{1,4})\s*(saat|sa|s|hour|hours|h|gün|gun|g|day|days|d|hafta|w)?", re.IGNORECASE)


def parse_range(value: str) -> int | None:
    """Turn ``24s`` / ``7g`` / ``12h`` / ``30`` into an hour count (max 30 days)."""
    raw = (value or "").strip().lower()
    if not raw:
        return None
    match = _RANGE_RE.fullmatch(raw)
    if not match:
        return None
    amount = int(match.group(1))
    if amount <= 0:
        return None
    unit = (match.group(2) or "s").lower()
    if unit in {"saat", "sa", "s", "hour", "hours", "h"}:
        hours = amount
    elif unit in {"gün", "gun", "g", "day", "days", "d"}:
        hours = amount * 24
    else:  # hafta / w
        hours = amount * 24 * 7
    return max(1, min(hours, MAX_HOURS))


def range_label(hours: int) -> str:
    if hours % (24 * 7) == 0 and hours >= 24 * 7:
        return f"son {hours // (24 * 7)} hafta"
    if hours % 24 == 0 and hours >= 24:
        return f"son {hours // 24} gün"
    if hours == 1:
        return "son 1 saat"
    return f"son {hours} saat"


def resolve_platform(value: str) -> str | None:
    """Map a user-typed platform name/alias to the stored platform key."""
    raw = (value or "").strip().lower().lstrip("@").rstrip("/")
    if raw in PLATFORM_LABELS:
        return raw
    for key, label in PLATFORM_LABELS.items():
        if raw == label:
            return key
    if raw in {"twitter", "xh", "tweet"}:
        return "x"
    if raw in {"ig", "insta"}:
        return "instagram"
    if raw in {"yt"}:
        return "youtube"
    if raw in {"müzik", "muzik", "music"}:
        return "spotify"
    return None


def resolve_outcome(value: str) -> str | None:
    raw = (value or "").strip().lower()
    aliases = {
        "success": "success", "basarili": "success", "başarılı": "success", "ok": "success",
        "failure": "failure", "basarisiz": "failure", "başarısız": "failure", "hata": "failure", "fail": "failure",
        "pending": "pending", "bekleyen": "pending", "beklemede": "pending",
        "skipped": "skipped", "atlanan": "skipped", "atlanmis": "skipped", "atlandı": "skipped",
    }
    return aliases.get(raw)


class RequestLog:
    def __init__(self, path: Path | None = None, *, initialize: bool = True):
        self.path: Path | None = None
        self.store_url = True
        self.retention_seconds = RETENTION_SECONDS
        self._lock = threading.Lock()
        self._last_cleanup = 0.0
        if path is not None:
            if initialize:
                self.configure(path)
            else:
                self.path = path

    def configure(self, path: Path, *, retention_days: int | None = None,
                  store_url: bool = True) -> None:
        self.store_url = bool(store_url)
        if retention_days is not None:
            self.retention_seconds = max(1, int(retention_days)) * 86400
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, closing(open_db(path, timeout=5)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS request_log ("
                "id INTEGER PRIMARY KEY, "
                "at REAL NOT NULL, guild_id INTEGER, guild_name TEXT, "
                "channel_id INTEGER, user_id INTEGER, user_name TEXT, "
                "platform TEXT NOT NULL, url TEXT NOT NULL, "
                "outcome TEXT NOT NULL, detail TEXT, "
                "elapsed_ms INTEGER NOT NULL DEFAULT 0, "
                "file_count INTEGER NOT NULL DEFAULT 0, "
                "bytes INTEGER NOT NULL DEFAULT 0, "
                "stages TEXT NOT NULL DEFAULT '')"
            )
            # Migrate older databases that predate the stats columns or explicit id PK.
            columns = {row[1] for row in db.execute("PRAGMA table_info(request_log)")}
            for name, definition in (
                ("elapsed_ms", "INTEGER NOT NULL DEFAULT 0"),
                ("file_count", "INTEGER NOT NULL DEFAULT 0"),
                ("bytes", "INTEGER NOT NULL DEFAULT 0"),
                ("stages", "TEXT NOT NULL DEFAULT ''"),
            ):
                if name not in columns:
                    db.execute(f"ALTER TABLE request_log ADD COLUMN {name} {definition}")
            if "id" not in columns:
                db.execute(
                    "CREATE TABLE request_log_new ("
                    "id INTEGER PRIMARY KEY, "
                    "at REAL NOT NULL, guild_id INTEGER, guild_name TEXT, "
                    "channel_id INTEGER, user_id INTEGER, user_name TEXT, "
                    "platform TEXT NOT NULL, url TEXT NOT NULL, "
                    "outcome TEXT NOT NULL, detail TEXT, "
                    "elapsed_ms INTEGER NOT NULL DEFAULT 0, "
                    "file_count INTEGER NOT NULL DEFAULT 0, "
                    "bytes INTEGER NOT NULL DEFAULT 0, "
                    "stages TEXT NOT NULL DEFAULT '')"
                )
                db.execute(
                    "INSERT INTO request_log_new "
                    "(id, at, guild_id, guild_name, channel_id, user_id, user_name, "
                    "platform, url, outcome, detail, elapsed_ms, file_count, bytes, stages) "
                    "SELECT rowid, at, guild_id, guild_name, channel_id, user_id, user_name, "
                    "platform, url, outcome, detail, elapsed_ms, file_count, bytes, stages FROM request_log"
                )
                db.execute("DROP TABLE request_log")
                db.execute("ALTER TABLE request_log_new RENAME TO request_log")
            db.execute("CREATE INDEX IF NOT EXISTS request_log_at ON request_log(at)")
            db.execute("CREATE INDEX IF NOT EXISTS request_log_user ON request_log(user_id, at)")
            db.execute("CREATE INDEX IF NOT EXISTS request_log_guild ON request_log(guild_id, at)")
            self._cleanup(db, time.time())
            self.path = path

    def _cleanup(self, db: sqlite3.Connection, now: float) -> None:
        if now - self._last_cleanup < 86400:
            return
        db.execute("DELETE FROM request_log WHERE at < ?", (now - self.retention_seconds,))
        self._last_cleanup = now

    def record(
        self,
        *,
        guild_id: int | None,
        guild_name: str | None,
        channel_id: int | None,
        user_id: int | None,
        user_name: str | None,
        platform: str,
        url: str,
        outcome: str,
        detail: str = "",
        elapsed_ms: int = 0,
        file_count: int = 0,
        bytes: int = 0,
        stages: dict[str, int] | None = None,
    ) -> int | None:
        """Store one request row and return its id (for later updates)."""
        if outcome not in OUTCOMES:
            outcome = "failure"
        LOG.info(
            "request_log guild=%s user=%s platform=%s outcome=%s files=%d bytes=%d elapsed_ms=%d stages=%s url=%s detail=%s",
            guild_id, user_id, platform, outcome, file_count, bytes, elapsed_ms,
            json.dumps(stages or {}, separators=(",", ":")),
            url if self.store_url else "-", (detail or "")[:200],
        )
        if self.path is None:
            return None
        try:
            with self._lock, closing(open_db(self.path, timeout=5)) as db, db:
                self._cleanup(db, time.time())
                cursor = db.execute(
                    "INSERT INTO request_log "
                    "(at, guild_id, guild_name, channel_id, user_id, user_name, "
                    "platform, url, outcome, detail, elapsed_ms, file_count, bytes, stages) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        time.time(),
                        guild_id,
                        (guild_name or "")[:120],
                        channel_id,
                        user_id,
                        (user_name or "")[:120],
                        platform,
                        url[:1000] if self.store_url else "",
                        outcome,
                        (detail or "")[:300],
                        max(0, int(elapsed_ms)),
                        max(0, int(file_count)),
                        max(0, int(bytes)),
                        json.dumps(stages) if stages else "",
                    ),
                )
                return int(cursor.lastrowid) if cursor.lastrowid else None
        except (OSError, sqlite3.Error) as exc:
            LOG.warning("Request log could not be stored: %s", exc)
            return None

    def update(
        self,
        record_id: int | None,
        *,
        outcome: str | None = None,
        detail: str | None = None,
        elapsed_ms: int | None = None,
        file_count: int | None = None,
        bytes: int | None = None,
        stages: dict[str, int] | None = None,
    ) -> bool:
        """Update an existing row, e.g. link a pending YouTube choice to its result."""
        if self.path is None or not record_id:
            return False
        if outcome is not None and outcome not in OUTCOMES:
            outcome = "failure"
        fields: list[str] = []
        params: list[object] = []
        if outcome is not None:
            fields.append("outcome = ?")
            params.append(outcome)
        if detail is not None:
            fields.append("detail = ?")
            params.append((detail or "")[:300])
        if elapsed_ms is not None:
            fields.append("elapsed_ms = ?")
            params.append(max(0, int(elapsed_ms)))
        if file_count is not None:
            fields.append("file_count = ?")
            params.append(max(0, int(file_count)))
        if bytes is not None:
            fields.append("bytes = ?")
            params.append(max(0, int(bytes)))
        if stages:
            fields.append("stages = ?")
            params.append(json.dumps(stages))
        if not fields:
            return False
        try:
            with self._lock, closing(open_db(self.path, timeout=5)) as db, db:
                cursor = db.execute(
                    f"UPDATE request_log SET {', '.join(fields)} WHERE id = ?",
                    (*params, int(record_id)),
                )
                return cursor.rowcount > 0
        except (OSError, sqlite3.Error) as exc:
            LOG.warning("Request log could not be updated: %s", exc)
            return False

    def count(self, *, user_id: int | None = None, hours: int | None = None) -> int:
        if self.path is None:
            return 0
        clauses: list[str] = []
        params: list[object] = []
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(int(user_id))
        if hours is not None:
            clauses.append("at >= ?")
            params.append(time.time() - hours * 3600)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock, closing(open_db(self.path, timeout=5)) as db:
            row = db.execute(f"SELECT COUNT(*) FROM request_log {where}", tuple(params)).fetchone()
        return int(row[0] or 0) if row else 0

    def clear(self, *, user_id: int | None = None, hours: int | None = None) -> int:
        """Delete log rows (all, one user, or within the last ``hours``) and return the count."""
        if self.path is None:
            return 0
        clauses: list[str] = []
        params: list[object] = []
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(int(user_id))
        if hours is not None:
            clauses.append("at >= ?")
            params.append(time.time() - hours * 3600)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        try:
            with self._lock, closing(open_db(self.path, timeout=5)) as db, db:
                cursor = db.execute(f"DELETE FROM request_log {where}", tuple(params))
                return int(cursor.rowcount or 0)
        except (OSError, sqlite3.Error) as exc:
            LOG.warning("Request log could not be cleared: %s", exc)
            return 0

    def export_rows(self, *, hours: int | None = None, user_id: int | None = None) -> list[dict]:
        if self.path is None:
            return []
        clauses: list[str] = []
        params: list[object] = []
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(int(user_id))
        if hours is not None:
            clauses.append("at >= ?")
            params.append(time.time() - hours * 3600)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock, closing(open_db(self.path, timeout=5)) as db:
            rows = db.execute(
                "SELECT at, guild_id, guild_name, channel_id, user_id, user_name, "
                f"platform, url, outcome, detail, elapsed_ms, file_count, bytes, stages "
                f"FROM request_log {where} ORDER BY at",
                tuple(params),
            ).fetchall()
        keys = ("at", "guild_id", "guild_name", "channel_id", "user_id", "user_name",
                "platform", "url", "outcome", "detail", "elapsed_ms", "file_count", "bytes", "stages")
        return [dict(zip(keys, row)) for row in rows]

    def export_csv(self, path: Path, *, hours: int | None = None, user_id: int | None = None) -> int:
        rows = self.export_rows(hours=hours, user_id=user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()) if rows else [
                "at", "guild_id", "guild_name", "channel_id", "user_id", "user_name",
                "platform", "url", "outcome", "detail", "elapsed_ms", "file_count", "bytes", "stages",
            ])
            writer.writeheader()
            for row in rows:
                row = dict(row)
                row["at"] = datetime.fromtimestamp(float(row["at"]), ISTANBUL).isoformat()
                for key, val in row.items():
                    if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
                        row[key] = "'" + val
                writer.writerow(row)
        return len(rows)

    def export_json(self, path: Path, *, hours: int | None = None, user_id: int | None = None) -> int:
        rows = self.export_rows(hours=hours, user_id=user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = []
        for row in rows:
            item = dict(row)
            item["at"] = datetime.fromtimestamp(float(item["at"]), ISTANBUL).isoformat()
            payload.append(item)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return len(payload)

    def _totals(self, db: sqlite3.Connection, where: str, params: tuple) -> dict:
        row = db.execute(
            "SELECT COUNT(*), "
            "COALESCE(SUM(outcome='success'), 0), "
            "COALESCE(SUM(outcome='failure'), 0), "
            "COALESCE(SUM(outcome='pending'), 0), "
            "COALESCE(SUM(outcome='skipped'), 0), "
            "COALESCE(SUM(file_count), 0), "
            "COALESCE(SUM(bytes), 0), "
            "COALESCE(AVG(CASE WHEN outcome='success' THEN elapsed_ms END), 0), "
            "MAX(at) "
            f"FROM request_log {where}",
            params,
        ).fetchone()
        return {
            "total": int(row[0] or 0),
            "success": int(row[1] or 0),
            "failure": int(row[2] or 0),
            "pending": int(row[3] or 0),
            "skipped": int(row[4] or 0),
            "files": int(row[5] or 0),
            "bytes": int(row[6] or 0),
            "avg_ms": int(row[7] or 0),
            "last_at": float(row[8]) if row[8] else None,
        }

    def _platform_rows(self, db: sqlite3.Connection, where: str, params: tuple) -> dict[str, dict]:
        result: dict[str, dict] = {}
        for platform, total, success, failure, pending, files, size, avg_ms in db.execute(
            "SELECT platform, COUNT(*), "
            "COALESCE(SUM(outcome='success'), 0), "
            "COALESCE(SUM(outcome='failure'), 0), "
            "COALESCE(SUM(outcome='pending'), 0), "
            "COALESCE(SUM(file_count), 0), "
            "COALESCE(SUM(bytes), 0), "
            "COALESCE(AVG(CASE WHEN outcome='success' THEN elapsed_ms END), 0) "
            f"FROM request_log {where} GROUP BY platform ORDER BY COUNT(*) DESC",
            params,
        ):
            result[str(platform)] = {
                "total": int(total or 0),
                "success": int(success or 0),
                "failure": int(failure or 0),
                "pending": int(pending or 0),
                "files": int(files or 0),
                "bytes": int(size or 0),
                "avg_ms": int(avg_ms or 0),
            }
        return result

    def user_summary(self, user_id: int, hours: int = 24) -> dict:
        out: dict = {
            "total": 0, "success": 0, "failure": 0, "pending": 0, "skipped": 0,
            "files": 0, "bytes": 0, "avg_ms": 0, "last_at": None,
            "by_platform": {}, "last_platform": None, "last_url": None,
        }
        if self.path is None:
            return out
        cutoff = time.time() - hours * 3600
        with self._lock, closing(open_db(self.path, timeout=5)) as db:
            out.update(self._totals(db, "WHERE user_id = ? AND at >= ?", (user_id, cutoff)))
            out["by_platform"] = self._platform_rows(db, "WHERE user_id = ? AND at >= ?", (user_id, cutoff))
            row = db.execute(
                "SELECT platform, url FROM request_log WHERE user_id = ? AND at >= ? "
                "ORDER BY at DESC LIMIT 1", (user_id, cutoff),
            ).fetchone()
            if row:
                out["last_platform"], out["last_url"] = str(row[0]), str(row[1])
        return out

    def global_summary(self, hours: int = 24) -> dict:
        out: dict = {
            "total": 0, "success": 0, "failure": 0, "pending": 0, "skipped": 0,
            "files": 0, "bytes": 0, "avg_ms": 0, "last_at": None,
            "by_platform": {}, "users": 0, "guilds": 0, "active_users": 0, "active_guilds": 0,
        }
        if self.path is None:
            return out
        cutoff = time.time() - hours * 3600
        day_cutoff = time.time() - 86400
        with self._lock, closing(open_db(self.path, timeout=5)) as db:
            out.update(self._totals(db, "WHERE at >= ?", (cutoff,)))
            out["by_platform"] = self._platform_rows(db, "WHERE at >= ?", (cutoff,))
            row = db.execute(
                "SELECT COUNT(DISTINCT user_id), COUNT(DISTINCT guild_id) "
                "FROM request_log WHERE at >= ? AND user_id IS NOT NULL", (cutoff,),
            ).fetchone()
            out["users"] = int(row[0] or 0) if row else 0
            out["guilds"] = int(row[1] or 0) if row else 0
            row = db.execute(
                "SELECT COUNT(DISTINCT user_id), COUNT(DISTINCT guild_id) "
                "FROM request_log WHERE at >= ? AND user_id IS NOT NULL", (day_cutoff,),
            ).fetchone()
            out["active_users"] = int(row[0] or 0) if row else 0
            out["active_guilds"] = int(row[1] or 0) if row else 0
        return out

    def platform_summary(self, platform: str, hours: int = 24) -> dict:
        out: dict = {
            "total": 0, "success": 0, "failure": 0, "pending": 0, "skipped": 0,
            "files": 0, "bytes": 0, "avg_ms": 0, "last_at": None, "users": 0, "guilds": 0,
            "top_users": [], "stages": {},
        }
        if self.path is None:
            return out
        cutoff = time.time() - hours * 3600
        with self._lock, closing(open_db(self.path, timeout=5)) as db:
            out.update(self._totals(db, "WHERE platform = ? AND at >= ?", (platform, cutoff)))
            row = db.execute(
                "SELECT COUNT(DISTINCT user_id), COUNT(DISTINCT guild_id) "
                "FROM request_log WHERE platform = ? AND at >= ? AND user_id IS NOT NULL",
                (platform, cutoff),
            ).fetchone()
            out["users"] = int(row[0] or 0) if row else 0
            out["guilds"] = int(row[1] or 0) if row else 0
            out["stages"] = self._average_stages(db, platform, cutoff)
            out["top_users"] = [
                {"user_id": int(user_id), "name": str(name or user_id), "total": int(total or 0)}
                for user_id, name, total in db.execute(
                    "SELECT user_id, MAX(user_name), COUNT(*) FROM request_log "
                    "WHERE platform = ? AND at >= ? AND user_id IS NOT NULL "
                    "GROUP BY user_id ORDER BY COUNT(*) DESC LIMIT 5",
                    (platform, cutoff),
                )
            ]
        return out

    @staticmethod
    def _average_stages(db: sqlite3.Connection, platform: str, cutoff: float) -> dict[str, int]:
        """Average milliseconds per stage over the successful requests that have them."""
        sums: dict[str, int] = {}
        count = 0
        for (raw,) in db.execute(
            "SELECT stages FROM request_log WHERE platform = ? AND at >= ? "
            "AND outcome = 'success' AND stages != ''", (platform, cutoff),
        ):
            try:
                values = {str(name): int(ms) for name, ms in json.loads(raw).items()}
            except (ValueError, TypeError, AttributeError):
                continue
            count += 1
            for name, ms in values.items():
                sums[name] = sums.get(name, 0) + ms
        return dict(sorted(((name, total // count) for name, total in sums.items()),
                           key=lambda item: item[1], reverse=True))

    def format_platform(self, platform: str, hours: int = 24) -> str:
        key = resolve_platform(platform)
        label = PLATFORM_LABELS.get(key or platform, key or platform)
        header = f"📊 **{label}** · {range_label(hours)}"
        if key is None:
            available = ", ".join(sorted(set(PLATFORM_LABELS.values())))
            return f"Bilinmeyen platform: `{platform}`\nSeçenekler: {available}"
        s = self.platform_summary(key, hours)
        if s["total"] == 0:
            return f"{header}\nBu platform için seçilen aralıkta işlem yok."
        lines = [
            header,
            f"📥 Toplam istek: {s['total']}",
            f"✅ Başarılı: {s['success']}",
            f"❌ Başarısız: {s['failure']}",
        ]
        if s["pending"]:
            lines.append(f"⏳ Bekleyen: {s['pending']}")
        if s["skipped"]:
            lines.append(f"⏭️ Atlanan: {s['skipped']}")
        lines.extend([
            f"📊 Başarı oranı: %{_pct(s['success'], s['failure']):.1f}",
            f"📦 Dosya: {s['files']} · 💾 {_human_bytes(s['bytes'])}",
            f"⚡ Ortalama süre: {_human_duration(s['avg_ms'])}",
            f"👥 Kullanıcı: {s['users']} · 🗂️ Sunucu: {s['guilds']}",
            f"🕒 Son işlem: {_human_date(s['last_at'])}",
        ])
        if s["stages"]:
            lines.append(f"⏱️ Sürenin dağılımı: {format_stages(s['stages'], 5)}")
        if s["top_users"]:
            lines.append("")
            lines.append("En çok kullananlar")
            for user in s["top_users"]:
                lines.append(f"• {user['name']} · {user['total']} iş")
        return "\n".join(lines)

    def format_errors(self, hours: int = 24, limit: int = 10) -> str:
        rows = self.recent(hours, limit, outcome="failure")
        header = f"🐞 Son hatalar · {range_label(hours)}"
        if not rows:
            return f"{header}\nSeçilen aralıkta hata kaydı yok."
        lines = [header]
        for row in rows:
            lines.append(
                f"• {_human_date(row['at'])} · **{PLATFORM_LABELS.get(row['platform'], row['platform'])}** "
                f"· {row['user']} · {row['guild']}"
            )
            if row["detail"]:
                lines.append(f"   ↳ {row['detail'][:140]}")
            if row["url"]:
                lines.append(f"   {row['url'][:100]}")
        return "\n".join(lines)

    def format_filtered(self, hours: int = 24, *, platform: str | None = None,
                        outcome: str | None = None, user_id: int | None = None,
                        limit: int = 10) -> str:
        rows = self.recent(hours, limit, outcome=outcome, platform=platform, user_id=user_id)
        filters = []
        if platform:
            filters.append(f"platform={PLATFORM_LABELS.get(platform, platform)}")
        if outcome:
            filters.append(f"sonuc={outcome}")
        if user_id is not None:
            filters.append(f"user={user_id}")
        label = ", ".join(filters) if filters else "filtre yok"
        header = f"📋 İşlem kayıtları · {range_label(hours)} · {label}"
        if not rows:
            return f"{header}\nSeçilen filtrelere uygun kayıt yok."
        lines = [header]
        for row in rows:
            lines.append(
                f"• {_human_date(row['at'])} · **{PLATFORM_LABELS.get(row['platform'], row['platform'])}** "
                f"· {row['outcome']} · {row['user']}"
            )
            if row["detail"]:
                lines.append(f"   ↳ {row['detail'][:120]}")
        return "\n".join(lines)

    def _format_platforms(self, rows: dict[str, dict], limit: int = 12) -> list[str]:
        lines: list[str] = []
        for platform, p in list(rows.items())[:limit]:
            label = PLATFORM_LABELS.get(platform, platform)
            bits = [f"✅ {p['success']} ❌ {p['failure']}"]
            if p.get("pending"):
                bits.append(f"⏳ {p['pending']}")
            if p.get("avg_ms"):
                bits.append(_human_duration(p["avg_ms"]))
            if p.get("bytes"):
                bits.append(_human_bytes(p["bytes"]))
            if p.get("files"):
                bits.append(f"{p['files']} dosya")
            bits.append(f"{p['total']} iş")
            lines.append(f"• {label}: " + " · ".join(bits))
        return lines

    def format_user(self, user_id: int, hours: int = 24, display_name: str | None = None) -> str:
        s = self.user_summary(user_id, hours)
        name = display_name or str(user_id)
        if s["total"] == 0:
            return f"{name} için {range_label(hours)} işlem yok."
        lines = [
            f"👤 {name} · {user_id}",
            f"📅 Aralık: {range_label(hours)}",
            f"📥 Toplam istek: {s['total']}",
            f"✅ Başarılı: {s['success']}",
            f"❌ Başarısız: {s['failure']}",
        ]
        if s["pending"]:
            lines.append(f"⏳ Bekleyen: {s['pending']}")
        lines.append(f"📊 Başarı oranı: %{_pct(s['success'], s['failure']):.1f}")
        total_files = sum(int(p.get("files") or 0) for p in s["by_platform"].values())
        total_bytes = sum(int(p.get("bytes") or 0) for p in s["by_platform"].values())
        if total_files or total_bytes:
            lines.append(f"📦 Toplam veri: {total_files} dosya · {_human_bytes(total_bytes)}")
        lines.append(f"🕒 Son işlem: {_human_date(s['last_at'])}")
        if s["by_platform"]:
            lines.append("")
            lines.append("Platformlar")
            lines.extend(self._format_platforms(s["by_platform"]))
        # Top provider/detail breakdown when available
        if self.path is not None:
            cutoff = time.time() - hours * 3600
            try:
                with self._lock, closing(open_db(self.path, timeout=5)) as db:
                    rows = db.execute(
                        "SELECT detail, COUNT(*) AS cnt FROM request_log "
                        "WHERE user_id = ? AND at >= ? AND detail != '' "
                        "GROUP BY detail ORDER BY cnt DESC LIMIT 5",
                        (int(user_id), cutoff),
                    ).fetchall()
            except sqlite3.Error:
                rows = []
            if rows:
                lines.append("")
                lines.append("Öne çıkan detaylar")
                for detail, cnt in rows:
                    lines.append(f"• {str(detail)[:60]} · {int(cnt)}x")
        return "\n".join(lines)

    def format_panel(self, hours: int = 24, role: str = "Kullanıcı", maintenance: bool = False) -> str:
        s = self.global_summary(hours)
        lines = [
            "🛡️ Yönetim Paneli",
            f"📅 Aralık: {range_label(hours)}",
            f"🏷️ Rol: {role}",
            "💎 Premium: —",
            f"👥 Toplam kullanıcı: {s['users']}",
            f"🗂️ Toplam sunucu: {s['guilds']}",
            f"🟢 Bugün aktif: {s['active_users']} kullanıcı / {s['active_guilds']} sunucu",
            f"📥 Toplam istek: {s['total']}",
            f"✅ Başarılı: {s['success']}",
            f"❌ Başarısız: {s['failure']}",
            f"⏳ Bekleyen: {s['pending']}",
            f"📊 Başarı oranı: %{_pct(s['success'], s['failure']):.1f}",
            f"🧰 Bakım: {'Açık' if maintenance else 'Kapalı'}",
            f"🕒 Son işlem: {_human_date(s['last_at'])}",
        ]
        if s["by_platform"]:
            lines.append("")
            lines.append("Platformlar")
            lines.extend(self._format_platforms(s["by_platform"], limit=8))
        return "\n".join(lines)

    def format_text(self, hours: int = 24) -> str:
        return self.format_panel(hours)

    def recent(self, hours: int = 24, limit: int = 10, *, outcome: str | None = None,
               platform: str | None = None, user_id: int | None = None) -> list[dict]:
        if self.path is None:
            return []
        cutoff = time.time() - hours * 3600
        clauses = ["at >= ?"]
        params: list[object] = [cutoff]
        if outcome is not None:
            clauses.append("outcome = ?")
            params.append(outcome)
        if platform is not None:
            clauses.append("platform = ?")
            params.append(platform)
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(int(user_id))
        params.append(limit)
        with self._lock, closing(open_db(self.path, timeout=5)) as db:
            rows = db.execute(
                "SELECT at, guild_name, user_name, platform, outcome, url, detail, "
                "file_count, bytes "
                f"FROM request_log WHERE {' AND '.join(clauses)} ORDER BY at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        return [
            {
                "at": float(at), "guild": str(guild or "?"), "user": str(user or "?"),
                "platform": str(platform), "outcome": str(outcome), "url": str(url),
                "detail": str(detail or ""), "files": int(files or 0), "bytes": int(size or 0),
            }
            for at, guild, user, platform, outcome, url, detail, files, size in rows
        ]


REQUESTS = RequestLog()


def main() -> None:
    parser = argparse.ArgumentParser(description="İşlem/indirme isteği kayıt özeti.")
    parser.add_argument("--db", type=Path, default=Path("data/request_log.sqlite3"))
    parser.add_argument("--hours", type=int, default=24)
    parser.add_argument("--range", default=None, help="24s / 7g / 30g gibi aralık")
    parser.add_argument("--user", type=int, default=None)
    parser.add_argument("--platform", default=None)
    parser.add_argument("--export-csv", type=Path, default=None)
    parser.add_argument("--export-json", type=Path, default=None)
    args = parser.parse_args()
    hours = parse_range(args.range) if args.range else None
    if hours is None:
        hours = max(1, min(args.hours, MAX_HOURS))
    if not args.db.is_file():
        print("Henüz işlem kaydı yok. Bot çalıştıktan sonra tekrar deneyin.")
        return
    log = RequestLog(args.db, initialize=False)
    if args.export_csv:
        count = log.export_csv(args.export_csv, hours=hours, user_id=args.user)
        print(f"{count} kayıt CSV olarak yazıldı: {args.export_csv}")
        return
    if args.export_json:
        count = log.export_json(args.export_json, hours=hours, user_id=args.user)
        print(f"{count} kayıt JSON olarak yazıldı: {args.export_json}")
        return
    if args.platform:
        print(log.format_platform(args.platform, hours))
        return
    if args.user is not None:
        print(log.format_user(args.user, hours))
        return
    print(log.format_panel(hours))
    rows = log.recent(hours, limit=8)
    if rows:
        print()
        print("Son işlemler:")
        for row in rows:
            print(f"  [{row['outcome']}] {row['platform']} | {row['guild']} / {row['user']} | "
                  f"{row['files']} dosya {_human_bytes(row['bytes'])} | {row['url'][:80]}")


if __name__ == "__main__":
    main()
