"""Limits shared by every way a user can start a download.

Links in chat, slash commands, the context menu and card buttons all go through
here, so none of them can be used to skip the quotas or the platform switches.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path

from . import i18n
from .guild_settings import SETTINGS
from .links import PostLink
from .request_log import REQUESTS
from .trace import current_stages, described, fail, traced

LOG = logging.getLogger("media_bot.bot")
OUTCOMES = {"success", "failure", "pending", "skipped"}


@dataclass(frozen=True)
class Refusal:
    detail: str
    text: str


@dataclass
class Result:
    """The parts of a ``_handle_link`` answer that callers log."""

    outcome: str = "success"
    files: list[Path] | None = None
    detail: str = ""
    size: int | None = None
    pending: object | None = None

    @property
    def total_bytes(self) -> int:
        if self.size is not None:
            return self.size
        return sum(path.stat().st_size for path in self.files or [] if path.is_file())


def unpack_result(result: object) -> Result:
    if not isinstance(result, tuple):
        return Result(result if isinstance(result, str) and result in OUTCOMES else "success", [])
    unpacked = Result(result[0], result[1])
    for extra in result[2:]:
        if isinstance(extra, int) and not isinstance(extra, bool):
            unpacked.size = extra
        elif isinstance(extra, str):
            unpacked.detail = unpacked.detail or extra
        elif hasattr(extra, "request_id"):
            unpacked.pending = extra
    return unpacked


def channel_allowed(bot, channel_id: int | None) -> bool:
    """``CHANNEL_IDS`` limits every download, not only links posted in chat."""
    allowed = getattr(bot, "channel_ids", None)
    return not allowed or channel_id in allowed


def burst_refusal(bot, user_id: int) -> Refusal | None:
    burst = getattr(bot, "link_burst", None)
    if burst is None or user_id == getattr(bot, "owner_id", 0):
        return None
    allowed, wait = burst.allow(user_id)
    if allowed:
        return None
    return Refusal("burst", f"⏳ Çok hızlı istek gönderdin. {wait} saniye sonra tekrar dene.")


async def check_request(bot, *, user_id: int, guild_id: int | None, platform: str,
                        locale: str) -> Refusal | None:
    """Claim one download from every limit, or say why it is refused."""
    if not SETTINGS.get(guild_id or 0).platform_enabled(platform):
        return Refusal("platform_disabled",
                       i18n.t("platform_disabled", locale, platform=platform.upper()))
    if user_id == getattr(bot, "owner_id", 0):
        return None
    if refusal := burst_refusal(bot, user_id):
        return refusal
    # The user's own quota comes first: someone who is already over it must not
    # keep using up the quota the whole server shares.
    for name, entity, scope, detail in (
        ("user_quota", user_id, "user", "quota"),
        ("guild_quota", guild_id, "guild", "guild_quota"),
    ):
        quota = getattr(bot, name, None)
        if quota is None or entity is None:
            continue
        try:
            decision = await quota.aclaim(entity)
        except Exception:
            LOG.exception("%s check failed", name)
            continue
        if not decision.allowed:
            return Refusal(detail, i18n.quota_message(decision, locale, scope=scope))
    return None


def record_request(message, link: PostLink, *, outcome: str, detail: str = "",
                   started: float, file_count: int = 0, size: int = 0) -> int | None:
    guild = getattr(message, "guild", None)
    author = getattr(message, "author", None)
    return REQUESTS.record(
        guild_id=getattr(guild, "id", None),
        guild_name=getattr(guild, "name", None),
        channel_id=getattr(getattr(message, "channel", None), "id", None),
        user_id=getattr(author, "id", None),
        user_name=str(getattr(author, "name", author)),
        platform=link.platform,
        url=link.url,
        outcome=outcome,
        detail=described(outcome, detail),
        elapsed_ms=int((time.monotonic() - started) * 1000),
        file_count=file_count,
        bytes=size,
        stages=current_stages(),
    )


@traced
async def run_link(bot, message, link: PostLink, locale: str) -> Refusal | None:
    """Check, download and log one link that was not posted in chat."""
    started = time.monotonic()
    refusal = await check_request(
        bot, user_id=message.author.id, guild_id=getattr(message.guild, "id", None),
        platform=link.platform, locale=locale,
    )
    if refusal:
        record_request(message, link, outcome="skipped", detail=refusal.detail, started=started)
        return refusal
    result = Result("failure", [], "exception")
    try:
        result = unpack_result(await bot._handle_link(message, link))
    except Exception as exc:
        fail(type(exc).__name__)
        raise
    finally:
        record_id = record_request(
            message, link, outcome=result.outcome, detail=result.detail, started=started,
            file_count=len(result.files or []), size=result.total_bytes,
        )
        if result.pending is not None and record_id:
            result.pending.request_id = record_id
    return None
