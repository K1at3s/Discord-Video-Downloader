"""Discord-facing helpers: formatting, adapters, and UI builders."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import discord

# Discord's highest upload limit. Anything above this is a config mistake.
UPLOAD_CEILING = 500 * 1024 * 1024
VIDEO_SUFFIXES = {".mp4", ".mov", ".webm", ".m4v"}
COLORS = {"instagram": 0xC13584, "facebook": 0x1877F2, "reddit": 0xFF4500,
          "tiktok": 0x25F4EE, "youtube": 0xFF0033, "x": 0x20262E,
          "threads": 0x20262E, "douyin": 0x25F4EE, "weibo": 0xE6162D,
          "streamable": 0x0F8FFA, "bluesky": 0x1083FE,
          "pinterest": 0xE60023, "vimeo": 0x1AB7EA, "twitch": 0x9146FF,
          "soundcloud": 0xFF5500, "tumblr": 0x35465C, "snapchat": 0xFFFC00,
          "loom": 0x625DF5, "vk": 0x0077FF, "bilibili": 0x00A1D6}


def upload_limit(message: object | None, configured: int) -> int:
    """Use the guild's real upload limit, optionally capped by ``configured``."""
    limit = 0
    guild = getattr(message, "guild", None)
    try:
        limit = int(getattr(guild, "filesize_limit", 0) or 0)
    except (TypeError, ValueError):
        limit = 0
    if configured > 0:
        limit = min(limit, configured) if limit else configured
    if limit <= 0:
        limit = configured or UPLOAD_CEILING
    return max(1, min(limit, UPLOAD_CEILING))


def source_button(url: str) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label="Kaynak", emoji="🔗", style=discord.ButtonStyle.link, url=url))
    return view


def _reel_caption(caption: str) -> tuple[str, str | None, str | None]:
    """Split Instagram's "<text> - @user on <date>" tail into handle and date."""
    match = re.search(r"\s*-\s*@([\w.]+)\s+on\s+(.+?)\s*$", caption, re.DOTALL)
    if not match:
        return caption.strip(), None, None
    return caption[:match.start()].rstrip(), match.group(1), match.group(2).strip()


_MONTHS_TR = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz",
              "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık")


def _instagram_date(media_id: str) -> str | None:
    """Decode the creation date from an Instagram media id (no request needed)."""
    if not media_id:
        return None
    try:
        moment = datetime.fromtimestamp(((int(media_id) >> 23) + 1314220021721) / 1000)
    except (ValueError, OverflowError, OSError):
        return None
    if not 2011 <= moment.year <= datetime.now().year + 1:
        return None
    return f"{moment.day} {_MONTHS_TR[moment.month - 1]} {moment.year}"


def _instagram_story_meta(url: str) -> str | None:
    """`@handle · date` footer for a story link; captions are never shown."""
    match = re.fullmatch(r"/stories/([^/]+)/(\d*)/?", urlsplit(url).path, re.IGNORECASE)
    if not match or match.group(1).lower() == "highlights":
        return None
    username = match.group(1)
    parts = [f"[@{username}](https://www.instagram.com/{username}/)"]
    posted = _instagram_date(match.group(2))
    if posted:
        parts.append(posted)
    return " · ".join(parts)


def _quote(text: str) -> str:
    """Bold every caption line inside a blockquote."""
    return "\n".join("> **" + line + "**" if line else ">" for line in text.splitlines())


class _DeleteMediaButton(discord.ui.Button):
    def __init__(self, *, owner_id: int | None = None, bot_owner_id: int | None = None) -> None:
        super().__init__(label="Sil", emoji="🗑️", style=discord.ButtonStyle.secondary)
        self.owner_id = owner_id
        self.bot_owner_id = bot_owner_id

    async def callback(self, interaction: discord.Interaction) -> None:
        user_id = interaction.user.id
        permissions = getattr(interaction.user, "guild_permissions", None)
        can_manage = bool(getattr(permissions, "manage_messages", False))
        allowed = (
            user_id == self.owner_id
            or (self.bot_owner_id and user_id == self.bot_owner_id)
            or can_manage
        )
        if not allowed:
            await interaction.response.send_message(
                "Bu mesajı yalnızca bağlantıyı paylaşan veya mesaj yönetme izni olan kişi silebilir.",
                ephemeral=True,
            )
            return
        try:
            await interaction.message.delete()
        except discord.HTTPException:
            await interaction.response.send_message("Mesaj silinemedi.", ephemeral=True)


