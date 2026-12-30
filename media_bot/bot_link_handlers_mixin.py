"""Extracted link/media handler methods for MediaBot."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import discord
import httpx

from . import i18n
from .adult import channel_is_nsfw, istanbul_day
from .discord_support import ThreadMessage, VIDEO_SUFFIXES
from .download import DownloadError
from .errors import short_reason, user_message
from .guild_settings import QUALITY_CHOICES, SETTINGS
from .highlight_state import highlight_id
from .links import PostLink
from .limits import attachment_batches
from .metadata_fallback import Preview
from .progress import ProgressReporter
from .reddit_post import RedditPost
from .retry_view import RetryView
from .trace import fail, stage
from .x_card import is_sensitive
from .youtube_view import YoutubeChoiceView

LOG = logging.getLogger("media_bot.bot")


async def reddit_refusal(bot, message, link: PostLink, post: RedditPost | None,
                         locale: str) -> str | None:
    """Why a Reddit post may not be shown here, or ``None`` when it may."""
    from .adult_override import is_approved

    B = __import__("media_bot.bot", fromlist=[""])
    adult = await B.reddit_adult_status(post)
    if adult is None and is_approved(link.post_id):
        # Owner approved this exact post after checking it; treat as SFW.
        LOG.warning("Reddit post %s passed by owner approval (maturity unverified)", link.post_id)
        adult = False
    if adult is None:
        fail("+18 bilgisi yok" if post else "Reddit bilgisi alınamadı")
        return i18n.t("adult_unverified" if post else "reddit_lookup_failed", locale)
    return await adult_refusal(bot, message, locale) if adult else None


async def adult_refusal(bot, message, locale: str) -> str | None:
    """Apply the channel rule and the daily allowance to a +18 post."""
    if not channel_is_nsfw(message.channel):
        fail("+18, kanal uygun değil")
        return i18n.t("adult_channel_only", locale)
    if not await bot.adult_quota.aclaim(message.author.id, istanbul_day()):
        fail("+18 günlük sınırı")
        return i18n.t("adult_daily_limit", locale)
    return None


async def x_refusal(bot, message, post: dict | None, locale: str) -> str | None:
    """Why an X post may not be shown here, or ``None`` when it may.

    FxTwitter answers 404 for sensitive posts, so a post nobody could describe
    may well be one: the media routes could still fetch it.
    """
    if post is None:
        if channel_is_nsfw(getattr(message, "channel", None)):
            return None
        fail("X bilgisi alınamadı")
        return i18n.t("x_unverified", locale)
    return await adult_refusal(bot, message, locale) if is_sensitive(post) else None


class LinkHandlersMixin:
    def _youtube_quality(self, message) -> str:
        guild = getattr(message, "guild", None)
        if guild is None:
            return "sor"
        quality = SETTINGS.get(guild.id).youtube_quality
        return quality if quality in QUALITY_CHOICES else "sor"

    async def _auto_thread_message(self, message: discord.Message, links: list[PostLink]):
        """Open a thread for a media post when the guild prefers it."""
        guild = getattr(message, "guild", None)
        if guild is None or isinstance(getattr(message, "channel", None), discord.Thread):
            return message
        if not SETTINGS.get(guild.id).auto_thread:
            return message
        name = " ".join(re.sub(r"https?://\S+", " ", message.content or "").split())[:80]
        try:
            thread = await message.create_thread(name=name or "🎬 video",
                                                 auto_archive_duration=1440)
        except (discord.HTTPException, AttributeError, TypeError) as exc:
            LOG.info("Otomatik thread açılamadı: %s", exc)
            return message
        LOG.info("Otomatik thread açıldı: %s (%s)", thread.id, name or "video")
        return ThreadMessage(message, thread)

    async def _fit_attachments(self, files: list[Path], message: object) -> list[Path] | None:
        """Reencode oversized videos after a 413 so one retry can succeed."""
        B = __import__("media_bot.bot", fromlist=[""])
        limit = B.upload_limit(message, self.upload_bytes)
        reduced: list[Path] = []
        changed = False
        for path in files:
            try:
                size = path.stat().st_size
            except OSError:
                reduced.append(path)
                continue
            if path.suffix.lower() not in VIDEO_SUFFIXES or size < 2 * 1024 * 1024:
                reduced.append(path)
                continue
            target = path.with_name(f"{path.stem}.fit{path.suffix}")
            budget = max(1, int(min(size * 0.7, (limit or size) * 0.9)))
            if await B.fit_video(path, target, budget, force=True, max_height=480):
                reduced.append(target)
                changed = True
            else:
                reduced.append(path)
        return reduced if changed else None

    async def _handle_link(self, message: discord.Message, link: PostLink, status_message: discord.Message | None = None) -> str | tuple[str, list[Path]] | tuple[str, list[Path], YoutubeChoiceView]:
        B = __import__("media_bot.bot", fromlist=[""])
        locale = i18n.locale_for_message(message)

        async def set_status(text: str) -> None:
            if not status_message:
                return
            try:
                await status_message.edit(content=text)
            except (discord.HTTPException, AttributeError, TypeError):
                pass

        if link.platform == "threads":
            await set_status(i18n.t("resolving", locale))
            link = await B.resolve_threads_link(link, self.cookie_file) or link
            if highlight := B.highlight_post_link(link.url):
                # Threads-only short links like /s/highlight:<ig_id> point at an
                # Instagram highlight album, so hand off to the Instagram flow.
                link = highlight
        if link.platform == "spotify":
            await set_status(i18n.t("preparing", locale))
            return await self._handle_spotify(message, link, status_message=status_message)
        if link.platform == "bluesky":
            await set_status(i18n.t("preparing", locale))
            return await self._handle_bluesky(message, link, status_message=status_message)
        if link.platform == "reddit":
            await set_status(i18n.t("preparing", locale))
            return await self._handle_reddit(message, link, status_message=status_message)
        if link.platform == "youtube":
            limit = B.upload_limit(message, self.upload_bytes)
            quality = self._youtube_quality(message)
            if link.is_short or "/shorts/" in urlsplit(link.url).path.lower():
                # Shorts use the highest format that can fit the upload limit;
                # skip the interactive quality picker for these links.
                quality = "1080"
            if quality == "sor":
                view = B.YoutubeChoiceView(bot=self, source_message=message, link=link,
                                         title=i18n.t("youtube_title", locale),
                                         upload_limit=limit)
                view.prompt_message = await message.reply(view=view, mention_author=False, suppress_embeds=True)
                return "pending", [], view
            started = time.monotonic()
            status = None
            try:
                status = await message.reply(
                    view=B.status_view(
                        i18n.t("youtube_title", locale),
                        i18n.t("youtube_preparing", locale, quality=quality),
                    ),
                    mention_author=False, suppress_embeds=True,
                )
            except discord.HTTPException as exc:
                LOG.warning("YouTube durum kartı gönderilemedi: %s", exc)
            ok, files, detail = await B.deliver_youtube(
                self, message, link, quality, limit, started=started,
            )
            if status:
                text = (i18n.t("youtube_sent", locale, detail=detail)
                        if ok else f"❌ {detail[:300]}")
                try:
                    await status.edit(view=B.status_view(
                        i18n.t("youtube_title", locale), text
                    ))
                except discord.HTTPException as exc:
                    LOG.warning("YouTube durum kartı güncellenemedi: %s", exc)
            return ("success" if ok else "failure"), files
        if link.platform == "x":
            await set_status(i18n.t("preparing", locale))
            return await self._handle_x(message, link, status_message=status_message)
        caption_task = asyncio.create_task(B.fetch_caption(link, self.cookie_file))

        with tempfile.TemporaryDirectory(prefix="discord-media-") as tmp:
            folder = Path(tmp)
            media: list[Path] = []
            error: DownloadError | None = None
            user_id = getattr(getattr(message, "author", None), "id", None)
            await set_status(i18n.t("downloading", locale))
            limit_bytes = B.upload_limit(message, self.upload_bytes)
            sent_files: list[Path] = []
            uploaded: set[Path] = set()
            batches_sent = 0
            caption: str | None = None
            caption_resolved = False
            caption_pending = False
            chunks: list[str] = []
            first_media_message: discord.Message | None = None
            first_media_batch: list[Path] = []
            first_media_audio_button = False
            caption_included = False
            caption_patch_task: asyncio.Task | None = None

            async def resolve_caption(*, timeout: float | None = None, wait: bool = False) -> None:
                nonlocal caption, caption_resolved, caption_pending, chunks
                if caption_resolved and caption:
                    return
                if not caption:
                    info_caption = B._extract_download_caption(folder)
                    if info_caption:
                        caption = info_caption
                        caption_resolved = True
                        caption_pending = False
                        chunks = B.display_chunks(caption)
                        return
                try:
                    if wait:
                        caption = await caption_task
                        caption_resolved = True
                        caption_pending = False
                    elif caption_task.done():
                        caption = await caption_task
                        caption_resolved = True
                        caption_pending = False
                    elif timeout is None:
                        caption_pending = True
                        return
                    else:
                        caption = await asyncio.wait_for(asyncio.shield(caption_task), timeout=timeout)
                        caption_resolved = True
                        caption_pending = False
                except TimeoutError:
                    LOG.info("Caption fetch timed out for %s; will patch later if available", link.platform)
                    caption_pending = not caption_task.done()
                    if not caption_pending:
                        try:
                            caption = await caption_task
                        except Exception:
                            caption = None
                        caption_resolved = True
                    return
                except Exception:
                    LOG.exception("Caption unavailable for %s", link.platform)
                    caption = None
                    caption_resolved = True
                    caption_pending = False
                chunks = B.display_chunks(caption)

            def first_media_card_kwargs() -> dict[str, object]:
                # Same owner/bot/audio options the first card was built with, so a
                # caption patch does not bring back the audio file tile.
                if not first_media_audio_button:
                    return {}
                return {
                    "owner_id": getattr(getattr(message, "author", None), "id", None),
                    "bot_owner_id": getattr(self, "owner_id", None),
                    "bot": self,
                    "audio_as_button": True,
                }

            def _track_caption_patch_task(task: asyncio.Task) -> None:
                try:
                    task.result()
                except asyncio.CancelledError:
                    pass
                except Exception:
                    LOG.exception("Caption patch task failed for %s", link.platform)

            async def maybe_patch_caption() -> None:
                nonlocal caption, caption_resolved, caption_pending, chunks, caption_included
                try:
                    if first_media_message is None or caption_included:
                        return
                    if not caption_task.done():
                        try:
                            caption = await asyncio.wait_for(asyncio.shield(caption_task), timeout=10.0)
                        except Exception:
                            caption = None
                    elif not caption:
                        try:
                            caption = await caption_task
                        except Exception:
                            caption = None

                    if not caption and folder.is_dir():
                        caption = B._extract_download_caption(folder)

                    # A clean "no caption" answer is final; only an errored first
                    # attempt is worth one retry (no fixed sleep before it).
                    clean_miss = (caption_task.done() and not caption_task.cancelled()
                                  and caption_task.exception() is None)
                    if not caption and not clean_miss:
                        try:
                            caption = await B.fetch_caption(link, self.cookie_file)
                        except Exception:
                            caption = None
                    caption_resolved = True
                    caption_pending = False
                    chunks = B.display_chunks(caption)
                    if not caption or not chunks:
                        try:
                            await first_media_message.edit(view=B.media_gallery_view(
                                link.platform, first_media_batch, None, link.url, part=1,
                                show_missing_caption=True, **first_media_card_kwargs(),
                            ))
                            LOG.info("Caption remained unavailable for %s; updated first message", link.platform)
                        except discord.HTTPException as exc:
                            LOG.warning("Caption placeholder edit failed for %s: %s", link.platform, exc)
                        return
                    try:
                        await first_media_message.edit(view=B.media_gallery_view(
                            link.platform, first_media_batch, chunks[0], link.url, part=1,
                            show_missing_caption=False, **first_media_card_kwargs(),
                        ))
                        caption_included = True
                        LOG.info("Caption patched into first message for %s", link.platform)
                    except discord.HTTPException as exc:
                        LOG.warning("Caption edit failed for %s: %s", link.platform, exc)
                        return
                    for index, text_chunk in enumerate(chunks[1:], batches_sent + 1):
                        try:
                            await self._reply(message, view=B.media_gallery_view(
                                link.platform, [], text_chunk, link.url, part=index,
                                show_missing_caption=False,
                            ), as_reply=False)
                        except discord.HTTPException as exc:
                            LOG.warning("Caption continuation send failed for %s: %s", link.platform, exc)
                            break
                finally:
                    if not caption_task.done():
                        caption_task.cancel()
                    await asyncio.gather(caption_task, return_exceptions=True)

            def schedule_caption_patch() -> None:
                nonlocal caption_patch_task
                if caption_patch_task or first_media_message is None or caption_included:
                    return
                caption_patch_task = asyncio.create_task(maybe_patch_caption())
                if hasattr(self, "_background_tasks"):
                    self._background_tasks.add(caption_patch_task)
                    caption_patch_task.add_done_callback(self._background_tasks.discard)
                caption_patch_task.add_done_callback(_track_caption_patch_task)

            async def send_paths(paths: list[Path]) -> None:
                nonlocal batches_sent, first_media_message, first_media_batch, caption_included
                nonlocal first_media_audio_button
                batch = [p for p in paths if p not in uploaded and p.is_file()]
                if not batch:
                    return
                if batches_sent == 0:
                    await resolve_caption(timeout=1.0)
                batches_sent += 1
                is_first = first_media_message is None
                show_missing = caption_resolved or (not caption_pending and is_first)
                if is_first and caption_pending:
                    show_missing = False
                if status_message:
                    await set_status(i18n.t(
                        "progress_uploading_group", locale,
                        count=batches_sent, files=len(sent_files) + len(batch),
                    ))
                view_kwargs: dict[str, object] = {}
                if getattr(link, "spoiler", False):
                    view_kwargs["spoiler"] = True
                author_id = getattr(getattr(message, "author", None), "id", None)
                # Audio is shown as an MP3 button; the file itself is only sent when pressed.
                audio_button = getattr(self, "job_slots", None) is not None and author_id is not None
                view = B.media_gallery_view(
                    link.platform, batch,
                    chunks[0] if is_first and caption_resolved and chunks else None,
                    link.url, part=batches_sent,
                    show_missing_caption=show_missing,
                    owner_id=author_id,
                    bot_owner_id=getattr(self, "owner_id", None),
                    bot=self if getattr(self, "job_slots", None) is not None else None,
                    audio_as_button=audio_button,
                    **view_kwargs,
                )
                upload = [p for p in batch if not (audio_button and p.suffix.lower() == ".mp3")]
                sent = await self._reply(message, files=upload or None, view=view, **view_kwargs)
                for p in batch:
                    uploaded.add(p)
                sent_files.extend(batch)
                if is_first:
                    first_media_message = sent
                    first_media_batch = [Path(p.name) for p in batch]
                    first_media_audio_button = audio_button
                    caption_included = bool(caption_resolved and caption)
                    if not caption_included:
                        schedule_caption_patch()

            async def on_stream_file(paths: list[Path]) -> None:
                # Upload streamed files promptly (progressive delivery).
                for batch in attachment_batches(paths):
                    await send_paths(batch)

            try:
                winner = ""
                try:
                    media, winner = await B.download_media(
                        link, folder, limit_bytes, self.cookie_file,
                        self.cobalt_url, self.cobalt_key, self.gallery_rs_path,
                        user_id=user_id,
                        # Highlight providers may time out after producing a
                        # partial album. Sending streamed files here would expose
                        # that partial result, then resend files from the final
                        # provider result. Send highlights once after resolution.
                        on_file=None if highlight_id(link.url) else on_stream_file,
                    )
                except DownloadError as exc:
                    error = exc
                    media = []
                    fail(short_reason(str(exc)))
                except BaseException:
                    if caption_patch_task is None and not caption_task.done():
                        caption_task.cancel()
                    if caption_patch_task is None:
                        await asyncio.gather(caption_task, return_exceptions=True)
                    raise

                if not media and not sent_files:
                    await resolve_caption(wait=True)
                    preview = await self._reddit_message_preview(message, link) if link.platform == "reddit" else Preview()
                    if not preview.has_content:
                        preview = await B.fetch_preview(link)
                    if caption or preview.has_content:
                        for embed in B.preview_embeds(link, preview, caption):
                            await self._reply(message, embed=embed, view=B.source_button(link.url))
                        return "success", [], None, 0
                    else:
                        if link.platform == "threads" and re.search(r"/(?:share|t|s)/", link.url):
                            await self._reply(message, i18n.t("threads_unresolved", locale),
                                              view=B.source_button(link.url))
                        else:
                            await self._reply(
                                message,
                                user_message(str(error) if error else "no media", locale,
                                             platform=link.platform.upper()),
                                view=RetryView(bot=self, source_message=message, link=link),
                            )
                        return "failure", [], None, 0

                if (media or sent_files) and not caption:
                    download_caption = B._extract_download_caption(folder)
                    if download_caption:
                        caption = download_caption
                        caption_resolved = True
                        caption_pending = False
                        chunks = B.display_chunks(caption)

                # Flush any files from the authoritative result that were not streamed/sent.
                remaining = [p for p in media if p not in uploaded]
                for batch in attachment_batches(remaining):
                    await send_paths(batch)

                if first_media_message and not caption_included:
                    if not caption_resolved:
                        await resolve_caption(wait=False)
                    if caption_resolved and chunks:
                        try:
                            await first_media_message.edit(view=B.media_gallery_view(
                                link.platform, first_media_batch, chunks[0], link.url, part=1,
                                show_missing_caption=False, **first_media_card_kwargs(),
                            ))
                            caption_included = True
                            for index, text_chunk in enumerate(chunks[1:], batches_sent + 1):
                                await self._reply(message, view=B.media_gallery_view(
                                    link.platform, [], text_chunk, link.url, part=index,
                                    show_missing_caption=False,
                                ), as_reply=False)
                        except discord.HTTPException as exc:
                            LOG.warning("Caption edit failed for %s: %s", link.platform, exc)
                    else:
                        schedule_caption_patch()
                elif caption_resolved and chunks and caption_included:
                    for index, text_chunk in enumerate(chunks[1:], batches_sent + 1):
                        await self._reply(message, view=B.media_gallery_view(
                            link.platform, [], text_chunk, link.url, part=index,
                            show_missing_caption=False,
                        ), as_reply=False)

                if status_message and (sent_files or media):
                    await set_status(i18n.t("files_sent", locale,
                                            count=len(sent_files) or len(media)))
                total_bytes = sum(p.stat().st_size for p in media if p.is_file())
                return "success", media, None, total_bytes, winner or ""
            finally:
                if caption_patch_task is None:
                    if not caption_task.done():
                        caption_task.cancel()
                    await asyncio.gather(caption_task, return_exceptions=True)

    async def _reddit_message_preview(self, message: discord.Message, link: PostLink) -> Preview:
        B = __import__("media_bot.bot", fromlist=[""])
        preview = B.reddit_embed_preview(link, getattr(message, "embeds", []))
        if preview.has_content:
            return preview
        # Discord fills in the embed within about a second; poll faster than
        # before (4 x 0.25 s instead of 3 x 0.5 s) so a late embed costs less.
        for _ in range(4):
            await asyncio.sleep(0.25)
            try:
                refreshed = await message.channel.fetch_message(message.id)
            except (discord.HTTPException, AttributeError):
                return Preview()
            preview = B.reddit_embed_preview(link, getattr(refreshed, "embeds", []))
            if preview.has_content:
                return preview
        return Preview()

    async def _handle_bluesky(self, message: discord.Message, link: PostLink, status_message: discord.Message | None = None) -> str | tuple[str, list[Path]]:
        B = __import__("media_bot.bot", fromlist=[""])
        locale = i18n.locale_for_message(message)

        async def set_status(text: str) -> None:
            if not status_message:
                return
            try:
                await status_message.edit(content=text)
            except (discord.HTTPException, AttributeError, TypeError):
                pass

        try:
            post = await B.fetch_bluesky_post(link)
        except httpx.HTTPError as exc:
            LOG.warning("Bluesky API unavailable: %s", exc)
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            key = ("bluesky_rate_limit" if status == 429 else
                   "bluesky_not_found" if status in {400, 401, 403, 404} else
                   "bluesky_unavailable")
            fail(f"Bluesky HTTP {status}" if status else f"Bluesky: {type(exc).__name__}")
            await self._reply(message, i18n.t(key, locale), view=B.source_button(link.url))
            return "failure", []
        if post is None:
            fail("gönderi bulunamadı")
            await self._reply(message, i18n.t("bluesky_not_found", locale),
                              view=B.source_button(link.url))
            return "failure", []
        if post.adult:
            refusal = await adult_refusal(self, message, locale)
            if refusal:
                await self._reply(message, refusal)
                return "failure", []
        spoiler = {"spoiler": True} if link.spoiler else {}
        with tempfile.TemporaryDirectory(prefix="discord-bluesky-") as tmp:
            await set_status(i18n.t("downloading", locale))
            try:
                media = await B.download_bluesky_media(post, Path(tmp), B.upload_limit(message, self.upload_bytes))
            except OSError as exc:
                LOG.warning("Bluesky media unavailable: %s", exc)
                media = []
            caption = post.caption
            if post.media and not media:
                fail("medya indirilemedi")
                caption += "\n\n" + i18n.t("media_not_downloaded", locale)
            chunks = B.display_chunks(caption) or [""]
            batches = list(attachment_batches(media)) or [[]]
            total = len([b for b in batches if b])
            sent = 0
            for index, batch in enumerate(batches):
                if batch and status_message and total > 1:
                    sent += 1
                    await set_status(i18n.t("progress_uploading_part", locale,
                                            part=sent, total=total))
                elif batch and status_message:
                    await set_status(i18n.t("uploading", locale))
                await self._reply(message, files=batch,
                                  view=B.media_gallery_view("bluesky", batch,
                                                          chunks[0] if index == 0 else None,
                                                          link.url, part=index + 1,
                                                          show_missing_caption=False,
                                                          descriptions=list(post.alt_texts[index * 10:(index + 1) * 10]),
                                                          **spoiler),
                                  **spoiler)
            for index, chunk in enumerate(chunks[1:], len(batches) + 1):
                await self._reply(message, view=B.media_gallery_view("bluesky", [], chunk,
                                                                   link.url, part=index,
                                                                   show_missing_caption=False))
            if status_message and batch:
                await set_status(i18n.t("files_sent", locale, count=len(media)))
            return "success", media

    async def _handle_reddit(self, message: discord.Message, link: PostLink, status_message: discord.Message | None = None) -> str | tuple[str, list[Path]]:
        B = __import__("media_bot.bot", fromlist=[""])
        locale = i18n.locale_for_message(message)
        preview = (await self._reddit_message_preview(message, link)
                   if not link.post_id else Preview())
        subreddit_prefix = re.match(r"^r/[^ ]+ · ", preview.title or "")
        title_hint = (preview.title or "")[subreddit_prefix.end():] if subreddit_prefix else None
        try:
            post = await asyncio.wait_for(B.fetch_reddit_post(link, title_hint), timeout=47)
        except TimeoutError:
            post = None
        refusal = await reddit_refusal(self, message, link, post, locale)
        if refusal:
            await self._reply(message, refusal)
            return "failure", []
        return await B.MediaBot._deliver_reddit(
            self, message, link, post, preview, title_hint,
            status_message=status_message,
        )

    async def _deliver_reddit(self, message: discord.Message, link: PostLink,
                              post: RedditPost | None, preview: Preview,
                              title_hint: str | None, status_message: discord.Message | None = None) -> tuple[str, list[Path]]:
        B = __import__("media_bot.bot", fromlist=[""])
        locale = i18n.locale_for_message(message)
        source_url = post.url if post else link.url
        media_files: list[Path] = []
        pending_cards: list[Path] = []
        progress = ProgressReporter(status_message, locale)
        spoiler = {"spoiler": True} if link.spoiler else {}

        async def send_gallery(files: list[Path]) -> None:
            total = len(list(attachment_batches(files)))
            for index, batch in enumerate(attachment_batches(files), 1):
                await progress.uploading(part=index, total=total, force=True)
                await self._reply(
                    message, files=batch,
                    view=B.media_gallery_view("reddit", batch, None, source_url,
                                              part=index, show_missing_caption=False, **spoiler),
                    **spoiler,
                )

        with tempfile.TemporaryDirectory(prefix="discord-reddit-") as tmp:
            if not post and not preview.has_content:
                preview = await self._reddit_message_preview(message, link)
                if not preview.has_content:
                    preview = await B.fetch_preview(link)
            display_post = post
            if not display_post and preview.has_content:
                subreddit = re.search(r"/r/([^/]+)", urlsplit(link.url).path, re.IGNORECASE)
                preview_title = preview.title or "Reddit"
                if " · " in preview_title and preview_title.startswith("r/"):
                    preview_title = preview_title.split(" · ", 1)[1]
                display_post = RedditPost(
                    title_hint or preview_title, preview.description or "",
                    subreddit.group(1) if subreddit else "reddit", "", link.url,
                )
            if display_post:
                bot_user = getattr(self, "user", None)
                footer = f"@{bot_user.name}" if bot_user else "Discord Video Bot"
                # The text is part of the variant: a title-only card must not
                # be reused once the full text is available.
                text_hash = hashlib.sha256(
                    f"{display_post.title}\n{display_post.body}".encode()).hexdigest()[:12]
                variant = f"v2|{'preview' if post is None else 'full'}|{footer}|{text_hash}"
                cache_key = post.url if post else link.url
                cards: list[Path] = []
                cached = await asyncio.to_thread(B.CARD_CACHE.get, "reddit", cache_key, variant)
                if cached is not None:
                    cards = await asyncio.to_thread(B.CARD_CACHE.copy_to, cached, Path(tmp) / "cards")
                if not cards:
                    with stage("card"):
                        cards = await asyncio.to_thread(
                            B.render_reddit_cards, display_post, Path(tmp) / "cards",
                            footer, preview_only=post is None,
                        )
                    if cards:
                        await asyncio.to_thread(
                            B.CARD_CACHE.put, "reddit", cache_key, cards, variant
                        )
                # Sent later, in the same gallery message as the media (or alone).
                pending_cards = list(cards)
                delivered_any = True
            else:
                await self._reply(message, i18n.t("reddit_no_info", locale),
                                  view=B.source_button(link.url))
                delivered_any = False
            if post and post.is_self is True:
                if pending_cards:
                    await send_gallery(pending_cards)
                return ("success" if delivered_any else "failure"), media_files
            await progress.downloading(force=True)
            media_link = B.parse_link(source_url) or link
            user_id = getattr(getattr(message, "author", None), "id", None)

            async def _estimate() -> None:
                await progress.set_estimate(await B.estimate_reddit_media_bytes(media_link))
            # Progress-only; download_media shares the same estimate request.
            estimate_task = asyncio.create_task(_estimate())
            try:
                # Separate folder: download_media scans recursively, so rendered
                # cards under tmp/cards would otherwise be sent a second time.
                media_dir = Path(tmp) / "media"
                media_dir.mkdir(exist_ok=True)
                media, winner = await B.download_media(
                    media_link, media_dir, B.upload_limit(message, self.upload_bytes), self.cookie_file,
                    self.cobalt_url, self.cobalt_key, self.gallery_rs_path,
                    user_id=user_id, on_file=progress.on_file,
                )
            except DownloadError as exc:
                fail(short_reason(str(exc)))
                if pending_cards:
                    await send_gallery(pending_cards)
                return ("success" if delivered_any else "failure"), media_files
            finally:
                if not estimate_task.done():
                    estimate_task.cancel()
                await asyncio.gather(estimate_task, return_exceptions=True)
            media_files.extend(media)
            combined = [*pending_cards, *media]
            pending_cards = []
            if combined:
                await send_gallery(combined)
                delivered_any = True
            if media_files:
                await progress.done(len(media_files))
            total_bytes = sum(p.stat().st_size for p in media_files if p.is_file())
            return ("success" if delivered_any else "failure"), media_files, None, total_bytes, winner or ""

    async def _handle_spotify(self, message: discord.Message, link: PostLink, status_message: discord.Message | None = None) -> str | tuple[str, list[Path]]:
        B = __import__("media_bot.bot", fromlist=[""])
        locale = i18n.locale_for_message(message)
        try:
            track = await B.fetch_track(link)
            source = await B.find_audio_source(track)
            with tempfile.TemporaryDirectory(prefix="discord-spotify-") as tmp:
                if status_message and getattr(status_message, "edit", None) is not None:
                    try:
                        await status_message.edit(content=i18n.t("downloading", locale))
                    except (discord.HTTPException, AttributeError, TypeError):
                        pass
                # Free providers first (cobalt/gendownload); never depend on
                # COOKIE_FILE here — Spotify cookies expire too quickly.
                file, provider = await B.download_youtube(
                    source, Path(tmp), "mp3", B.upload_limit(message, self.upload_bytes),
                    None, self.cobalt_url, self.cobalt_key,
                )
                safe_title = re.sub(r"[^\w .-]", "", track.title, flags=re.UNICODE).strip()[:90] or "parca"
                output = Path(tmp) / f"{safe_title}.mp3"
                if file != output:
                    file = file.replace(output)
                await self._reply(message, files=[file])
                LOG.info("Spotify track delivered as MP3 via %s", provider)
                total_bytes = file.stat().st_size if file.is_file() else 0
                return "success", [file], None, total_bytes, provider or ""
        except DownloadError as exc:
            fail(str(exc) or type(exc).__name__)
            await self._reply(message, i18n.t("spotify_failed", locale, error=str(exc)),
                              view=B.source_button(link.url))
            return "failure", []

    async def _handle_x(self, message: discord.Message, link: PostLink, status_message: discord.Message | None = None) -> str | tuple[str, list[Path]]:
        B = __import__("media_bot.bot", fromlist=[""])
        locale = i18n.locale_for_message(message)
        progress = ProgressReporter(status_message, locale)
        with tempfile.TemporaryDirectory(prefix="discord-x-") as tmp:
            folder = Path(tmp)
            limit = B.upload_limit(message, self.upload_bytes)
            # Start the media race together with the metadata lookup: the
            # download no longer waits for the card APIs (several seconds).
            # The direct route shares the same in-flight fetch_post call.
            user_id = getattr(getattr(message, "author", None), "id", None)
            media_task: asyncio.Task | None = asyncio.create_task(B.download_media(
                link, folder / "media", limit, self.cookie_file,
                self.cobalt_url, self.cobalt_key, self.gallery_rs_path,
                user_id=user_id, on_file=progress.on_file,
            ))
            estimate_task: asyncio.Task | None = None
            try:
                post = await B.fetch_post(link.post_id or "")
                refusal = await x_refusal(self, message, post, locale)
            except BaseException:
                media_task.cancel()
                await asyncio.gather(media_task, return_exceptions=True)
                raise
            if refusal:
                media_task.cancel()
                await asyncio.gather(media_task, return_exceptions=True)
                await self._reply(message, refusal)
                return "failure", []
            if post is not None and not B._has_media(post):
                media_task.cancel()
                await asyncio.gather(media_task, return_exceptions=True)
                media_task = None
            else:
                await progress.downloading(force=True)
                if post:
                    async def _estimate() -> None:
                        estimate = await B.estimate_urls_bytes(
                            [url for url, _kind in B.x_media_urls(post)]
                        )
                        await progress.set_estimate(estimate)
                    estimate_task = asyncio.create_task(_estimate())
            try:
                card_sent = False
                if post:
                    card_path = folder / "x_gonderisi.png"
                    try:
                        bot_user = getattr(self, "user", None)
                        footer = f"@{bot_user.name}" if bot_user else "Discord Video Bot"
                        variant = f"v1|{footer}"
                        cached = await asyncio.to_thread(
                            B.CARD_CACHE.get, "x", link.post_id or link.url, variant
                        )
                        if cached is not None:
                            copied = await asyncio.to_thread(
                                B.CARD_CACHE.copy_to, cached, folder / "card_cache"
                            )
                            if copied:
                                card_path = copied[0]
                        if not card_path.is_file():
                            with stage("card"):
                                await B.create_card(post, card_path, footer)
                            if card_path.is_file():
                                await asyncio.to_thread(
                                    B.CARD_CACHE.put, "x", link.post_id or link.url,
                                    [card_path], variant,
                                )
                    except Exception:
                        LOG.exception("Could not render X card")
                    else:
                        if card_path.is_file() and 0 < card_path.stat().st_size <= limit:
                            await self._reply(message, i18n.t("x_post", locale), [card_path],
                                              view=B.source_button(link.url))
                            card_sent = True

                if media_task is None:
                    if not card_sent:
                        fail("kart hazırlanamadı")
                        ok = await self._send_x_fallback(
                            message, link, post, i18n.t("error_no_media", locale, platform="X"),
                            locale,
                        )
                        return ("success" if ok else "failure"), []
                    return "success", []

                try:
                    media, winner = await media_task
                except DownloadError as exc:
                    fail(short_reason(str(exc)))
                    if not card_sent:
                        ok = await self._send_x_fallback(
                            message, link, post,
                            user_message(str(exc), locale, platform="X"), locale,
                        )
                        return ("success" if ok else "failure"), []
                    return "success", []
                batches = list(attachment_batches(media))
                author_id = getattr(getattr(message, "author", None), "id", None)
                view_kwargs: dict[str, object] = {}
                if getattr(link, "spoiler", False):
                    view_kwargs["spoiler"] = True
                for index, chunk in enumerate(batches, 1):
                    await progress.uploading(part=index, total=len(batches), force=True)
                    view = B.media_gallery_view(
                        "x", chunk, None, link.url, part=index,
                        show_missing_caption=False,
                        owner_id=author_id,
                        bot_owner_id=getattr(self, "owner_id", None),
                        bot=self if getattr(self, "job_slots", None) is not None else None,
                        **view_kwargs,
                    )
                    await self._reply(message, files=chunk, view=view, **view_kwargs)
                if media:
                    await progress.done(len(media))
                total_bytes = sum(p.stat().st_size for p in media if p.is_file())
                return "success", media, None, total_bytes, winner or ""
            finally:
                for task in (estimate_task, media_task):
                    if task is not None:
                        if not task.done():
                            task.cancel()
                        await asyncio.gather(task, return_exceptions=True)

    async def _send_x_fallback(self, message: discord.Message, link: PostLink,
                               post: dict | None, error: str,
                               locale: str | None = None) -> bool:
        B = __import__("media_bot.bot", fromlist=[""])
        locale = locale or i18n.locale_for_message(message)
        preview = (Preview(description=post.get("text")) if post else await B.fetch_preview(link))
        if preview.has_content:
            for embed in B.preview_embeds(link, preview):
                await self._reply(message, embed=embed, view=B.source_button(link.url))
            return True
        await self._reply(message, error)
        return False

