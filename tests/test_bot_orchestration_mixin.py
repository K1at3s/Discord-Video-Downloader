import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from media_bot.bot_orchestration_mixin import OrchestrationMixin
from media_bot.links import PostLink


class FakeBot(OrchestrationMixin):
    def __init__(self):
        self.channel_ids = set()
        self.max_links = 5
        self.owner_id = 1
        self.command_cooldowns = SimpleNamespace(allow=lambda _uid: True)
        self.job_slots = SimpleNamespace(slot=self._slot)
        self._reply = AsyncMock(return_value=SimpleNamespace(edit=AsyncMock(), delete=AsyncMock()))
        self._reply_metrics = AsyncMock()
        self._reply_request_stats = AsyncMock()
        self._reply_log_clear = AsyncMock()
        self._reply_log_delete_user = AsyncMock()
        self._reply_errors = AsyncMock()
        self._reply_cache = AsyncMock()
        self._reply_cache_clear = AsyncMock()
        self._reply_user_info = AsyncMock()
        self._reply_maintenance = AsyncMock()
        self._reply_settings = AsyncMock()
        self._handle_link = AsyncMock(return_value=("success", []))
        self._fit_attachments = AsyncMock(return_value=[])

    def _slot(self, _uid, on_wait):
        class CM:
            async def __aenter__(self_inner):
                return self_inner
            async def __aexit__(self_inner, *_a):
                return False
        return CM()


def make_message(content="!yardim", author_id=2, guild_id=10, channel_id=20):
    msg = SimpleNamespace()
    msg.author = SimpleNamespace(bot=False, id=author_id, name="u")
    msg.guild = SimpleNamespace(id=guild_id, name="g")
    msg.channel = SimpleNamespace(id=channel_id, send=AsyncMock())
    msg.content = content
    msg.reply = AsyncMock(return_value=SimpleNamespace(edit=AsyncMock(), delete=AsyncMock()))
    return msg


