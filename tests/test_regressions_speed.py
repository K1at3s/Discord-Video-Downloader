"""Regression tests for bugs that reached production, and X speed paths."""

import ast
import asyncio
import inspect
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from media_bot import x_card
from media_bot.discord_support import InteractionMessage
from media_bot.links import parse_link
from media_bot.media_cache import MediaCache


class ShortsLinkTests(unittest.TestCase):
    def test_shorts_flag_survives_watch_normalisation(self):
        link = parse_link("https://www.youtube.com/shorts/dQw4w9WgXcQ")
        self.assertIsNotNone(link)
        self.assertIn("watch?v=", link.url)
        self.assertTrue(link.is_short)

    def test_regular_video_is_not_short(self):
        for url in ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "https://youtu.be/dQw4w9WgXcQ"):
            with self.subTest(url=url):
                link = parse_link(url)
                self.assertIsNotNone(link)
                self.assertFalse(link.is_short)


class InteractionReplyTests(unittest.IsolatedAsyncioTestCase):
    async def test_none_view_is_not_forwarded(self):
        interaction = MagicMock()
        interaction.response.is_done.return_value = True
        interaction.followup.send = AsyncMock()
        await InteractionMessage(interaction).reply("metrics", view=None, embed=None, files=[])
        kwargs = interaction.followup.send.await_args.kwargs
        self.assertNotIn("view", kwargs)
        self.assertNotIn("embed", kwargs)
        self.assertEqual(kwargs["files"], [])


class YoutubeSingleflightTests(unittest.IsolatedAsyncioTestCase):
    def test_youtube_calls_singleflight_with_one_key(self):
        import media_bot.youtube as youtube

        tree = ast.parse(inspect.getsource(youtube))
        calls = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "singleflight_start"
        ]
        self.assertTrue(calls)
        for call in calls:
            self.assertEqual(len(call.args), 1, "singleflight_start takes a single cache key")

    async def test_singleflight_round_trip(self):
        cache = MediaCache.__new__(MediaCache)
        cache._lock = asyncio.Lock()
        cache._inflight = {}
        key = "youtube|https://youtu.be/x|0|720"
        leader, fut = await cache.singleflight_start(key)
        follower, same = await cache.singleflight_start(key)
        self.assertTrue(leader)
        self.assertFalse(follower)
        self.assertIs(fut, same)
        await cache.singleflight_finish(key, "cobalt")
        self.assertEqual(await same, "cobalt")


class SyndicationBreakerTests(unittest.TestCase):
    def setUp(self):
        x_card._SYNDICATION_STATE.update(failures=0, disabled_until=0.0)

    tearDown = setUp

    def test_repeated_403_disables_then_success_resets(self):
        for _ in range(x_card.SYNDICATION_MAX_FAILURES - 1):
            x_card._syndication_result(False, 403)
            self.assertTrue(x_card.syndication_allowed())
        x_card._syndication_result(False, 403)
        self.assertFalse(x_card.syndication_allowed())
        x_card._syndication_result(True, 200)
        self.assertTrue(x_card.syndication_allowed())

    def test_server_errors_do_not_count(self):
        for _ in range(x_card.SYNDICATION_MAX_FAILURES + 2):
            x_card._syndication_result(False, 503)
        self.assertTrue(x_card.syndication_allowed())


class GatherSoftTests(unittest.IsolatedAsyncioTestCase):
    async def test_slow_source_is_dropped_after_first_answer(self):
        async def fast():
            return {"text": "a"}

        async def slow():
            await asyncio.sleep(5)
            return {"text": "b"}

        loop = asyncio.get_running_loop()
        started = loop.time()
        results = await x_card._gather_soft([fast(), slow()], 0.05)
        self.assertLess(loop.time() - started, 1.0)
        self.assertEqual(results, [{"text": "a"}, None])

    async def test_waits_for_all_when_none_has_text(self):
        async def empty():
            return None

        async def late():
            await asyncio.sleep(0.05)
            return {"text": "late"}

        self.assertEqual(await x_card._gather_soft([empty(), late()], 0.01), [None, {"text": "late"}])


class FetchPostInflightTests(unittest.IsolatedAsyncioTestCase):
    def tearDown(self):
        x_card._X_POST_CACHE.clear()
        x_card._X_POST_INFLIGHT.clear()

    async def test_concurrent_card_and_direct_share_one_fetch(self):
        calls = []
        payload = {"text": "Merhaba", "id_str": "777777", "user": {"name": "A"}, "mediaDetails": []}

        class Response:
            is_success = True
            status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return payload

        class Client:
            async def get(self, url, params=None):
                calls.append(url)
                await asyncio.sleep(0.02)
                return Response()

        class Context:
            async def __aenter__(self):
                return Client()

            async def __aexit__(self, *_args):
                return False

        with patch("media_bot.x_card.shared_client", side_effect=lambda **_: Context()):
            card, direct = await asyncio.gather(
                x_card.fetch_post("777777"),
                x_card.fetch_post("777777", enrich_quotes=False),
            )
        self.assertIs(card, direct)
        self.assertLessEqual(len(calls), 3)


