"""Lightweight SQLite-backed persistent job queue for restart recovery."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .sqlite_util import open_db

LOG = logging.getLogger(__name__)
MAX_ATTEMPTS = 2
STALE_SECONDS = 3600


@dataclass(frozen=True)
class QueuedJob:
    id: int
    channel_id: int
    message_id: int
    author_id: int
    guild_id: int
    url: str
    platform: str
    attempts: int
    created_at: float


class PersistentJobQueue:
    """Persist in-flight download jobs so interrupted ones can resume on startup."""

    def __init__(self, path: Path | None = None):
        self.path: Path | None = None
        self._lock = threading.Lock()
        if path is not None:
            self.configure(path)

    def configure(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, closing(open_db(path, timeout=5)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS pending_jobs ("
                "id INTEGER PRIMARY KEY, "
                "channel_id INTEGER NOT NULL, "
                "message_id INTEGER NOT NULL, "
                "author_id INTEGER NOT NULL, "
                "guild_id INTEGER NOT NULL DEFAULT 0, "
                "url TEXT NOT NULL, "
                "platform TEXT NOT NULL, "
                "status TEXT NOT NULL DEFAULT 'pending', "
                "attempts INTEGER NOT NULL DEFAULT 0, "
                "created_at REAL NOT NULL, "
                "updated_at REAL NOT NULL)"
            )
            db.execute("CREATE INDEX IF NOT EXISTS pending_jobs_status ON pending_jobs(status, created_at)")
            cutoff = time.time() - STALE_SECONDS
            db.execute(
                "DELETE FROM pending_jobs WHERE (status IN ('done', 'failed') AND updated_at < ?) "
                "OR (status = 'pending' AND created_at < ?)",
                (cutoff, time.time() - 86400),
            )
            self.path = path

    def enqueue(self, *, channel_id: int, message_id: int, author_id: int,
                guild_id: int, url: str, platform: str) -> int | None:
        if self.path is None or not channel_id or not message_id:
            return None
        now = time.time()
        try:
            with self._lock, closing(open_db(self.path, timeout=5)) as db, db:
                cursor = db.execute(
                    "INSERT INTO pending_jobs "
                    "(channel_id, message_id, author_id, guild_id, url, platform, status, attempts, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?)",
                    (int(channel_id), int(message_id), int(author_id), int(guild_id or 0),
                     url[:1000], platform[:40], now, now),
                )
                return int(cursor.lastrowid) if cursor.lastrowid else None
        except (OSError, sqlite3.Error) as exc:
            LOG.warning("Job queue enqueue failed: %s", exc)
            return None

    def mark_done(self, job_id: int | None) -> None:
        self._set_status(job_id, "done")

    def mark_failed(self, job_id: int | None) -> None:
        self._set_status(job_id, "failed")

    def _set_status(self, job_id: int | None, status: str) -> None:
        if self.path is None or not job_id:
            return
        try:
            with self._lock, closing(open_db(self.path, timeout=5)) as db, db:
                db.execute(
                    "UPDATE pending_jobs SET status = ?, updated_at = ? WHERE id = ?",
                    (status, time.time(), int(job_id)),
                )
        except (OSError, sqlite3.Error) as exc:
            LOG.warning("Job queue update failed: %s", exc)

    def claim_recoverable(self, *, limit: int = 10, max_age_seconds: float = STALE_SECONDS) -> list[QueuedJob]:
        """Return recent pending jobs left behind by a restart and bump attempts."""
        if self.path is None:
            return []
        now = time.time()
        cutoff = now - max_age_seconds
        try:
            with self._lock, closing(open_db(self.path, timeout=5)) as db, db:
                rows = db.execute(
                    "SELECT id, channel_id, message_id, author_id, guild_id, url, platform, attempts, created_at "
                    "FROM pending_jobs "
                    "WHERE status = 'pending' AND created_at >= ? AND attempts < ? "
                    "ORDER BY created_at ASC LIMIT ?",
                    (cutoff, MAX_ATTEMPTS, max(1, int(limit))),
                ).fetchall()
                jobs: list[QueuedJob] = []
                for row in rows:
                    jid = int(row[0])
                    attempts = int(row[7]) + 1
                    db.execute(
                        "UPDATE pending_jobs SET attempts = ?, updated_at = ? WHERE id = ?",
                        (attempts, now, jid),
                    )
                    jobs.append(QueuedJob(
                        id=jid,
                        channel_id=int(row[1]),
                        message_id=int(row[2]),
                        author_id=int(row[3]),
                        guild_id=int(row[4]),
                        url=str(row[5]),
                        platform=str(row[6]),
                        attempts=attempts,
                        created_at=float(row[8]),
                    ))
                return jobs
        except (OSError, sqlite3.Error) as exc:
            LOG.warning("Job queue recovery failed: %s", exc)
            return []

    def pending_count(self) -> int:
        if self.path is None:
            return 0
        try:
            with self._lock, closing(open_db(self.path, timeout=5)) as db:
                row = db.execute("SELECT COUNT(*) FROM pending_jobs WHERE status = 'pending'").fetchone()
            return int(row[0] or 0) if row else 0
        except (OSError, sqlite3.Error):
            return 0


JOB_QUEUE = PersistentJobQueue()
