import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import yt_dlp

from media_bot import reddit_block, trace
from media_bot.bot_orchestration_mixin import OrchestrationMixin
from media_bot.circuit_breaker import provider_fault
from media_bot.download import DownloadError, download_media
from media_bot.http import error_text, shared_client
from media_bot.links import PostLink
from media_bot.request_gate import run_link
from media_bot.request_log import RequestLog

LINK = PostLink("tiktok", "https://www.tiktok.com/@a/video/1", "1")


class TraceTests(unittest.IsolatedAsyncioTestCase):
    def test_nothing_happens_without_a_request(self):
        with trace.stage("upload"):
            trace.fail("x")
            trace.attempt_failed("yt-dlp", "error", "boom")
        self.assertEqual(trace.described("failure", "kept"), "kept")
        self.assertEqual(trace.current_stages(), {})

    def test_overlapping_stages_never_exceed_the_real_time(self):
        clock = iter([0.0, 2.0, 5.0, 9.0, 9.0])
        with patch("media_bot.trace.time.monotonic", lambda: next(clock)), trace.tracing() as current:
            with trace.stage("download"):  # 0-9
                with trace.stage("upload"):  # 2-5
                    pass
            stages = current.stages()
        self.assertEqual(stages, {"download": 6000, "upload": 3000})

    async def test_parallel_requests_do_not_mix(self):
        @trace.traced
        async def request(reason):
            trace.fail(reason)
            await asyncio.sleep(0)
            return trace.described("failure")

        self.assertEqual(await asyncio.gather(request("a"), request("b")), ["a", "b"])

    def test_attempt_reasons(self):
        for outcome, error, expected in (
            ("error", "Client error '403 Forbidden' for url", "engellendi"),
            ("error", "HTTP Error 403: Blocked", "engellendi"),
            ("fault", httpx.ConnectTimeout(""), "zaman aşımı"),
            ("fault", "ConnectError: All connection attempts failed", "bağlantı koptu"),
            ("error", "Requested post not available", "bulunamadı"),
            ("no_media", "", "medya yok"),
            ("bot_check", "sign in", "bot doğrulaması"),
            ("error", "", "hata"),
        ):
            self.assertEqual(trace.describe_attempt(outcome, error), expected, error)

    async def test_failed_download_names_every_provider(self):
        async def execute(name, *_args):
            return (1, "Client error '403 Forbidden'") if name == "a" else (1, "no usable media")

        with tempfile.TemporaryDirectory() as tmp, \
             patch("media_bot.download.provider_order", return_value=("a", "b")), \
             patch("media_bot.download._execute_provider", side_effect=execute), \
             patch("media_bot.download.METRICS.record"), \
             trace.tracing() as current:
            with self.assertRaises(DownloadError):
                await download_media(LINK, Path(tmp), 1000)
            trace.fail("medya alınamadı")
            self.assertEqual(set(current.detail("failure").split(" · ")[1].split(", ")),
                             {"a: engellendi", "b: medya yok"})
        self.assertIn("download", current.stages())

    async def test_reason_and_stages_reach_the_log(self):
        class Bot:
            owner_id = 1

            async def _handle_link(self, message, link):
                with trace.stage("lookup"):
                    await asyncio.sleep(0.01)
                trace.fail("kota doldu")
                return "failure", []

        with tempfile.TemporaryDirectory() as tmp:
            log = RequestLog(Path(tmp) / "log.sqlite3")
            message = SimpleNamespace(author=SimpleNamespace(id=1, name="u"), guild=None, channel=None)
            with patch("media_bot.request_gate.REQUESTS", log):
                await run_link(Bot(), message, LINK, "tr")
            row = log.export_rows()[0]
            self.assertEqual((row["outcome"], row["detail"]), ("failure", "kota doldu"))
            self.assertIn('"lookup"', row["stages"])
            self.assertIn("kota doldu", log.format_errors())

    async def test_log_entry_shows_reason_and_time(self):
        channel = SimpleNamespace(send=AsyncMock())
        message = SimpleNamespace(guild=None, author=None, channel=SimpleNamespace(id=5))
        with patch("media_bot.bot_orchestration_mixin.guild_channel", return_value=channel):
            await OrchestrationMixin._send_log_entry(
                None, 5, message, LINK, "failure", "medya yok", 9000, 0, 0,
                stages={"download": 6000, "upload": 3000})
        fields = {field.name: field.value for field in channel.send.await_args.kwargs["embed"].fields}
        self.assertEqual(fields["Detay"], "medya yok")
        self.assertIn("indirme 6.0 sn · yükleme 3.0 sn", fields["Süre"])

    def test_platform_summary_averages_stages(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = RequestLog(Path(tmp) / "log.sqlite3")
            base = dict(guild_id=1, guild_name="g", channel_id=1, user_id=1, user_name="u",
                        platform="tiktok", url="u", outcome="success")
            log.record(**base, stages={"download": 4000, "upload": 1000})
            log.record(**base, stages={"download": 2000})
            log.record(**base)
            self.assertEqual(log.platform_summary("tiktok")["stages"], {"download": 3000, "upload": 500})
            self.assertIn("indirme 3.0 sn", log.format_platform("tiktok"))


class HttpTests(unittest.IsolatedAsyncioTestCase):
    def test_blank_errors_are_named_and_count_as_provider_faults(self):
        self.assertEqual(error_text(httpx.ConnectTimeout("")), "ConnectTimeout")
        self.assertEqual(error_text(ValueError("bad page")), "bad page")
        for error in (httpx.ConnectTimeout(""), httpx.ConnectError("All connection attempts failed")):
            self.assertTrue(provider_fault(error_text(error)))

    async def test_huge_answers_are_refused_and_normal_ones_read(self):
        def answer(request):
            return httpx.Response(200, content=b"x" * (100 if request.url.path == "/big" else 10))

        for isolated in (True, False):
            with patch("media_bot.http.MAX_BODY_BYTES", 50):
                async with shared_client(transport=httpx.MockTransport(answer), isolated_cookies=isolated) as client:
                    self.assertEqual((await client.get("https://e.com/ok")).text, "x" * 10)
                    with self.assertRaises(httpx.HTTPError):
                        await client.get("https://e.com/big")
                    async with client.stream("GET", "https://e.com/big") as response:
                        self.assertEqual(len(await response.aread()), 100)


class RedditBlockTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.addCleanup(setattr, reddit_block, "_blocked_until", 0.0)
        reddit_block._blocked_until = 0.0

    def test_only_the_block_page_counts(self):
        reddit_block.note_response(httpx.Response(403, json={"reason": "private"}))
        self.assertFalse(reddit_block.json_blocked())
        reddit_block.note_response(httpx.Response(403, html="<p>blocked"))
        self.assertTrue(reddit_block.json_blocked())
        reddit_block.note_response(httpx.Response(200, json=[]))
        self.assertFalse(reddit_block.json_blocked())

    async def test_blocked_json_is_not_requested_again(self):
        from media_bot import sizes

        reddit_block.note_response(httpx.Response(403, html="x"))
        with patch.object(sizes, "shared_client", side_effect=AssertionError("must not connect")):
            self.assertIsNone(await sizes._estimate_reddit_media_bytes(
                PostLink("reddit", "https://www.reddit.com/r/a/comments/b/", "b"), timeout=1))

    async def test_ytdlp_block_is_remembered_but_a_private_post_is_not(self):
        from media_bot import reddit_fallback

        self.addCleanup(setattr, reddit_fallback, "_ytdlp_blocked_until", 0.0)
        reddit_fallback._ytdlp_blocked_until = 0.0
        page = json.JSONDecodeError("Expecting value in '<body clas'", "<body", 0)
        login = "Account authentication is required"
        for error, calls in (
            (yt_dlp.utils.DownloadError(login), 2),
            (yt_dlp.utils.DownloadError(login, (type(page), page, None)), 1),
            (RuntimeError("HTTP Error 403: Blocked"), 1),
        ):
            reddit_fallback._ytdlp_blocked_until = 0.0
            with patch.object(reddit_fallback, "_ytdlp_info", side_effect=error) as info:
                for _ in range(2):
                    self.assertIsNone(await reddit_fallback._from_ytdlp("a", "b", "u"))
            self.assertEqual(info.call_count, calls, error)

    async def test_direct_route_fetches_reddit_sound_too(self):
        from media_bot import direct_providers, web_providers

        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc/t/", "abc")
        direct_providers.remember_reddit_media(
            "abc", [("https://v.redd.it/abcdef123/CMAF_720.mp4?source=fallback", "video")])
        self.addCleanup(direct_providers._REDDIT_MEDIA_CACHE.clear)
        with patch.object(web_providers, "_vreddit_download", AsyncMock(return_value=(1, ""))) as fetch:
            self.assertEqual(await direct_providers.download_direct(link, Path("unused"), 99), (1, ""))
        self.assertEqual(fetch.await_args.args[1], "abcdef123")
