"""Short-lived provider health state shared by concurrent download jobs."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import ssl
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

LOG = logging.getLogger(__name__)


@dataclass
class _State:
    failures: int = 0
    opened_until: float = 0.0
    probing: bool = False


class CircuitBreaker:
    def __init__(self, max_failures: int = 3, cooldown: float = 150,
                 clock: Callable[[], float] = time.monotonic):
        if max_failures < 1 or cooldown <= 0:
            raise ValueError("Invalid circuit breaker limits")
        self.max_failures = max_failures
        self.cooldown = cooldown
        self.clock = clock
        self._states: dict[tuple[str, str], _State] = {}
        self._lock = threading.Lock()
        self._path: Path | None = None
        self._dirty_at = 0.0

    def configure(self, path: Path | None) -> None:
        with self._lock:
            self._path = path
        if path is not None:
            self._load(path)

    def _load(self, path: Path) -> None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except Exception as exc:
            LOG.warning("Circuit breaker state could not be loaded: %s", exc)
            return
        now = self.clock()
        loaded: dict[tuple[str, str], _State] = {}
        for key, value in (data.get("open") or {}).items():
            if not isinstance(key, str) or "/" not in key or not isinstance(value, dict):
                continue
            provider, platform = key.split("/", 1)
            remaining = float(value.get("remaining", 0) or 0)
            failures = int(value.get("failures", self.max_failures) or self.max_failures)
            if remaining <= 0:
                continue
            loaded[(provider, platform)] = _State(failures=failures, opened_until=now + remaining)
        if loaded:
            with self._lock:
                self._states.update(loaded)
            LOG.info("Loaded %d open provider circuit(s)", len(loaded))

    def _save_locked(self, force: bool = False) -> None:
        path = self._path
        if path is None:
            return
        now = self.clock()
        if not force and now - self._dirty_at < 5:
            return
        self._dirty_at = now
        payload = {"open": {
            f"{provider}/{platform}": {
                "remaining": round(max(0.0, state.opened_until - now), 1),
                "failures": state.failures,
            }
            for (provider, platform), state in self._states.items()
            if state.opened_until > now
        }}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        except Exception as exc:
            LOG.warning("Circuit breaker state could not be saved: %s", exc)

    def allow(self, provider: str, platform: str) -> bool:
        with self._lock:
            state = self._states.setdefault((provider, platform), _State())
            if state.opened_until:
                if self.clock() < state.opened_until or state.probing:
                    return False
                state.probing = True
            return True

    def success(self, provider: str, platform: str) -> None:
        with self._lock:
            self._states[(provider, platform)] = _State()
            self._save_locked()

    def failure(self, provider: str, platform: str, *, permanent: bool = False) -> bool:
        """Record a provider fault; return True if its circuit is now open.

        If ``permanent`` is True the circuit opens immediately (ignoring
        ``max_failures``) and uses an extended cooldown.
        """
        with self._lock:
            state = self._states.setdefault((provider, platform), _State())
            state.failures += 1
            if state.probing or state.failures >= self.max_failures or permanent:
                state.opened_until = self.clock() + (self.cooldown * 2 if permanent else self.cooldown)
                state.probing = False
                self._save_locked()
                return True
            return False

    def neutral(self, provider: str, platform: str) -> None:
        """A private/missing post is not a provider outage."""
        self.success(provider, platform)

    def abandon(self, provider: str, platform: str) -> None:
        """A cancelled half-open probe must not permanently hold its slot."""
        with self._lock:
            state = self._states.get((provider, platform))
            if state and state.probing:
                state.probing = False
                state.opened_until = self.clock()
                self._save_locked()

    def snapshot(self) -> dict:
        """Open circuits and remaining cooldowns, for the health endpoint."""
        now = self.clock()
        with self._lock:
            open_states = {
                f"{provider}/{platform}": round(max(0.0, state.opened_until - now), 1)
                for (provider, platform), state in self._states.items()
                if state.opened_until > now
            }
        return {"open": open_states, "open_count": len(open_states)}


def provider_fault(error: str | BaseException | None) -> bool:
    if error is None:
        return False
    if isinstance(error, (asyncio.TimeoutError, TimeoutError, ssl.SSLError,
                          httpx.TimeoutException, httpx.TransportError)):
        return True
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code >= 500
    message = str(error).casefold()
    if re.search(r"\b(?:401|403|404|429)\b|private|login required|authrequired", message):
        return False
    return bool(re.search(
        r"timed?\s*out|timeout|zaman aşımı|\bssl\b|\btls\b|certificate|handshake|"
        r"connection (?:refused|reset)|connecterror|readerror|"
        r"\b5\d\d\b|bad gateway|service unavailable|gateway timeout",
        message,
    ))


def is_permanent_error(error: str | BaseException | None) -> bool:
    """True for permanent provider-level rejections that must not be retried.

    Per-post client errors (401/403/404) are neutral and must NOT disable a
    healthy provider for all users. Only provider-level 400/429, 301 endpoint
    moves, and explicit "unsupported platform" rejections open the circuit.
    """
    if error is None:
        return False
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code in (400, 429)
    if hasattr(error, "response") and hasattr(error.response, "status_code"):
        return error.response.status_code in (400, 429)
    message = str(error).casefold()
    return bool(re.search(
        r"(?:http(?:\s+error)?\s*(?:400|429|301)|\b400\s+bad\s+request\b|\b429\s+too\s+many\s+requests\b"
        r"|\b301\s+moved\s+permanently\b|\bmoved\s+permanently\b|\bunsupported\s+platform\b)",
        message,
    ))


BREAKERS = CircuitBreaker()