class _ExtractMp3Button(discord.ui.Button):
    def __init__(self, *, bot, source_url: str, owner_id: int | None = None,
                 label: str = "MP3", audio_name: str | None = None) -> None:
        super().__init__(label=label, emoji="🎵", style=discord.ButtonStyle.secondary)
        self.bot = bot
        self.source_url = source_url
        self.owner_id = owner_id
        self.audio_name = audio_name
        self._busy = False

    async def callback(self, interaction: discord.Interaction) -> None:
        if self._busy:
            await interaction.response.send_message("MP3 zaten hazırlanıyor.", ephemeral=True)
            return
        self._busy = True
        import tempfile
        from .download import DownloadError, download_media
        from .links import parse_link
        from .video_fit import extract_audio_mp3
        from .youtube import download_youtube

        link = parse_link(self.source_url)
        if link is None:
            self._busy = False
            await interaction.response.send_message("Bağlantı desteklenmiyor.", ephemeral=True)
            return
        await interaction.response.defer()
        limit_bytes = upload_limit(interaction, getattr(self.bot, "upload_bytes", 0))
        try:
            async with self.bot.job_slots.slot(interaction.user.id):
                with tempfile.TemporaryDirectory(prefix="discord-mp3-") as tmp:
                    folder = Path(tmp)
                    if link.platform == "youtube":
                        audio_path, _ = await download_youtube(
                            link, folder, "mp3", limit_bytes,
                            self.bot.cookie_file, self.bot.cobalt_url, self.bot.cobalt_key,
                        )
                    else:
                        files, _ = await download_media(
                            link, folder, limit_bytes,
                            self.bot.cookie_file, self.bot.cobalt_url, self.bot.cobalt_key,
                            self.bot.gallery_rs_path, user_id=interaction.user.id,
                        )
                        candidates = [
                            p for p in files
                            if p.suffix.lower() in {".mp3", ".mp4", ".mov", ".webm", ".m4v", ".m4a"}
                        ]
                        if not candidates:
                            await interaction.followup.send("Ses çıkarılabilecek video bulunamadı.", ephemeral=True)
                            return
                        # Prefer the exact audio file the card was showing (same name).
                        preferred = [p for p in candidates if p.name == self.audio_name] if self.audio_name else []
                        audio_path = folder / f"{link.platform}_audio.mp3"
                        if not await extract_audio_mp3((preferred or candidates)[0], audio_path, limit_bytes):
                            await interaction.followup.send("MP3 çıkarılamadı veya boyut sınırını aşıyor.", ephemeral=True)
                            return
                    with audio_path.open("rb") as fh:
                        await interaction.followup.send(
                            file=discord.File(fh, filename=audio_path.name),
                            view=source_button(link.url),
                        )
        except (DownloadError, ValueError) as exc:
            await interaction.followup.send(f"MP3 alınamadı: {str(exc)[:300]}", ephemeral=True)
        except Exception:
            await interaction.followup.send("MP3 çıkarılırken hata oluştu.", ephemeral=True)
        finally:
            self._busy = False