class StreamRaceTests(unittest.TestCase):
    def test_stream_race_is_staggered(self):
        from media_bot import download

        self.assertGreater(download.STREAM_RACE_STAGGER, 0)
        source = Path(download.__file__).read_text(encoding="utf-8")
        self.assertNotIn("_race_all_streaming(rest)", source)
        self.assertNotIn("_race_all_streaming(providers)", source)


class ProviderProbeTests(unittest.TestCase):
    def test_summary_marks_providers_that_never_worked(self):
        import tempfile

        from media_bot.provider_probe import ProbeResult, load_summary, timeout_for, write_report

        results = [
            ProbeResult("x", "u1", "vxtwitter", 700, 10, "OK"),
            ProbeResult("x", "u2", "vxtwitter", 900, 10, "OK"),
            ProbeResult("x", "u1", "deadone", 8000, 0, "timeout"),
            ProbeResult("tiktok", "u3", "deadone", 8000, 0, "timeout"),
            ProbeResult("x", "u1", "onceonly", 8000, 0, "timeout"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            summary = write_report(results, Path(tmp))
            self.assertEqual(summary["dead"], ["deadone"])  # one miss is not enough
            self.assertEqual(summary["providers"]["vxtwitter"]["avg_ms"], 800)
            self.assertEqual(load_summary(Path(tmp))["dead"], ["deadone"])
            self.assertTrue((Path(tmp) / "provider_speed.txt").is_file())
        self.assertGreater(timeout_for("weibo"), timeout_for("x"))


class VideoFitPassTests(unittest.IsolatedAsyncioTestCase):
    async def test_second_pass_scales_bitrate_by_measured_size(self):
        import json
        import tempfile

        from media_bot import video_fit

        calls: list[list[str]] = []
        max_bytes = 1_000_000
        tmp = Path(tempfile.mkdtemp(prefix="fit-"))
        source = tmp / "src.mp4"
        source.write_bytes(b"x" * (max_bytes * 3))
        target = tmp / "out.mp4"

        async def fake_command(*args, timeout):
            calls.append(list(args))
            if args[0] == "ffprobe":
                return 0, json.dumps({"format": {"duration": "10"}}).encode()
            # First encode overshoots by ~2x; second encode fits.
            size = max_bytes * 2 if len(calls) == 2 else max_bytes // 2
            target.write_bytes(b"y" * size)
            return 0, b""

        video_fit._UNAVAILABLE_HW_ENCODERS.clear()
        with patch.object(video_fit, "_command", side_effect=fake_command), \
             patch.dict("os.environ", {"FFMPEG_HWACCEL": "none"}):
            ok = await video_fit.fit_video(source, target, max_bytes)
        self.assertTrue(ok)
        encodes = [c for c in calls if c[0] == "ffmpeg"]
        self.assertEqual(len(encodes), 2)  # no extra encoder attempts
        first = int(encodes[0][encodes[0].index("-b:v") + 1])
        second = int(encodes[1][encodes[1].index("-b:v") + 1])
        self.assertLess(second, first * 0.6)  # halved, not the old fixed 0.72
        self.assertLessEqual(target.stat().st_size, max_bytes)


class AdultOverrideTests(unittest.TestCase):
    def test_approval_is_per_post_and_persists(self):
        import tempfile

        from media_bot import adult_override

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "adult_overrides.json"
            adult_override.configure(path)
            try:
                self.assertFalse(adult_override.is_approved("1ys2mcy"))
                adult_override.approve("1ys2mcy", owner_id=42, url="https://reddit.com/x")
                self.assertTrue(adult_override.is_approved("1ys2mcy"))
                self.assertFalse(adult_override.is_approved("other1"))
                adult_override.configure(path)  # reload from disk
                self.assertTrue(adult_override.is_approved("1ys2mcy"))
            finally:
                adult_override.configure(None)


class MediaSniffTests(unittest.TestCase):
    def test_hls_playlist_and_bad_containers_are_rejected(self):
        from media_bot.direct_providers import _looks_like_media

        mp4 = Path("a.mp4")
        self.assertFalse(_looks_like_media(mp4, b"#EXTM3U\n#EXT-X-VERSION:3"))
        self.assertFalse(_looks_like_media(mp4, b"\x00\x00\x00\x18nope0000"))
        self.assertTrue(_looks_like_media(mp4, b"\x00\x00\x00\x18ftypisom"))
        self.assertTrue(_looks_like_media(Path("a.webm"), b"\x1aE\xdf\xa3\x01"))
        self.assertFalse(_looks_like_media(Path("a.webm"), b"#EXTM3U"))
        self.assertTrue(_looks_like_media(Path("a.jpg"), b"\xff\xd8\xff\xe0"))


class OwnerEnvLoadTests(unittest.TestCase):
    def test_owner_id_is_read_from_dotenv_at_import(self):
        import os
        import subprocess
        import sys

        root = Path(__file__).resolve().parents[1]
        env = {k: v for k, v in os.environ.items() if k != "STATS_OWNER_ID"}
        out = subprocess.run(
            [sys.executable, "-W", "ignore", "-c",
             "import media_bot.bot as b; print(b.STATS_OWNER_ID)"],
            cwd=root, env=env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(out.returncode, 0, out.stderr[-500:])
        expected = "0"
        dotenv = root / ".env"
        if dotenv.is_file():
            for line in dotenv.read_text(encoding="utf-8").splitlines():
                if line.startswith("STATS_OWNER_ID="):
                    expected = line.split("=", 1)[1].strip()
        self.assertEqual(out.stdout.strip().splitlines()[-1], expected)


class VRedditRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_vreddit_muxes_best_available_rendition_with_audio(self):
        import tempfile
        from contextlib import asynccontextmanager

        from media_bot import web_providers
        from media_bot.links import PostLink

        folder = Path(tempfile.mkdtemp(prefix="vr-"))
        calls: list[str] = []

        async def fake_stream(client, url, platform, output, max_bytes):
            calls.append(url)
            if "CMAF_720" in url or "CMAF_AUDIO" in url:
                output.write_bytes(b"\x00\x00\x00\x08ftyp" + b"x" * 16)
                return True
            return False  # 1080 is missing

        class Resp:
            text = '<a href="https://v.redd.it/5rqch3947d9i1/CMAF_720.mp4?source=fallback">x</a>'

            def raise_for_status(self):
                pass

        class Client:
            async def get(self, *_a, **_k):
                return Resp()

        @asynccontextmanager
        async def fake_client(**_k):
            yield Client()

        async def fake_mux(video, audio, output):
            output.write_bytes(b"muxed")
            return audio is not None

        link = PostLink("reddit", "https://www.reddit.com/r/x/comments/1ys2mcy/t/", "1ys2mcy")
        with patch.object(web_providers, "_stream", side_effect=fake_stream), \
             patch.object(web_providers, "shared_client", fake_client), \
             patch.object(web_providers, "_mux_video_audio", side_effect=fake_mux):
            code, error = await web_providers.download_web("vreddit", link, folder, 10_000_000)
        self.assertEqual((code, error), (1, ""))
        self.assertTrue(any("CMAF_AUDIO_128.mp4" in u for u in calls))
        self.assertTrue(any("CMAF_720.mp4" in u for u in calls))
        self.assertTrue((folder / "vreddit_720.mp4").is_file())
        # Only the finished file is visible to streaming delivery; no audio/raw parts.
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["vreddit_720.mp4"])


class JobSlotOptionalWaitTests(unittest.IsolatedAsyncioTestCase):
    async def test_slot_works_without_on_wait(self):
        from media_bot.job_slots import JobSlots

        slots = JobSlots(asyncio.Semaphore(1))
        async with slots.slot(7):
            pass


class VRedditSizeFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_oversize_muxed_720_falls_back_to_480(self):
        import tempfile

        from media_bot import web_providers

        folder = Path(tempfile.mkdtemp(prefix="vr2-"))

        async def fake_stream(client, url, platform, output, max_bytes):
            return "CMAF_AUDIO" in url or "CMAF_720" in url or "CMAF_480" in url

        async def fake_mux(video, audio, output):
            # 720p muxes to a size over the limit; 480p fits.
            output.write_bytes(b"x" * (9_000_000 if "video_720" in video.name else 1_000_000))
            return True

        with patch.object(web_providers, "_stream", side_effect=fake_stream), \
             patch.object(web_providers, "_mux_video_audio", side_effect=fake_mux):
            code, error = await web_providers._vreddit_download(object(), "abc123", folder, 8_000_000)
        self.assertEqual((code, error), (1, ""))
        self.assertEqual([p.name for p in folder.iterdir()], ["vreddit_480.mp4"])


if __name__ == "__main__":
    unittest.main()
