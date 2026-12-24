"""Owner-approved exceptions to the Reddit maturity gate, one post at a time.

Used only when the bot cannot read a post's maturity flag from any source (the
gate then fails closed). The owner approves a specific post ID with
``!sahibionay <link>``; the approval is stored, logged, and applies to that ID only.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

LOG = logging.getLogger(__name__)
_lock = threading.Lock()
_path: Path | None = None


def configure(path: Path | None) -> None:
    global _path
    with _lock:
        _path = path


def _load() -> dict:
    if _path is None:
        return {}
    try:
        data = json.loads(_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def is_approved(post_id: str | None) -> bool:
    if not post_id:
        return False
    with _lock:
        return post_id in _load()


class OverrideStoreError(RuntimeError):
    """Raised when an approval cannot be written; nothing is approved silently."""


def approve(post_id: str, *, owner_id: int, url: str) -> None:
    with _lock:
        if _path is None:
            raise OverrideStoreError("adult override store is not configured")
        data = _load()
        data[post_id] = {"owner_id": owner_id, "url": url, "at": int(time.time())}
        _path.parent.mkdir(parents=True, exist_ok=True)
        tmp = _path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(_path)
    LOG.warning("Adult gate override approved for reddit post %s by owner %s", post_id, owner_id)