def media_gallery_view(platform: str, files: list[Path], caption: str | None,
                       source_url: str, *, part: int = 1,
                       show_missing_caption: bool = True,
                       descriptions: list[str] | None = None,
                       spoiler: bool = False,
                       owner_id: int | None = None,
                       bot_owner_id: int | None = None,
                       bot=None, audio_as_button: bool = False) -> discord.ui.LayoutView:
    label = {"instagram": "Instagram", "facebook": "Facebook", "reddit": "Reddit",
             "tiktok": "TikTok", "youtube": "YouTube", "x": "X", "threads": "Threads",
             "douyin": "Douyin", "weibo": "Weibo", "streamable": "Streamable",
             "bluesky": "Bluesky", "pinterest": "Pinterest", "vimeo": "Vimeo",
             "twitch": "Twitch", "soundcloud": "SoundCloud", "tumblr": "Tumblr",
             "snapchat": "Snapchat", "loom": "Loom", "vk": "VK",
             "bilibili": "Bilibili"}.get(platform, platform.title())
    heading = f"### {label} gönderisi" if part == 1 else f"### {label} gönderisi · {part}. bölüm"
    children: list[discord.ui.Item] = [discord.ui.TextDisplay(heading)]
    visual = [path for path in files if path.suffix.lower() != ".mp3"]
    audio = [path for path in files if path.suffix.lower() == ".mp3"]
    if (platform == "instagram" and part == 1 and len(visual) == 1
            and visual[0].suffix.lower() in {".mp4", ".mov", ".webm", ".m4v"}
            and "/reel/" in urlsplit(source_url).path.lower()):
        view = discord.ui.LayoutView(timeout=None)
        view.add_item(discord.ui.MediaGallery(
            discord.MediaGalleryItem(f"attachment://{visual[0].name}", spoiler=spoiler)
        ))
        details: list[discord.ui.Item] = [
            discord.ui.TextDisplay("## Instagram Reel"),
            discord.ui.Separator(),
        ]
        body, username, posted = _reel_caption(caption) if caption else ("", None, None)
        if body:
            details.append(discord.ui.TextDisplay(_quote(body[:3600])))
        elif show_missing_caption:
            details.append(discord.ui.TextDisplay("-# Gönderi açıklamasına erişilemiyor."))
        meta = " · ".join(part for part in (
            f"[@{username}](https://www.instagram.com/{username}/)" if username else "",
            posted or "",
        ) if part)
        source = discord.ui.Button(label="Kaynak", emoji="🔗",
                                   style=discord.ButtonStyle.link, url=source_url)
        if meta:
            details.append(discord.ui.Section(discord.ui.TextDisplay("-# " + meta), accessory=source))
            if owner_id is not None:
                action_items: list[discord.ui.Item] = []
                if bot is not None:
                    action_items.append(_ExtractMp3Button(bot=bot, source_url=source_url, owner_id=owner_id))
                action_items.append(_DeleteMediaButton(owner_id=owner_id, bot_owner_id=bot_owner_id))
                details.append(discord.ui.ActionRow(*action_items))
        else:
            action_items = [source]
            if owner_id is not None:
                if bot is not None:
                    action_items.append(_ExtractMp3Button(bot=bot, source_url=source_url, owner_id=owner_id))
                action_items.append(_DeleteMediaButton(owner_id=owner_id, bot_owner_id=bot_owner_id))
            details.append(discord.ui.ActionRow(*action_items))
        view.add_item(discord.ui.Container(*details, accent_color=COLORS.get(platform, 0x5865F2)))
        return view
    if visual:
        children.append(discord.ui.MediaGallery(*(
            discord.MediaGalleryItem(
                f"attachment://{path.name}",
                description=(descriptions[index][:1024] or None) if descriptions and index < len(descriptions) else None,
                spoiler=spoiler,
            ) for index, path in enumerate(visual)
        )))
    # Audio can be shown as an MP3 button instead of a file tile; the button
    # sends the mp3 into the chat when pressed (see _ExtractMp3Button).
    audio_buttons = audio_as_button and bool(audio) and bot is not None and owner_id is not None
    if not audio_buttons:
        for path in audio:
            children.append(discord.ui.File(f"attachment://{path.name}", spoiler=spoiler))
    story_meta = _instagram_story_meta(source_url) if platform == "instagram" else None
    if caption:
        children.append(discord.ui.Separator())
        if platform == "facebook" and caption.rstrip().endswith(("...", "…")):
            children.append(discord.ui.TextDisplay("-# Açıklama önizlemesi"))
        children.append(discord.ui.TextDisplay(_quote(caption[:3600])))
    elif part == 1 and not story_meta and show_missing_caption:
        children.append(discord.ui.TextDisplay("-# Gönderi açıklamasına erişilemiyor."))
    source = discord.ui.Button(label="Kaynak", emoji="🔗", style=discord.ButtonStyle.link, url=source_url)
    has_video = any(p.suffix.lower() in VIDEO_SUFFIXES for p in visual)
    extra_buttons: list[discord.ui.Item] = []
    if owner_id is not None:
        if bot is not None and has_video and part == 1:
            extra_buttons.append(_ExtractMp3Button(bot=bot, source_url=source_url, owner_id=owner_id))
        if audio_buttons:
            # One MP3 button per audio file, capped so the row stays within Discord's 5-button limit.
            for index, path in enumerate(audio[:3], 1):
                label = "MP3" if len(audio) == 1 else f"MP3 {index}"
                extra_buttons.append(_ExtractMp3Button(bot=bot, source_url=source_url, owner_id=owner_id,
                                                       label=label, audio_name=path.name))
        extra_buttons.append(_DeleteMediaButton(owner_id=owner_id, bot_owner_id=bot_owner_id))
    if story_meta:
        children.append(discord.ui.Section(discord.ui.TextDisplay("-# " + story_meta), accessory=source))
        if extra_buttons:
            children.append(discord.ui.ActionRow(*extra_buttons))
    else:
        children.append(discord.ui.ActionRow(source, *extra_buttons))
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(*children, accent_color=COLORS.get(platform, 0x5865F2)))
    return view


