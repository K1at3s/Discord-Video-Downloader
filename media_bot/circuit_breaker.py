"""Short-lived provider health state shared by concurrent download jobs."""

from __future__ import annotations

import asyncio
import re
import ssl
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx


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
    """True for permanent provider rejections that must not be retried.

    Client errors (400/401/403/404/429), 301 redirects and explicit
    "unsupported platform" responses never become healthy by retrying in the
    same session, so they open the circuit immediately.
    """
    if error is None:
        return False
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code in (400, 401, 403, 404, 429)
    if hasattr(error, "response") and hasattr(error.response, "status_code"):
        return error.response.status_code in (400, 401, 403, 404, 429)
    message = str(error).casefold()
    return bool(re.search(
        r"\b(?:400|401|403|404|429)\b|\bunsupported platform\b|\b301\b|moved permanently",
        message,
    ))


BREAKERS = CircuitBreaker()
