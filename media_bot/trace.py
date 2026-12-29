"""Why a request failed and where its time went.

One ``RequestTrace`` is active per request (a context variable, so the tasks a
request starts share it and requests do not mix). Code deep in the download path
reports to it without passing it around; without an active trace nothing happens.
"""

from __future__ import annotations

import functools
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

# When stages overlap (files are uploaded while others still download) the time
# counts for the first active stage in this order, so the parts never add up to
# more than the whole request.
STAGE_LABELS = {
    "upload": "yükleme",
    "compress": "sıkıştırma",
    "card": "kart",
    "download": "indirme",
    "lookup": "bilgi",
}
OUTCOME_LABELS = {
    "no_media": "medya yok",
    "private": "gizli/giriş",
    "bot_check": "bot doğrulaması",
    "quota": "kota",
    "unavailable": "çalışmadı",
    "cooldown": "beklemede",
}
_TIMEOUT = re.compile(r"time?d?\s*out|zaman aşımı", re.IGNORECASE)
_CONNECTION = re.compile(r"connect|connection|readerror|remoteprotocol|getaddrinfo|\bssl\b|\btls\b|handshake",
                         re.IGNORECASE)
_BLOCKED = re.compile(r"\b(?:401|403|451)\b|blocked|forbidden|captcha|cloudflare", re.IGNORECASE)
_MISSING = re.compile(r"\b(?:404|410)\b|not found|not available|removed|deleted", re.IGNORECASE)
_SERVER = re.compile(r"\b5\d\d\b|bad gateway|service unavailable", re.IGNORECASE)
_TOO_LARGE = re.compile(r"exceed upload limit|incomplete gallery|size limit|too large|dosya sınırı", re.IGNORECASE)


def describe_attempt(outcome: str, error: object = "") -> str:
    """Short Turkish reason for one failed provider attempt."""
    if outcome in OUTCOME_LABELS:
        return OUTCOME_LABELS[outcome]
    text = f"{type(error).__name__} {error}" if isinstance(error, BaseException) else str(error or "")
    for pattern, label in (
        (_TIMEOUT, "zaman aşımı"), (_BLOCKED, "engellendi"), (_MISSING, "bulunamadı"),
        (_SERVER, "sunucu hatası"), (_TOO_LARGE, "eksik/çok büyük"), (_CONNECTION, "bağlantı koptu"),
    ):
        if pattern.search(text):
            return label
    return "hata"


class RequestTrace:
    def __init__(self) -> None:
        self.reason = ""
        self.attempts: dict[str, str] = {}
        self._spent: dict[str, float] = {}
        self._active: dict[str, int] = {}
        self._mark = 0.0

    def _tick(self) -> None:
        now = time.monotonic()
        for name in STAGE_LABELS:
            if self._active.get(name):
                self._spent[name] = self._spent.get(name, 0.0) + now - self._mark
                break
        self._mark = now

    def enter(self, name: str) -> None:
        self._tick()
        self._active[name] = self._active.get(name, 0) + 1

    def leave(self, name: str) -> None:
        self._tick()
        self._active[name] = max(0, self._active.get(name, 0) - 1)

    def stages(self) -> dict[str, int]:
        """Milliseconds per stage, longest first."""
        self._tick()
        spent = {name: int(seconds * 1000) for name, seconds in self._spent.items()}
        return dict(sorted(((name, ms) for name, ms in spent.items() if ms > 0),
                           key=lambda item: item[1], reverse=True))

    def detail(self, outcome: str, detail: str = "") -> str:
        """The text to log: keep a specific detail, add what the request reported."""
        if outcome not in {"success", "failure"} or not self.reason:
            return detail
        text = self.reason
        if outcome == "success":
            # The post was delivered, but without (some of) its media.
            text = f"medyasız: {text}"
        if self.attempts:
            text += " · " + ", ".join(f"{name}: {why}" for name, why in self.attempts.items())
        return f"{detail} · {text}" if detail else text


_CURRENT: ContextVar[RequestTrace | None] = ContextVar("media_bot_request_trace", default=None)


@contextmanager
def tracing() -> Iterator[RequestTrace]:
    trace = RequestTrace()
    token = _CURRENT.set(trace)
    try:
        yield trace
    finally:
        _CURRENT.reset(token)


@contextmanager
def stage(name: str) -> Iterator[None]:
    trace = _CURRENT.get()
    if trace is None:
        yield
        return
    trace.enter(name)
    try:
        yield
    finally:
        trace.leave(name)


def traced(function):
    """Run an async function inside a trace; an already active one is reused."""
    @functools.wraps(function)
    async def wrapper(*args, **kwargs):
        if _CURRENT.get() is not None:
            return await function(*args, **kwargs)
        with tracing():
            return await function(*args, **kwargs)
    return wrapper


def staged(name: str):
    """Count the running time of an async function as one stage."""
    def decorate(function):
        @functools.wraps(function)
        async def wrapper(*args, **kwargs):
            with stage(name):
                return await function(*args, **kwargs)
        return wrapper
    return decorate


def described(outcome: str, detail: str = "") -> str:
    trace = _CURRENT.get()
    return trace.detail(outcome, detail) if trace is not None else detail


def current_stages() -> dict[str, int]:
    trace = _CURRENT.get()
    return trace.stages() if trace is not None else {}


def attempt_failed(provider: str, outcome: str, error: object = "") -> None:
    trace = _CURRENT.get()
    if trace is not None:
        trace.attempts[provider] = describe_attempt(outcome, error)


def fail(reason: str) -> None:
    """Say why the request (or its media) failed; the last reason wins."""
    trace = _CURRENT.get()
    if trace is not None:
        trace.reason = " ".join(reason.split())[:160]


def format_stages(stages: dict[str, int], limit: int = 3) -> str:
    return " · ".join(f"{STAGE_LABELS.get(name, name)} {ms / 1000:.1f} sn"
                      for name, ms in list(stages.items())[:limit])