def reddit_embed_preview(link, embeds: list[discord.Embed]):
    """Use Discord's Reddit unfurl when Reddit blocks anonymous requests."""
    from .metadata_fallback import Preview

    subreddit = re.search(r"/r/([^/]+)", urlsplit(link.url).path, re.IGNORECASE)
    for embed in embeds:
        data = embed.to_dict()
        provider = (data.get("provider") or {}).get("name", "").lower()
        embed_url = data.get("url") or ""
        host = (urlsplit(embed_url).hostname or "").lower()
        if provider != "reddit" and host not in {"reddit.com", "www.reddit.com", "old.reddit.com"}:
            continue
        title = data.get("title") or None
        if subreddit and title:
            title = f"r/{subreddit.group(1)} · {title}"
        elif subreddit:
            title = f"r/{subreddit.group(1)}"
        description = data.get("description") or None
        image = (data.get("image") or {}).get("url") or (data.get("thumbnail") or {}).get("url")
        return Preview(title=title, description=description, image=image)
    return Preview()


class InteractionMessage:
    """Message-like adapter so prefix handlers can serve slash commands too."""

    def __init__(self, interaction: discord.Interaction, *, mentions: list | None = None):
        self.interaction = interaction
        self.author = interaction.user
        self.guild = interaction.guild
        self.channel = interaction.channel
        self.id = interaction.id
        self.mentions = mentions or []

    async def reply(self, content: str = "", **kwargs):
        # Interaction responses do not support message-only options.
        kwargs.pop("mention_author", None)
        kwargs.pop("suppress_embeds", None)
        # discord.py validates explicitly supplied views and rejects None.
        # Callers commonly pass optional fields through the message adapter.
        kwargs = {key: value for key, value in kwargs.items() if value is not None}
        if self.interaction.response.is_done():
            return await self.interaction.followup.send(content=content or None, **kwargs)
        return await self.interaction.response.send_message(content=content or None, **kwargs)


class ThreadMessage:
    """Message-like adapter that sends every reply into an auto-created thread."""

    def __init__(self, original, thread):
        self.original = original
        self.thread = thread

    def __getattr__(self, name):
        return getattr(self.original, name)

    @property
    def channel(self):
        return self.thread

    async def reply(self, content: str = "", *, files=None, embed=None, view=None,
                    mention_author: bool = False, suppress_embeds: bool = False, **kwargs):
        return await self.thread.send(
            content=(content or None), files=files or [], embed=embed, view=view,
            suppress_embeds=suppress_embeds, **kwargs,
        )
