"""Extracted admin/command helper methods for MediaBot."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import discord

from . import i18n
from .card_cache import CARD_CACHE
from .circuit_breaker import BREAKERS
from .disk import disk_status
from .discord_support import guild_channel
from .guild_settings import SETTINGS
from .highlight_state import HIGHLIGHTS, format_wait
from .maintenance import MAINTENANCE
from .media_cache import MEDIA_CACHE
from .provider_metrics import METRICS
from .request_log import REQUESTS, _human_bytes, parse_range, resolve_outcome, resolve_platform

LOG = logging.getLogger("media_bot.bot")


def _is_admin(message) -> bool:
    permissions = getattr(getattr(message, "author", None), "guild_permissions", None)
    return bool(getattr(permissions, "administrator", False) or getattr(permissions, "manage_guild", False))


class AdminCommandsMixin:
    async def _reply_metrics(self, message: discord.Message) -> None:
        parts = [
            METRICS.format_text(24),
            "",
            METRICS.format_text(168, limit=8),
        ]
        breakers = BREAKERS.snapshot()
        if breakers.get("open"):
            parts.append("")
            items = ", ".join(f"{name} (~{sec}s)" for name, sec in list(breakers["open"].items())[:8])
            parts.append(f"Devre kesici açık: {items}")
        if HIGHLIGHTS.enabled and HIGHLIGHTS.bucket:
            remaining = HIGHLIGHTS.bucket.remaining()
            wait = HIGHLIGHTS.bucket.wait_seconds()
            parts.append("")
            parts.append(
                f"Highlight bucket (indown.io, lokal tahmin): kalan={remaining} "
                f"bekleme={format_wait(wait) if wait > 0 else '0 dk'} "
                f"health={'açık' if HIGHLIGHTS.health_check_enabled else 'kapalı'}"
            )
        cards = CARD_CACHE.stats()
        if cards.get("enabled"):
            lookups = cards.get("hits", 0) + cards.get("misses", 0)
            rate = f"{(cards.get('hits', 0) / lookups) * 100:.0f}%" if lookups else "—"
            parts.append("")
            parts.append(
                f"Kart önbelleği: {cards['entries']} kayıt · {cards['files']} dosya · "
                f"{_human_bytes(cards['bytes'])} · isabet {rate}"
            )
        quota = getattr(self, "user_quota", None)
        if quota is not None and quota.enabled:
            try:
                summary = quota.summary()
            except Exception:
                LOG.exception("Kota özeti okunamadı")
            else:
                parts.append("")
                parts.append(
                    f"Kota (bu saat/gün): {summary['hourly']}/"
                    f"{summary['hourly_limit'] or '∞'} saatlik · {summary['daily']}/"
                    f"{summary['daily_limit'] or '∞'} günlük · {summary['users']} kullanıcı"
                )
        guild_quota = getattr(self, "guild_quota", None)
        if guild_quota is not None and guild_quota.enabled:
            try:
                summary = guild_quota.summary()
            except Exception:
                LOG.exception("Guild kota özeti okunamadı")
            else:
                parts.append(
                    f"Sunucu kotası (bu saat/gün): {summary['hourly']}/"
                    f"{summary['hourly_limit'] or '∞'} saatlik · {summary['daily']}/"
                    f"{summary['daily_limit'] or '∞'} günlük · {summary['guilds']} sunucu"
                )
        slots = getattr(self, "job_slots", None)
        if slots is not None:
            try:
                queue = slots.snapshot()
            except Exception:
                queue = None
            if queue is not None:
                capacity = getattr(self, "concurrency", 0)
                parts.append("")
                parts.append(
                    f"İş kuyruğu: {queue['active']}/{capacity} çalışıyor · "
                    f"{queue['waiting']} bekliyor"
                )
        database_path = getattr(self, "database_path", None)
        if database_path is not None:
            disk = disk_status(database_path.parent)
            if disk["free_mb"] is not None:
                flag = " · DÜŞÜK" if disk["low"] else ""
                parts.append("")
                parts.append(
                    f"Disk: {disk['free_mb']} MB boş "
                    f"(eşik {disk['min_free_mb']} MB){flag}"
                )
        text = "\n".join(parts).strip()
        await self._reply(message, text[:1900])

    async def _reply_request_stats(self, message: discord.Message, argument: str = "") -> None:
        hours = 24
        platform: str | None = None
        outcome: str | None = None
        user_id: int | None = None
        for token in argument.split():
            raw = token.strip()
            lower = raw.lower()
            if ":" in lower:
                key, value = lower.split(":", 1)
                if key in {"platform", "p"}:
                    resolved = resolve_platform(value)
                    if not resolved:
                        await self._reply(message, f"Bilinmeyen platform: `{value}`")
                        return
                    platform = resolved
                    continue
                if key in {"sonuc", "sonuç", "outcome", "durum", "status"}:
                    resolved = resolve_outcome(value)
                    if not resolved:
                        await self._reply(message, f"Bilinmeyen sonuç: `{value}` (başarılı/başarısız/bekleyen/atlanan)")
                        return
                    outcome = resolved
                    continue
                if key in {"user", "kullanici", "kullanıcı", "uid"}:
                    if value.isdigit():
                        user_id = int(value)
                        continue
                    await self._reply(message, f"Geçersiz kullanıcı ID: `{value}`")
                    return
            parsed = parse_range(raw)
            if parsed is not None:
                hours = parsed
                continue
            resolved_platform = resolve_platform(raw)
            if resolved_platform:
                platform = resolved_platform
                continue
            resolved_outcome = resolve_outcome(raw)
            if resolved_outcome and outcome is None:
                outcome = resolved_outcome
                continue
            await self._reply(
                message,
                f"Bilinmeyen argüman: `{token}`\n"
                "Kullanım: `!stats` · `!stats 7g` · `!stats 7g instagram` · `!log platform:x sonuc:basarili`",
            )
            return
        if outcome is not None or user_id is not None:
            text = REQUESTS.format_filtered(hours, platform=platform, outcome=outcome, user_id=user_id)
        elif platform:
            text = REQUESTS.format_platform(platform, hours)
        else:
            role = "Yönetici" if _is_admin(message) else "Kullanıcı"
            text = REQUESTS.format_panel(hours, role=role, maintenance=MAINTENANCE.active)
        await self._reply(message, text[:1900])

    async def _reply_maintenance(self, message: discord.Message, argument: str = "") -> None:
        action = argument.strip().lower()
        if not action:
            state = "Açık" if MAINTENANCE.active else "Kapalı"
            await self._reply(
                message,
                f"🧰 Bakım modu: **{state}**\n"
                "Açmak için `!bakim ac`, kapatmak için `!bakim kapat`.",
            )
            return
        if action in {"ac", "aç", "on", "1", "açık", "acik"}:
            MAINTENANCE.set(True)
            await self._reply(message, f"🧰 Bakım modu açıldı. {MAINTENANCE.message}")
            return
        if action in {"kapat", "off", "0", "kapalı", "kapali"}:
            MAINTENANCE.set(False)
            await self._reply(message, "✅ Bakım modu kapatıldı; yeni indirmeler yeniden açık.")
            return
        await self._reply(message, "Kullanım: `!bakim` · `!bakim ac` · `!bakim kapat`")

    def _can_manage_guild(self, author) -> bool:
        permissions = getattr(author, "guild_permissions", None)
        return bool((permissions and permissions.manage_guild) or getattr(author, "id", 0) == self.owner_id)

    async def _reply_settings(self, message: discord.Message, argument: str = "") -> None:
        guild = getattr(message, "guild", None)
        if guild is None:
            await self._reply(message, "Bu ayar yalnızca sunucularda kullanılır.")
            return
        if not self._can_manage_guild(getattr(message, "author", None)):
            await self._reply(message, "Bu komut için **Sunucuyu yönet** izni gerekir.")
            return
        locale = i18n.locale_for_message(message)
        usage = i18n.t("settings_usage", locale)
        tokens = argument.split()
        changes: dict = {}
        index = 0
        while index < len(tokens):
            token = tokens[index].lower()
            if token in {"thread", "otomatik_thread", "otothread"}:
                if index + 1 >= len(tokens):
                    await self._reply(message, usage)
                    return
                value = tokens[index + 1].lower()
                if value in {"ac", "aç", "on", "1", "evet"}:
                    changes["auto_thread"] = True
                elif value in {"kapat", "off", "0", "hayir", "hayır"}:
                    changes["auto_thread"] = False
                else:
                    await self._reply(message, usage)
                    return
                index += 2
            elif token in {"youtube", "kalite"}:
                if index + 1 >= len(tokens):
                    await self._reply(message, usage)
                    return
                q_val = tokens[index + 1].lower()
                changes["youtube_quality"] = "sor" if q_val == "ask" else q_val
                index += 2
            elif token in {"yanit", "yanıt", "yanitla", "reply", "cevapla"}:
                if index + 1 >= len(tokens):
                    await self._reply(message, usage)
                    return
                value = tokens[index + 1].lower()
                if value in {"ac", "aç", "on", "1", "evet"}:
                    changes["reply_messages"] = True
                elif value in {"kapat", "off", "0", "hayir", "hayır"}:
                    changes["reply_messages"] = False
                else:
                    await self._reply(message, usage)
                    return
                index += 2
            elif token in {"dil", "lang", "language", "locale"}:
                if index + 1 >= len(tokens):
                    await self._reply(message, usage)
                    return
                value = tokens[index + 1].lower()
                mapping = {
                    "tr": "tr", "turkce": "tr", "türkçe": "tr", "turkish": "tr",
                    "en": "en", "english": "en", "ingilizce": "en", "auto": "auto",
                    "otomatik": "auto", "varsayilan": "auto", "varsayılan": "auto",
                }
                if value not in mapping:
                    await self._reply(message, usage)
                    return
                changes["locale"] = mapping[value]
                index += 2
            elif token in {"log", "logkanal", "log_channel"}:
                if index + 1 >= len(tokens):
                    await self._reply(message, usage)
                    return
                value = tokens[index + 1]
                if value.lower() in {"kapat", "off", "0", "yok", "none"}:
                    changes["log_channel_id"] = 0
                else:
                    digits = value.strip("<#>")
                    if not digits.isdecimal():
                        await self._reply(message, usage)
                        return
                    if guild_channel(guild, int(digits)) is None:
                        await self._reply(message, i18n.t("log_channel_unknown", locale))
                        return
                    changes["log_channel_id"] = int(digits)
                index += 2
            elif token in {"kanal", "channel"}:
                if index + 2 >= len(tokens):
                    await self._reply(message, usage)
                    return
                digits = tokens[index + 1].strip("<#>")
                value = tokens[index + 2].lower()
                if not digits.isdecimal():
                    await self._reply(message, usage)
                    return
                cid = int(digits)
                current = SETTINGS.get(guild.id)
                disabled_ch = set(changes.get("disabled_channels", current.disabled_channels))
                if value in {"ac", "aç", "on", "1", "evet", "enable", "enabled"}:
                    disabled_ch.discard(cid)
                elif value in {"kapat", "off", "0", "hayir", "hayır", "disable", "disabled"}:
                    disabled_ch.add(cid)
                else:
                    await self._reply(message, usage)
                    return
                changes["disabled_channels"] = tuple(sorted(disabled_ch))
                index += 3
            elif token in {"sifirla", "sıfırla", "reset"}:
                changes.update(auto_thread=False, youtube_quality="sor",
                               reply_messages=True, locale="tr", disabled_platforms=(),
                               log_channel_id=0, disabled_channels=())
                index += 1
            elif token in {"platform", "platformlar"}:
                if index + 2 >= len(tokens):
                    await self._reply(message, usage)
                    return
                platform = tokens[index + 1].lower()
                value = tokens[index + 2].lower()
                current = SETTINGS.get(guild.id)
                disabled = set(changes.get("disabled_platforms", current.disabled_platforms))
                if value in {"ac", "aç", "on", "1", "evet", "enable", "enabled"}:
                    disabled.discard(platform)
                elif value in {"kapat", "off", "0", "hayir", "hayır", "disable", "disabled"}:
                    disabled.add(platform)
                else:
                    await self._reply(message, usage)
                    return
                changes["disabled_platforms"] = tuple(sorted(disabled))
                index += 3
            else:
                await self._reply(message, usage)
                return
        try:
            settings = SETTINGS.update(guild.id, **changes)
        except ValueError as exc:
            await self._reply(message, f"{exc}\n{usage}")
            return
        shown_locale = settings.locale if settings.locale in {"tr", "en"} else locale
        await self._reply(message, i18n.settings_message(settings, shown_locale, updated=bool(changes)))

    async def _reply_log_clear(self, message: discord.Message, argument: str = "") -> None:
        confirmed = "onay" in {token.lower() for token in argument.split()}
        if not confirmed:
            total = REQUESTS.count()
            hint = "/logtemizle onay:True" if hasattr(message, "interaction") else "!logtemizle onay"
            await self._reply(
                message,
                f"⚠️ Tüm işlem kayıtları silinecek ({total} satır).\n"
                f"Onaylamak için `{hint}` yazın.",
            )
            return
        removed = REQUESTS.clear()
        await self._reply(message, f"🧹 {removed} işlem kaydı silindi.")

    async def _reply_log_delete_user(self, message: discord.Message, argument: str) -> None:
        owner = message.author.id == getattr(self, "owner_id", 0)
        tokens = argument.split()
        confirmed = any(token.lower() in {"onay", "confirm"} for token in tokens)
        target = message.author
        target_name = getattr(target, "display_name", None) or getattr(target, "name", None) or str(target)
        if message.mentions:
            target = message.mentions[0]
            target_name = getattr(target, "display_name", None) or getattr(target, "name", None) or str(target)
        else:
            for token in tokens:
                if token.isdigit():
                    target = SimpleNamespace(id=int(token), display_name=token, name=token)
                    target_name = token
                    break
        is_other = getattr(target, "id", None) != message.author.id
        if is_other and not owner:
            await self._reply(message, "Başka bir kullanıcının kayıtlarını yalnızca bot sahibi silebilir.")
            return
        if not confirmed:
            count = REQUESTS.count(user_id=getattr(target, "id", 0))
            slash = hasattr(message, "interaction")
            prefix = "/logsil onay:True" if slash else "!logsil onay"
            hint = f"{prefix} kullanıcı:<id>" if is_other and slash else (
                "!logsil @kullanıcı onay" if is_other else prefix
            )
            await self._reply(
                message,
                f"⚠️ {target_name} için {count} kayıt silinecek.\nOnaylamak için `{hint}` yazın.",
            )
            return
        removed = REQUESTS.clear(user_id=getattr(target, "id", None))
        await self._reply(message, f"🧹 {target_name} için {removed} kayıt silindi.")

    async def _reply_adult_approve(self, message: discord.Message, argument: str = "") -> None:
        from .adult_override import approve
        from .links import parse_link

        link = parse_link(argument.strip()) if argument.strip() else None
        if link is None or link.platform != "reddit" or not link.post_id:
            await self._reply(message, "Kullanım: `!sahibionay <reddit gönderi linki>`")
            return
        from .adult_override import OverrideStoreError

        LOG.info("Owner approval requested for reddit post %s by %s", link.post_id, message.author.id)
        try:
            approve(link.post_id, owner_id=message.author.id, url=link.url)
        except (OSError, OverrideStoreError) as exc:
            LOG.error("Owner approval failed for %s: %s", link.post_id, exc)
            await self._reply(message, f"⚠️ Onay kaydedilemedi: {exc}")
            return
        await self._reply(message, f"✅ `{link.post_id}` için yaş kapısı sahip onayıyla geçildi. Linki tekrar gönderin.")

    async def _reply_errors(self, message: discord.Message, argument: str = "") -> None:
        hours = 24
        for token in argument.split():
            parsed = parse_range(token)
            if parsed is not None:
                hours = parsed
        await self._reply(message, REQUESTS.format_errors(hours)[:1900])

    async def _reply_health(self, message: discord.Message) -> None:
        if not _is_admin(message) and getattr(message.author, "id", None) != self.owner_id:
            await self._reply(message, "Bu komut için yönetici yetkisi gerekli.")
            return
        payload = self.health_payload()
        queue = payload.get("queue") or {}
        disk = payload.get("disk") or {}
        breakers = (payload.get("providers") or {}).get("open") or {}
        cache = payload.get("cache") or {}
        cards = payload.get("card_cache") or {}
        lines = [
            "🩺 Bot sağlık özeti",
            f"Durum: **{payload.get('status')}** | Uptime: {payload.get('uptime_seconds', 0)} sn | Guild: {payload.get('guilds', 0)} | Ping: {payload.get('latency_ms', 0)} ms",
            f"Kuyruk: aktif {queue.get('active', 0)}/{queue.get('capacity', 0)} | bekleyen {queue.get('waiting', 0)}",
            f"Disk: boş {_human_bytes(int((disk.get('free_mb') or 0) * 1024 * 1024))} / eşik {disk.get('min_free_mb', 0)} MB | ok={disk.get('ok')}",
            f"Medya cache: {cache.get('entries', 0)} kayıt, {_human_bytes(int(cache.get('bytes') or 0))}, hit={cache.get('hits', 0)} miss={cache.get('misses', 0)}",
            f"Kart cache: {cards.get('entries', 0)} kayıt, {_human_bytes(int(cards.get('bytes') or 0))}, hit={cards.get('hits', 0)} miss={cards.get('misses', 0)}",
        ]
        if breakers:
            items = ", ".join(f"{name} (~{sec}s)" for name, sec in list(breakers.items())[:8])
            lines.append(f"Açık circuit: {items}")
        else:
            lines.append("Açık circuit: yok")
        await self._reply(message, "\n".join(lines)[:1900])

    async def _reply_cache(self, message: discord.Message) -> None:
        def ttl_text(seconds: float) -> str:
            if seconds >= 3600:
                return f"{seconds / 3600:g} saat"
            return f"{seconds / 60:g} dk"

        media = MEDIA_CACHE.stats()
        hits = media.get("hits", 0)
        misses = media.get("misses", 0)
        stores = media.get("stores", 0)
        lookups = hits + misses
        hit_rate = (f"{(hits / lookups) * 100:.0f}%" if lookups else "—")
        lines = [
            "📦 Önbellek durumu",
            f"Genel medya: {'açık' if media['enabled'] else 'kapalı'} · "
            f"{media['entries']} kayıt · {media['files']} dosya · {_human_bytes(media['bytes'])} "
            f"(sınır {_human_bytes(media['max_bytes'])}, TTL {ttl_text(media['ttl'])})",
            f"İsabet/kaçırma: {hits}/{misses} (oran {hit_rate}) · kayıt ekleme: {stores}",
        ]
        if media["stale"]:
            lines.append(f"♻️ Temizlenmeyi bekleyen eski kayıt: {media['stale']}")
        cards = CARD_CACHE.stats()
        if cards["enabled"]:
            card_lookups = cards.get("hits", 0) + cards.get("misses", 0)
            card_rate = (f"{(cards.get('hits', 0) / card_lookups) * 100:.0f}%"
                         if card_lookups else "—")
            lines.append(
                f"X/Reddit kart: {cards['entries']} kayıt · {cards['files']} dosya · "
                f"{_human_bytes(cards['bytes'])} (sınır {_human_bytes(cards['max_bytes'])}, "
                f"TTL {ttl_text(cards['ttl'])}) · isabet {card_rate}"
            )
        highlight = HIGHLIGHTS.cache.stats() if HIGHLIGHTS.cache else None
        if highlight is not None:
            lines.append(
                f"Highlight: {highlight['entries']} kayıt · {highlight['files']} dosya · "
                f"{_human_bytes(highlight['bytes'])} (sınır {_human_bytes(highlight['max_bytes'])}, "
                f"TTL {ttl_text(highlight['ttl'])})"
            )
            if highlight["stale"]:
                lines.append(f"♻️ Eski highlight kaydı: {highlight['stale']}")
        lines.append("")
        lines.append("Temizlemek için (sahip): `!cachetemizle`")
        await self._reply(message, "\n".join(lines)[:1900])

    async def _reply_cache_clear(self, message: discord.Message, argument: str = "") -> None:
        target = (argument or "").strip().lower()
        media = cards = highlight = 0
        if target in {"", "all", "hepsi", "tum", "tümü"}:
            media = MEDIA_CACHE.clear() if MEDIA_CACHE.enabled else 0
            cards = CARD_CACHE.clear() if CARD_CACHE.enabled else 0
            highlight = HIGHLIGHTS.cache.clear() if HIGHLIGHTS.cache else 0
        elif target in {"media", "genel"}:
            media = MEDIA_CACHE.clear() if MEDIA_CACHE.enabled else 0
        elif target in {"cards", "kart", "kartlar"}:
            cards = CARD_CACHE.clear() if CARD_CACHE.enabled else 0
        elif target in {"highlight", "highlights"}:
            highlight = HIGHLIGHTS.cache.clear() if HIGHLIGHTS.cache else 0
        else:
            await self._reply(message, "Kullanım: !cachetemizle [media|cards|highlight|all]")
            return
        await self._reply(
            message,
            f"🧹 Önbellek temizlendi · genel medya: {media} kayıt · "
            f"X/Reddit kart: {cards} kayıt · highlight: {highlight} kayıt",
        )

    async def _reply_user_info(self, message: discord.Message, argument: str = "") -> None:
        hours = 24
        id_token = ""
        for token in argument.split():
            if token.startswith("<@") or token.startswith("<@!") or token.isdigit():
                id_token = token
                continue
            parsed = parse_range(token)
            if parsed is not None:
                hours = parsed
        target = message.author
        target_name = getattr(target, "display_name", None) or getattr(target, "name", None) or str(target)
        if message.mentions:
            target = message.mentions[0]
            target_name = getattr(target, "display_name", None) or getattr(target, "name", None) or str(target)
        elif id_token.isdigit():
            target_id = int(id_token)
            target = SimpleNamespace(id=target_id, display_name=str(target_id), name=str(target_id))
            target_name = str(target_id)
        if getattr(target, "id", None) != message.author.id and message.author.id != getattr(self, "owner_id", 0):
            await self._reply(message, "Başka bir kullanıcının istatistiğini yalnızca bot sahibi görebilir.")
            return
        text = REQUESTS.format_user(getattr(target, "id", 0), hours, display_name=target_name)
        await self._reply(message, text[:1900])

