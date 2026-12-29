"""Regressions found while auditing the project."""

import asyncio
import http.client
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from media_bot.bot_commands_mixin import AdminCommandsMixin
from media_bot.bot_orchestration_mixin import OrchestrationMixin
from media_bot.health import start_health_server
from media_bot.links import PostLink, find_links, parse_link
from media_bot.media_cache import MediaCache, wait_shared
from media_bot.reddit_fallback import resolve_bare_link
from media_bot.request_log import RequestLog
from media_bot.youtube import fetch_playlist_links, fetch_youtube_transcript

ROOT = Path(__file__).resolve().parent.parent


class SharedDownloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_waiter_does_not_cancel_the_others(self):
        cache = MediaCache()
        _, future = await cache.singleflight_start("k")
        first = asyncio.create_task(wait_shared(future))
        second = asyncio.create_task(wait_shared(future))
        await asyncio.sleep(0)
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)
        self.assertFalse(future.cancelled())
        await cache.singleflight_finish("k", "provider")
        await second

    async def test_wait_ends_when_the_download_fails_or_never_reports(self):
        cache = MediaCache()
        _, future = await cache.singleflight_start("k")
        await wait_shared(future, timeout=0.01)
        await cache.singleflight_finish("k", None, RuntimeError("boom"))
        await wait_shared(future)

    async def test_cancelling_a_youtube_lookup_is_not_swallowed(self):
        url = "https://www.youtube.com/playlist?list=PL1"
        for lookup in (fetch_playlist_links, fetch_youtube_transcript):
            started = asyncio.Event()

            async def communicate(started=started):
                if not started.is_set():
                    started.set()
                    await asyncio.sleep(60)
                return b"", b""

            proc = SimpleNamespace(returncode=None, kill=MagicMock(), communicate=communicate)
            with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=proc)):
                task = asyncio.create_task(lookup(url))
                await started.wait()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            proc.kill.assert_called_once()


class LogChannelTests(unittest.IsolatedAsyncioTestCase):
    async def test_log_entry_never_reaches_another_server(self):
        foreign = SimpleNamespace(send=AsyncMock())
        own = SimpleNamespace(send=AsyncMock())
        bot = SimpleNamespace(get_channel=lambda _id: foreign)
        guild = SimpleNamespace(get_channel=lambda cid: own if cid == 1 else None)
        message = SimpleNamespace(guild=guild, author=None, channel=None)
        link = PostLink("x", "https://x.com/i/status/1", "1")
        for channel_id in (1, 2):
            await OrchestrationMixin._send_log_entry(
                bot, channel_id, message, link, "success", "", 1, 1, 1)
        own.send.assert_awaited_once()
        foreign.send.assert_not_awaited()

    async def test_setting_rejects_a_channel_of_another_server(self):
        bot = SimpleNamespace(_reply=AsyncMock(), _can_manage_guild=lambda _author: True)
        message = SimpleNamespace(guild=SimpleNamespace(id=1, get_channel=lambda _id: None), author=None)
        with patch("media_bot.bot_commands_mixin.SETTINGS.update") as update:
            await AdminCommandsMixin._reply_settings(bot, message, "log 123456")
        update.assert_not_called()
        bot._reply.assert_awaited_once()


class PrivacyTests(unittest.TestCase):
    def test_url_is_not_written_to_the_log_when_storage_is_off(self):
        entry = dict(guild_id=1, guild_name="g", channel_id=1, user_id=1, user_name="u",
                     platform="x", url="https://x.com/secret", outcome="success")
        with tempfile.TemporaryDirectory() as tmp:
            log = RequestLog()
            for store, expected in ((False, False), (True, True)):
                log.configure(Path(tmp) / "r.sqlite3", store_url=store)
                with self.assertLogs("media_bot.request_log", "INFO") as captured:
                    log.record(**entry)
                self.assertEqual("secret" in captured.output[0], expected)

    def test_example_config_names_no_owner(self):
        text = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertRegex(text, re.compile(r"^STATS_OWNER_ID=$", re.MULTILINE))

    def test_dashboard_refuses_foreign_host_names(self):
        server = start_health_server("127.0.0.1", 0, dict) or self._server()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        for host, status in (("127.0.0.1:8080", 200), ("localhost", 200), ("[::1]:80", 200),
                             ("evil.example", 403), ("127.0.0.1.evil.example:80", 403)):
            connection = http.client.HTTPConnection(*server.server_address, timeout=5)
            connection.request("GET", "/healthz", headers={"Host": host})
            self.assertEqual(connection.getresponse().status, status, host)
            connection.close()

    def _server(self):
        import threading

        from media_bot.health import HealthServer
        server = HealthServer(("127.0.0.1", 0), dict)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server


class LinkTests(unittest.IsolatedAsyncioTestCase):
    def test_spoiler_keeps_the_shorts_flag(self):
        link = find_links("||https://www.youtube.com/shorts/abcdefghijk||")[0]
        self.assertTrue(link.spoiler)
        self.assertEqual(link.is_short, find_links("https://www.youtube.com/shorts/abcdefghijk")[0].is_short)
        self.assertTrue(link.is_short)

    async def test_bare_reddit_links_find_their_community(self):
        def answer(request):
            if "arctic" in request.url.host:
                return httpx.Response(archive_status, json={"data": [{"id": "1xuc834", "subreddit": "python"}]})
            return httpx.Response(200, json={"data": {
                "originalUrl": f"https://www.reddit.com/r/opencode/comments/{returned_id}"}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            for url in ("https://redd.it/1xuc834", "https://www.reddit.com/gallery/1xuc834",
                        "https://www.reddit.com/comments/1xuc834/"):
                archive_status, returned_id = 200, "1xuc834"
                found = await resolve_bare_link(client, parse_link(url))
                self.assertIn("/r/python/", found.url)
                archive_status = 500
                found = await resolve_bare_link(client, parse_link(url))
                self.assertIn("/r/opencode/", found.url)
                # A different post must never stand in for the requested one.
                returned_id = "other1"
                self.assertIsNone(await resolve_bare_link(client, parse_link(url)))


if __name__ == "__main__":
    unittest.main()
