"""MP3 extraction shared by ``/mp3`` and the MP3 button on media cards."""

from __future__ import annotations

import logging
import tempfile
import time
from pathlib import Path

import discord

from . import i18n
from .links import PostLink
from .maintenance import MAINTENANCE
from .request_gate import channel_allowed, check_request, record_request
from .trace import fail, traced

LOG = logging.getLogger("media_bot.bot")
AUDIO_SOURCES = {".mp3", ".mp4", ".mov", ".webm", ".m4v", ".m4a"}


@traced
async def send_mp3(bot, interaction: discord.Interaction, link: PostLink, *,
                   audio_name: str | None = None) -> None:
    """Answer ``interaction`` with the audio of ``link``."""
    from .bot_link_handlers_mixin import reddit_refusal, x_refusal
    from .discord_support import InteractionMessage, source_button, upload_limit
    from .download import DownloadError, download_media
    from .errors import short_reason
    from .links import parse_link
    from .reddit_post import fetch_reddit_post
    from .video_fit import extract_audio_mp3
    from .x_card import fetch_post
    from .youtube import download_youtube

    started = time.monotonic()
    locale = i18n.locale_code(interaction)
    user_id = interaction.user.id
    message = InteractionMessage(interaction)

    async def refuse(text: str) -> None:
        await interaction.response.send_message(text, ephemeral=True)

    if MAINTENANCE.active and user_id != bot.owner_id:
        await refuse(MAINTENANCE.message)
        return
    if not channel_allowed(bot, getattr(interaction.channel, "id", None)):
        await refuse(i18n.t("channel_not_allowed", locale))
        return
    refusal = await check_request(
        bot, user_id=user_id, guild_id=getattr(interaction.guild, "id", None),
        platform=link.platform, locale=locale,
    )
    if refusal:
        record_request(message, link, outcome="skipped", detail=refusal.detail, started=started)
        await refuse(refusal.text)
        return

    await interaction.response.defer()
    outcome, detail, size = "failure", "mp3", 0

    async def give_up(text: str, reason: str) -> None:
        fail(reason)
        await interaction.followup.send(text, ephemeral=True)

    try:
        async with bot.job_slots.slot(user_id):
            if link.platform == "reddit":
                # Same rule as the card: no audio from a post that is +18 or
                # whose maturity is unknown, except where that is allowed.
                post = await fetch_reddit_post(link)
                text = await reddit_refusal(bot, message, link, post, locale)
                if text:
                    await interaction.followup.send(text, ephemeral=True)
                    return
                link = (parse_link(post.url) if post else None) or link
            elif link.platform == "x":
                post = await fetch_post(link.post_id or "")
                text = await x_refusal(bot, message, post, locale)
                if text:
                    await interaction.followup.send(text, ephemeral=True)
                    return
            limit = upload_limit(interaction, bot.upload_bytes)
            with tempfile.TemporaryDirectory(prefix="discord-mp3-") as tmp:
                folder = Path(tmp)
                if link.platform == "youtube":
                    audio, _ = await download_youtube(
                        link, folder, "mp3", limit, bot.cookie_file, bot.cobalt_url, bot.cobalt_key,
                    )
                else:
                    files, _ = await download_media(
                        link, folder, limit, bot.cookie_file, bot.cobalt_url, bot.cobalt_key,
                        bot.gallery_rs_path, user_id=user_id,
                    )
                    sources = [path for path in files if path.suffix.lower() in AUDIO_SOURCES]
                    if not sources:
                        await give_up("Bu bağlantıda ses çıkarılabilecek video/ses bulunamadı.", "ses yok")
                        return
                    # Prefer the exact audio file the card was showing.
                    source = next((path for path in sources if path.name == audio_name), sources[0])
                    audio = folder / f"{link.platform}_audio.mp3"
                    if not await extract_audio_mp3(source, audio, limit):
                        await give_up("MP3 çıkarılamadı veya dosya boyutu sınırı aşıyor.", "MP3 çıkarılamadı")
                        return
                size = audio.stat().st_size
                with audio.open("rb") as handle:
                    await interaction.followup.send(
                        file=discord.File(handle, filename=audio.name), view=source_button(link.url),
                    )
                outcome = "success"
    except (DownloadError, ValueError) as exc:
        await give_up(f"MP3 alınamadı: {str(exc)[:300]}", short_reason(str(exc)))
    except Exception as exc:
        LOG.exception("MP3 extraction failed for %s", link.platform)
        await give_up("MP3 çıkarılırken beklenmeyen bir hata oluştu.", type(exc).__name__)
    finally:
        record_request(message, link, outcome=outcome, detail=detail, started=started,
                       file_count=int(outcome == "success"), size=size)