class OrchestrationMixinTests(unittest.IsolatedAsyncioTestCase):
    async def test_commands_dispatch(self):
        bot = FakeBot()
        msg = make_message("!yardim")
        with patch("media_bot.bot_orchestration_mixin.i18n.help_text", return_value="help"), \
             patch("media_bot.bot_orchestration_mixin.i18n.locale_for_message", return_value="tr"):
            await bot.on_message(msg)
        bot._reply.assert_awaited()

        for cmd, attr in [("!metrics", "_reply_metrics"), ("!stats", "_reply_request_stats"), ("!logtemizle", "_reply_log_clear"), ("!logsil", "_reply_log_delete_user"), ("!hatalar", "_reply_errors"), ("!cache", "_reply_cache"), ("!cachetemizle", "_reply_cache_clear"), ("!info", "_reply_user_info"), ("!bakim", "_reply_maintenance"), ("!ayar", "_reply_settings")]:
            bot = FakeBot()
            bot.owner_id = 1
            msg = make_message(cmd, author_id=1)
            with patch("media_bot.bot_orchestration_mixin.i18n.locale_for_message", return_value="tr"):
                await bot.on_message(msg)
            getattr(bot, attr).assert_awaited()

    async def test_owner_only_commands_block_non_owner(self):
        bot = FakeBot()
        msg = make_message("!stats", author_id=2)
        with patch("media_bot.bot_orchestration_mixin.i18n.locale_for_message", return_value="tr"):
            await bot.on_message(msg)
        bot._reply.assert_awaited()
        self.assertIn("sahibine", bot._reply.await_args.args[1].lower())

    async def test_reply_helpers(self):
        bot = FakeBot()
        # bind real methods
        bot._reply = OrchestrationMixin._reply.__get__(bot, FakeBot)
        bot._reply_once = OrchestrationMixin._reply_once.__get__(bot, FakeBot)
        msg = make_message("hi")
        msg.reply = AsyncMock(return_value=SimpleNamespace())
        with patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=SimpleNamespace(reply_messages=True)):
            res = await bot._reply(msg, "hello")
        self.assertIsNotNone(res)
        msg.reply.assert_awaited()

        # upload too large then fit
        msg2 = make_message("hi")
        msg2.reply = AsyncMock(side_effect=[discord.HTTPException(SimpleNamespace(status=413, reason="Payload Too Large"), "too large"), SimpleNamespace()])
        bot._fit_attachments = AsyncMock(return_value=[Path("a")])
        with patch("media_bot.bot_orchestration_mixin._upload_too_large", return_value=True), \
             patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=SimpleNamespace(reply_messages=True)), \
             patch("discord.File", return_value=MagicMock(close=MagicMock())):
            res = await bot._reply(msg2, "hello", files=[Path("a")])
        self.assertIsNotNone(res)

    async def test_attach_cancel_view(self):
        bot = FakeBot()
        bot._attach_cancel_view = OrchestrationMixin._attach_cancel_view.__get__(bot, FakeBot)
        msg = make_message("hi")
        status = SimpleNamespace(edit=AsyncMock())
        view = await bot._attach_cancel_view(status, msg, "tr")
        self.assertIsNotNone(view)
        status.edit.assert_awaited()

    async def test_on_message_link_flow_and_guards(self):
        bot = FakeBot()
        msg = make_message("https://x.com/u/status/1", author_id=2)
        link = PostLink("x", "https://x.com/i/status/1", "1")

        class SlotCM:
            async def __aenter__(self): 
                await on_wait_holder["fn"]()
                return self
            async def __aexit__(self, *_a): return False
        on_wait_holder = {"fn": None}
        def slot(_uid, on_wait):
            on_wait_holder["fn"] = on_wait
            return SlotCM()
        bot.job_slots.slot = slot
        bot._handle_link = AsyncMock(return_value=("success", []))

        settings = SimpleNamespace(platform_enabled=lambda p: True, reply_messages=True)
        with patch("media_bot.bot.find_links", return_value=[link]), \
             patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), \
             patch("media_bot.bot.i18n.t", side_effect=lambda k, *a, **kw: k), \
             patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=settings), \
             patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), \
             patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
            await bot.on_message(msg)
        bot._handle_link.assert_awaited()

        # disabled platform
        bot2 = FakeBot()
        bot2.job_slots.slot = slot
        msg2 = make_message("https://x.com/u/status/1", author_id=2)
        settings2 = SimpleNamespace(platform_enabled=lambda p: False, reply_messages=True)
        with patch("media_bot.bot.find_links", return_value=[link]), \
             patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), \
             patch("media_bot.bot.i18n.t", side_effect=lambda k, *a, **kw: k), \
             patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=settings2), \
             patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), \
             patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
            await bot2.on_message(msg2)
        bot2._handle_link.assert_not_awaited()

    async def test_quota_and_failure_paths(self):
        link = PostLink("x", "https://x.com/i/status/1", "1")
        settings = SimpleNamespace(platform_enabled=lambda p: True, reply_messages=True)

        def slot(_uid, on_wait):
            class CM:
                async def __aenter__(self): return self
                async def __aexit__(self, *_a): return False
            return CM()

        # user quota denied
        bot = FakeBot()
        bot.job_slots.slot = slot
        bot.user_quota = SimpleNamespace(aclaim=AsyncMock(return_value=SimpleNamespace(allowed=False)))
        msg = make_message("https://x.com/u/status/1", author_id=2)
        with patch("media_bot.bot.find_links", return_value=[link]), patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), patch("media_bot.bot.i18n.t", side_effect=lambda k,*a,**kw:k), patch("media_bot.bot.i18n.quota_message", return_value="quota"), patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=settings), patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
            await bot.on_message(msg)
        bot._handle_link.assert_not_awaited()

        # guild quota denied
        bot = FakeBot()
        bot.job_slots.slot = slot
        bot.guild_quota = SimpleNamespace(aclaim=AsyncMock(return_value=SimpleNamespace(allowed=False)))
        msg = make_message("https://x.com/u/status/1", author_id=2)
        with patch("media_bot.bot.find_links", return_value=[link]), patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), patch("media_bot.bot.i18n.t", side_effect=lambda k,*a,**kw:k), patch("media_bot.bot.i18n.quota_message", return_value="gquota"), patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=settings), patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
            await bot.on_message(msg)
        bot._handle_link.assert_not_awaited()

        # maintenance blocks non-owner
        bot = FakeBot()
        bot.job_slots.slot = slot
        msg = make_message("https://x.com/u/status/1", author_id=2)
        with patch("media_bot.bot.find_links", return_value=[link]), patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), patch("media_bot.bot.i18n.t", side_effect=lambda k,*a,**kw:k), patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=settings), patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=True, message="bakim")):
            await bot.on_message(msg)
        bot._reply.assert_awaited()

        # failure handling: only unhandled exception gets retry hint (handlers already reply on normal failures)
        cases = [
            (discord.Forbidden(SimpleNamespace(status=403, reason="f"), "f"), "forbidden", False),
            (discord.HTTPException(SimpleNamespace(status=413, reason="big"), "big"), "http:413", False),
            (RuntimeError("boom"), "exception", True),
        ]
        for exc, expected, expect_retry in cases:
            bot = FakeBot()
            bot.job_slots.slot = slot
            bot._handle_link = AsyncMock(side_effect=exc)
            msg = make_message("https://x.com/u/status/1", author_id=2)
            with patch("media_bot.bot.find_links", return_value=[link]), patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), patch("media_bot.bot.i18n.t", side_effect=lambda k,*a,**kw:k), patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=settings), patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")), patch("media_bot.bot_orchestration_mixin.RetryView", return_value=SimpleNamespace()):
                await bot.on_message(msg)
            if expect_retry:
                self.assertTrue(bot._reply.await_count >= 1)
            else:
                # no duplicate retry hint; handler/orchestration already handled silently
                retry_calls = [c for c in bot._reply.await_args_list if c.args and c.args[1] == "retry_hint"]
                self.assertEqual(retry_calls, [])



    async def test_parallel_links_and_reply_once(self):
        bot = FakeBot()
        bot._reply = OrchestrationMixin._reply.__get__(bot, FakeBot)
        bot._reply_once = OrchestrationMixin._reply_once.__get__(bot, FakeBot)
        msg = make_message("hi")
        msg.guild = None
        msg.channel = SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace()))
        with patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=SimpleNamespace(reply_messages=False)):
            await bot._reply_once(msg, "x", as_reply=False)
        msg.channel.send.assert_awaited()

        # parallel links
        bot2 = FakeBot()
        link = PostLink("x", "https://x.com/i/status/1", "1")
        def slot(_uid, on_wait):
            class CM:
                async def __aenter__(self): return self
                async def __aexit__(self, *_a): return False
            return CM()
        bot2.job_slots.slot = slot
        bot2._handle_link = AsyncMock(return_value=("success", []))
        msg2 = make_message("https://x.com/u/status/1 https://x.com/u/status/2", author_id=2)
        with patch("media_bot.bot.find_links", return_value=[link, link]), patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), patch("media_bot.bot.i18n.t", side_effect=lambda k,*a,**kw:k), patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=SimpleNamespace(platform_enabled=lambda p: True, reply_messages=True)), patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
            await bot2.on_message(msg2)
        self.assertEqual(bot2._handle_link.await_count, 2)

    async def test_orchestration_edge_branches(self):
        bot = FakeBot()
        bot._reply = AsyncMock(return_value=SimpleNamespace(edit=AsyncMock(), delete=AsyncMock()))
        # cooldown deny
        bot.command_cooldowns = SimpleNamespace(allow=lambda _uid: False)
        msg = make_message("!yardim", author_id=2)
        with patch("media_bot.bot_orchestration_mixin.i18n.locale_for_message", return_value="tr"):
            await bot.on_message(msg)
        bot._reply.assert_not_awaited()

        # owner-only commands for non-owner
        for cmd in ["!logtemizle", "!hatalar", "!cachetemizle", "!bakim"]:
            bot = FakeBot()
            bot.owner_id = 1
            msg = make_message(cmd, author_id=2)
            with patch("media_bot.bot_orchestration_mixin.i18n.locale_for_message", return_value="tr"):
                await bot.on_message(msg)
            self.assertIn("sahibine", bot._reply.await_args.args[1].lower())

        # no links -> return
        bot = FakeBot()
        msg = make_message("hello there")
        with patch("media_bot.bot.find_links", return_value=[]), \
             patch("media_bot.bot.i18n.locale_for_message", return_value="tr"):
            await bot.on_message(msg)
        bot._reply.assert_not_awaited()

    async def test_process_link_branches(self):
        link = PostLink("x", "https://x.com/i/status/1", "1")

        def base_bot():
            bot = FakeBot()
            bot._reply = AsyncMock(return_value=SimpleNamespace(edit=AsyncMock(), delete=AsyncMock(), request_id=None))
            return bot

        # user quota exception -> logged, continues
        bot = base_bot()
        bot.user_quota = SimpleNamespace(aclaim=AsyncMock(side_effect=RuntimeError("boom")))
        bot._handle_link = AsyncMock(return_value=("success", []))
        msg = make_message("https://x.com/u/status/1", author_id=2)
        with patch("media_bot.bot.find_links", return_value=[link]), \
             patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), \
             patch("media_bot.bot.i18n.t", side_effect=lambda k, *a, **kw: k), \
             patch("media_bot.bot.i18n.quota_message", return_value="q"), \
             patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=SimpleNamespace(platform_enabled=lambda p: True, reply_messages=True)), \
             patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), \
             patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
            await bot.on_message(msg)
        bot._handle_link.assert_awaited()

        # guild quota exception
        bot = base_bot()
        bot.guild_quota = SimpleNamespace(aclaim=AsyncMock(side_effect=RuntimeError("boom")))
        bot._handle_link = AsyncMock(return_value=("success", []))
        msg = make_message("https://x.com/u/status/1", author_id=2)
        with patch("media_bot.bot.find_links", return_value=[link]), \
             patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), \
             patch("media_bot.bot.i18n.t", side_effect=lambda k, *a, **kw: k), \
             patch("media_bot.bot.i18n.quota_message", return_value="q"), \
             patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=SimpleNamespace(platform_enabled=lambda p: True, reply_messages=True)), \
             patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), \
             patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
            await bot.on_message(msg)
        bot._handle_link.assert_awaited()

        # result tuple variants
        for result in [("success", [Path("a")], 123), ("success", [Path("a")], SimpleNamespace(request_id=None), 456), ("pending", []), "skipped", None, 42]:
            bot = base_bot()
            bot._handle_link = AsyncMock(return_value=result)
            msg = make_message("https://x.com/u/status/1", author_id=2)
            with patch("media_bot.bot.find_links", return_value=[link]), \
                 patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), \
                 patch("media_bot.bot.i18n.t", side_effect=lambda k, *a, **kw: k), \
                 patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=SimpleNamespace(platform_enabled=lambda p: True, reply_messages=True)), \
                 patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), \
                 patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
                await bot.on_message(msg)

        # CancelledError
        bot = base_bot()
        bot._handle_link = AsyncMock(side_effect=asyncio.CancelledError())
        msg = make_message("https://x.com/u/status/1", author_id=2)
        with patch("media_bot.bot.find_links", return_value=[link]), \
             patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), \
             patch("media_bot.bot.i18n.t", side_effect=lambda k, *a, **kw: k), \
             patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=SimpleNamespace(platform_enabled=lambda p: True, reply_messages=True)), \
             patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), \
             patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
            with self.assertRaises(asyncio.CancelledError):
                await bot.on_message(msg)

    async def test_more_orchestration_branches(self):
        link = PostLink("x", "https://x.com/i/status/1", "1")

        # generic HTTPException (not too large)
        bot = FakeBot()
        resp = SimpleNamespace(status=500, reason="err")
        bot._handle_link = AsyncMock(side_effect=discord.HTTPException(resp, "server error"))
        msg = make_message("https://x.com/u/status/1", author_id=2)
        with patch("media_bot.bot.find_links", return_value=[link]), \
             patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), \
             patch("media_bot.bot.i18n.t", side_effect=lambda k, *a, **kw: k), \
             patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=SimpleNamespace(platform_enabled=lambda p: True, reply_messages=True)), \
             patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), \
             patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
            await bot.on_message(msg)

        # retry reply raises HTTPException -> swallowed
        bot = FakeBot()
        bot._reply = AsyncMock(side_effect=[SimpleNamespace(edit=AsyncMock(), delete=AsyncMock()), discord.HTTPException(SimpleNamespace(status=500, reason="x"), "x"), SimpleNamespace(edit=AsyncMock(), delete=AsyncMock())])
        bot._handle_link = AsyncMock(return_value=("failure", []))
        msg = make_message("https://x.com/u/status/1", author_id=2)
        with patch("media_bot.bot.find_links", return_value=[link]), \
             patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), \
             patch("media_bot.bot.i18n.t", side_effect=lambda k, *a, **kw: k), \
             patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=SimpleNamespace(platform_enabled=lambda p: True, reply_messages=True)), \
             patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), \
             patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
            await bot.on_message(msg)

        # attach_cancel_view: status_message None
        bot = FakeBot()
        res = await OrchestrationMixin._attach_cancel_view(bot, None, make_message(), "tr")
        self.assertIsNone(res)

        # attach_cancel_view: edit raises
        status = SimpleNamespace(edit=AsyncMock(side_effect=discord.HTTPException(SimpleNamespace(status=500, reason="x"), "x")))
        res = await OrchestrationMixin._attach_cancel_view(bot, status, make_message(), "tr")
        self.assertIsNone(res)

        # _reply_once: settings.get raises, falls back to True
        bot = FakeBot()
        bot._reply_once = OrchestrationMixin._reply_once.__get__(bot, FakeBot)
        msg = make_message()
        with patch("media_bot.bot_orchestration_mixin.SETTINGS.get", side_effect=RuntimeError("boom")):
            await bot._reply_once(msg, "hi")
        msg.reply.assert_awaited()

        # _reply_once: send is None -> fallback to reply
        bot = FakeBot()
        bot._reply_once = OrchestrationMixin._reply_once.__get__(bot, FakeBot)
        msg = make_message()
        msg.guild = None
        msg.channel = SimpleNamespace(send=None)
        await bot._reply_once(msg, "hi", as_reply=False)
        msg.reply.assert_awaited()

        # _reply shrunk empty -> raise
        bot = FakeBot()
        bot._reply = OrchestrationMixin._reply.__get__(bot, FakeBot)
        bot._reply_once = AsyncMock(side_effect=discord.HTTPException(SimpleNamespace(status=413, reason="too large"), "too large"))
        bot._fit_attachments = AsyncMock(return_value=[])
        msg = make_message()
        with self.assertRaises(discord.HTTPException):
            await bot._reply(msg, "x", files=[Path("a")])

        # parallel links: status edit/delete exceptions swallowed
        bot = FakeBot()
        status = SimpleNamespace(edit=AsyncMock(side_effect=discord.HTTPException(SimpleNamespace(status=500, reason="x"), "x")), delete=AsyncMock(side_effect=discord.HTTPException(SimpleNamespace(status=500, reason="x"), "x")))
        bot._reply = AsyncMock(return_value=status)
        bot._handle_link = AsyncMock(return_value=("success", []))
        msg = make_message("https://x.com/u/status/1 https://x.com/u/status/2", author_id=2)
        with patch("media_bot.bot.find_links", return_value=[link, link]), \
             patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), \
             patch("media_bot.bot.i18n.t", side_effect=lambda k, *a, **kw: k), \
             patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=SimpleNamespace(platform_enabled=lambda p: True, reply_messages=True)), \
             patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), \
             patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
            await bot.on_message(msg)

    async def test_orchestration_remaining_branches(self):
        bot = FakeBot()
        # 28: channel not in channel_ids
        bot.channel_ids = {999}
        msg = make_message("hello")
        with patch("media_bot.bot.find_links", return_value=[]):
            await bot.on_message(msg)
        bot._reply.assert_not_awaited()

        # 100: auto_thread
        bot = FakeBot()
        bot._auto_thread_message = AsyncMock(side_effect=lambda m, _links: m)
        link = PostLink("x", "https://x.com/i/status/1", "1")
        msg = make_message("https://x.com/u/status/1", author_id=2)
        with patch("media_bot.bot.find_links", return_value=[link]), \
             patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), \
             patch("media_bot.bot.i18n.t", side_effect=lambda k, *a, **kw: k), \
             patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=SimpleNamespace(platform_enabled=lambda p: True, reply_messages=True)), \
             patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), \
             patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
            await bot.on_message(msg)
        bot._auto_thread_message.assert_awaited()

        # 112-114, 121-122, 126-127: on_wait/status edit/reply exceptions
        bot = FakeBot()
        status = SimpleNamespace(edit=AsyncMock(side_effect=discord.HTTPException(SimpleNamespace(status=500, reason="x"), "x")), delete=AsyncMock())
        bot._reply = AsyncMock(side_effect=[status, discord.HTTPException(SimpleNamespace(status=500, reason="x"), "x")])
        def slot(_uid, on_wait):
            class CM:
                async def __aenter__(self_inner):
                    await on_wait()
                    return self_inner
                async def __aexit__(self_inner, *_a):
                    return False
            return CM()
        bot.job_slots.slot = slot
        bot._handle_link = AsyncMock(return_value=("success", []))
        msg = make_message("https://x.com/u/status/1", author_id=2)
        with patch("media_bot.bot.find_links", return_value=[link]), \
             patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), \
             patch("media_bot.bot.i18n.t", side_effect=lambda k, *a, **kw: k), \
             patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=SimpleNamespace(platform_enabled=lambda p: True, reply_messages=True)), \
             patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), \
             patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
            await bot.on_message(msg)

    async def test_orchestration_remaining_branches2(self):
        link = PostLink("x", "https://x.com/i/status/1", "1")
        # 123->128: status_notice exists but no edit attr
        bot = FakeBot()
        status = SimpleNamespace(delete=AsyncMock())  # no edit
        bot._reply = AsyncMock(return_value=status)
        bot._handle_link = AsyncMock(return_value=("success", []))
        msg = make_message("https://x.com/u/status/1", author_id=2)
        with patch("media_bot.bot.find_links", return_value=[link]), \
             patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), \
             patch("media_bot.bot.i18n.t", side_effect=lambda k, *a, **kw: k), \
             patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=SimpleNamespace(platform_enabled=lambda p: True, reply_messages=True)), \
             patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), \
             patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
            await bot.on_message(msg)

        # 289->296: parallel edit success
        bot = FakeBot()
        status = SimpleNamespace(edit=AsyncMock(), delete=AsyncMock())
        bot._reply = AsyncMock(return_value=status)
        bot._handle_link = AsyncMock(return_value=("success", []))
        msg = make_message("https://x.com/u/status/1 https://x.com/u/status/2", author_id=2)
        with patch("media_bot.bot.find_links", return_value=[link, link]), \
             patch("media_bot.bot.i18n.locale_for_message", return_value="tr"), \
             patch("media_bot.bot.i18n.t", side_effect=lambda k, *a, **kw: k), \
             patch("media_bot.bot_orchestration_mixin.SETTINGS.get", return_value=SimpleNamespace(platform_enabled=lambda p: True, reply_messages=True)), \
             patch("media_bot.bot_orchestration_mixin.REQUESTS.record", return_value=1), \
             patch("media_bot.bot_orchestration_mixin.MAINTENANCE", SimpleNamespace(active=False, message="m")):
            await bot.on_message(msg)
        status.edit.assert_awaited()
