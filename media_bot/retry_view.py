"""Retry button shown after a failed download."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import discord

from . import i18n
from .guild_settings import SETTINGS
from .links import PostLink
from .maintenance import MAINTENANCE
from .request_log import REQUESTS

LOG = logging.getLogger(__name__)


class RetryButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Tekrar dene", emoji="🔁", style=discord.ButtonStyle.secondary,
                         custom_id="retry-download")

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.view
        if isinstance(view, RetryView):
            await view.retry(interaction)


class RetryView(discord.ui.View):
    def __init__(self, *, bot, source_message: discord.Message, link: PostLink):
        super().__init__(timeout=1800)
        self.bot = bot
        self.source_message = source_message
        self.link = link
        self._in_flight = False
        self.add_item(RetryButton())

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        owner_id = getattr(self.bot, "owner_id", None)
        if interaction.user.id != self.source_message.author.id and interaction.user.id != owner_id:
            await interaction.response.send_message(
                i18n.t("retry_not_owner", i18n.locale_for_message(self.source_message)),
                ephemeral=True,
            )
            return False
        if MAINTENANCE.active and interaction.user.id != owner_id:
            await interaction.response.send_message(MAINTENANCE.message, ephemeral=True)
            return False
        return True

    def _set_disabled(self, disabled: bool) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = disabled

    async def retry(self, interaction: discord.Interaction) -> None:
        if self._in_flight:
            return
        self._in_flight = True
        await interaction.response.defer()
        self._set_disabled(True)
        try:
            await interaction.message.edit(view=self)
        except discord.HTTPException:
            pass

        locale = i18n.locale_for_message(self.source_message)
        guild_settings = SETTINGS.get(getattr(self.source_message.guild, "id", 0))
        if not guild_settings.platform_enabled(self.link.platform):
            self._in_flight = False
            try:
                await interaction.followup.send(
                    i18n.t("platform_disabled", locale, platform=self.link.platform.upper()),
                    ephemeral=True,
                )
            except discord.HTTPException:
                pass
            return

        outcome = "failure"
        files: list[Path] = []
        detail = "retry"
        pending_target = None
        precomputed_bytes: int | None = None
        started = time.monotonic()
        try:
            slots = getattr(self.bot, "job_slots", None)
            if slots is not None:
                async with slots.slot(interaction.user.id):
                    result = await self.bot._handle_link(self.source_message, self.link)
            else:
                result = await self.bot._handle_link(self.source_message, self.link)
            if isinstance(result, tuple):
                outcome = result[0]
                files = result[1]
                if len(result) > 2:
                    third = result[2]
                    if isinstance(third, int) and not hasattr(third, "request_id"):
                        precomputed_bytes = third
                    else:
                        pending_target = third
            elif result in {"success", "failure", "pending", "skipped"}:
                outcome = result
            else:
                outcome = "success"
        except discord.Forbidden:
            detail = "forbidden"
        except discord.HTTPException as exc:
            detail = f"http:{exc.status}"
        except Exception:
            LOG.exception("Retry failed for %s", self.link.url)
            detail = "exception"
        finally:
            self._in_flight = False
            total_bytes = (
                precomputed_bytes
                if precomputed_bytes is not None
                else sum(p.stat().st_size for p in files if p.is_file())
            )
            record_id = REQUESTS.record(
                guild_id=getattr(self.source_message.guild, "id", None),
                guild_name=getattr(self.source_message.guild, "name", None),
                channel_id=getattr(self.source_message.channel, "id", None),
                user_id=getattr(self.source_message.author, "id", None),
                user_name=str(getattr(self.source_message.author, "name", self.source_message.author)),
                platform=self.link.platform,
                url=self.link.url,
                outcome=outcome,
                detail=detail,
                elapsed_ms=int((time.monotonic() - started) * 1000),
                file_count=len(files),
                bytes=total_bytes,
            )
            if pending_target is not None and record_id:
                pending_target.request_id = record_id

        if outcome == "pending":
            message = i18n.t("retry_started", locale)
        elif outcome == "success":
            message = i18n.t("retry_success", locale)
        else:
            message = i18n.t("retry_failed", locale)
            self._set_disabled(False)
            try:
                await interaction.message.edit(view=self)
            except discord.HTTPException:
                pass
        try:
            await interaction.followup.send(message, ephemeral=True)
        except discord.HTTPException:
            pass
