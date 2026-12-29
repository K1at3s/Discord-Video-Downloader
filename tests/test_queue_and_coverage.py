import logging
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from media_bot.bot_orchestration_mixin import OrchestrationMixin
from media_bot.bot_runtime import (
    _bounded_int,
    _configure_logging,
    _positive_int,
    _prepare_temp_dir,
    _upload_too_large,
)
from media_bot.captions import _clean, _page_caption, _reddit_id, display_chunks
from media_bot.indownio import indownio_urls, is_rate_limited_message, page_for, story_id
from media_bot.job_queue import PersistentJobQueue
from media_bot.request_log import RequestLog
from media_bot.youtube import fetch_playlist_links


class JobQueueTests(unittest.TestCase):
    def test_enqueue_recover_and_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            q = PersistentJobQueue(Path(tmp) / "jobs.sqlite3")
            jid = q.enqueue(
                channel_id=1, message_id=2, author_id=3, guild_id=4,
                url="https://x.com/i/status/123456", platform="x",
            )
            self.assertIsNotNone(jid)
            self.assertEqual(q.pending_count(), 1)
            jobs = q.claim_recoverable(limit=5)
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0].id, jid)
            self.assertEqual(jobs[0].attempts, 1)
            q.mark_done(jid)
            self.assertEqual(q.pending_count(), 0)

    def test_claim_respects_max_attempts(self):
        with tempfile.TemporaryDirectory() as tmp:
            q = PersistentJobQueue(Path(tmp) / "jobs.sqlite3")
            q.enqueue(
                channel_id=1, message_id=2, author_id=3, guild_id=4,
                url="https://streamable.com/o6xqa3", platform="streamable",
            )
            self.assertEqual(len(q.claim_recoverable()), 1)
            self.assertEqual(len(q.claim_recoverable()), 1)
            self.assertEqual(len(q.claim_recoverable()), 0)


class BotRuntimeTests(unittest.TestCase):
    def test_bounded_and_positive_int(self):
        with patch.dict(os.environ, {"TEST_INT": "5"}):
            self.assertEqual(_bounded_int("TEST_INT", 1, 1, 10), 5)
            self.assertEqual(_positive_int("TEST_INT", 1, 10), 5)
            with self.assertRaises(ValueError):
                _bounded_int("TEST_INT", 1, 10, 20)
            with self.assertRaises(ValueError):
                _positive_int("TEST_INT", 1, 3)

    def test_upload_too_large_detection(self):
        class FakeExc:
            status = 400

            def __str__(self):
                return "entity too large"

        self.assertTrue(_upload_too_large(SimpleNamespace(status=413)))
        self.assertTrue(_upload_too_large(FakeExc()))
        self.assertFalse(_upload_too_large(SimpleNamespace(status=500)))

    def test_prepare_temp_dir_removes_stale_entries(self):
        import tempfile as tf

        orig = tf.tempdir
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "tmp"
                root.mkdir()
                old_file = root / "old.txt"
                old_file.write_text("x", encoding="utf-8")
                old_time = time.time() - 48 * 3600
                os.utime(old_file, (old_time, old_time))
                fresh_file = root / "fresh.txt"
                fresh_file.write_text("y", encoding="utf-8")
                _prepare_temp_dir(root)
                self.assertFalse(old_file.exists())
                self.assertTrue(fresh_file.exists())
        finally:
            tf.tempdir = orig

    def test_configure_logging_no_file(self):
        # Both files off and handlers restored: otherwise every later test in
        # this process writes its fake errors to the bot's real logs.
        root = logging.getLogger()
        old_handlers, old_level = list(root.handlers), root.level
        try:
            with patch.dict(os.environ, {"LOG_FILE": "off", "ERROR_LOG_FILE": "off", "LOG_FORMAT": "json"}):
                _configure_logging()
                self.assertFalse(any(isinstance(h, logging.FileHandler) for h in root.handlers))
        finally:
            root.handlers[:] = old_handlers
            root.setLevel(old_level)


class CaptionsAndIndownioTests(unittest.TestCase):
    def test_captions_helpers(self):
        self.assertEqual(_clean("  hello world  "), "hello world")
        self.assertEqual(_reddit_id("https://www.reddit.com/r/aww/comments/abc123/title/"), "abc123")
        self.assertIsNone(_reddit_id("https://example.com/nope"))
        self.assertEqual(display_chunks(None), [])
        self.assertTrue(len(display_chunks("a" * 5000)) >= 2)
        html = '<meta property="og:description" content="Sample caption" />'
        self.assertEqual(_page_caption(html, "instagram"), "Sample caption")

    def test_indownio_helpers(self):
        self.assertTrue(is_rate_limited_message("hourly request limit reached"))
        self.assertFalse(is_rate_limited_message("no usable media"))
        self.assertEqual(page_for("https://www.instagram.com/stories/highlights/12345/"), "https://indown.io/instagram-highlights-download/en3")
        self.assertEqual(story_id("https://www.instagram.com/stories/user/987654/"), "987654")
        markup = '<a href="https://scontent.cdninstagram.com/v/1.mp4">Download</a>'
        self.assertEqual(len(indownio_urls(markup)), 1)


class PlaylistAndUserStatsTests(unittest.IsolatedAsyncioTestCase):
    async def test_fetch_playlist_links_validates_and_parses(self):
        self.assertEqual(await fetch_playlist_links("https://example.com/playlist?list=123"), [])
        self.assertEqual(await fetch_playlist_links("https://www.youtube.com/watch?v=dQw4w9WgXcQ"), [])

        fake_proc = SimpleNamespace(
            returncode=0,
            communicate=AsyncMock(return_value=(
                b"https://www.youtube.com/watch?v=dQw4w9WgXcQ\n"
                b"https://www.youtube.com/watch?v=jNQXAC9IVRw\n"
                b"https://www.youtube.com/watch?v=dQw4w9WgXcQ\n",
                b"",
            )),
        )
        with patch("media_bot.youtube.asyncio.create_subprocess_exec", AsyncMock(return_value=fake_proc)):
            links = await fetch_playlist_links("https://www.youtube.com/playlist?list=PL12345", limit=3)
        self.assertEqual([item.post_id for item in links], ["dQw4w9WgXcQ", "jNQXAC9IVRw"])

    def test_format_user_includes_total_data_and_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = RequestLog(Path(tmp) / "req.sqlite3")
            log.record(
                guild_id=1, guild_name="G", channel_id=2, user_id=42, user_name="Ada",
                platform="youtube", url="https://www.youtube.com/watch?v=jNQXAC9IVRw",
                outcome="success", detail="youtube:720:yt-dlp", elapsed_ms=1200,
                file_count=1, bytes=5 * 1024 * 1024,
            )
            text = log.format_user(42, 24, display_name="Ada")
            self.assertIn("Toplam veri", text)
            self.assertIn("youtube:720:yt-dlp", text)

    async def test_proactive_compression_runs_before_upload(self):
        class FakeBot(OrchestrationMixin):
            upload_bytes = 100
            _fit_attachments = AsyncMock(side_effect=lambda files, _msg: [Path("small.mp4")])
            _reply_once = AsyncMock(return_value=object())

        with tempfile.TemporaryDirectory() as tmp:
            big = Path(tmp) / "big.mp4"
            big.write_bytes(b"0" * 200)
            bot = FakeBot()
            msg = SimpleNamespace(guild=SimpleNamespace(filesize_limit=100))
            await bot._reply(msg, files=[big])
            bot._fit_attachments.assert_awaited_once()
            passed_files = bot._reply_once.call_args.args[2]
            self.assertEqual(passed_files, [Path("small.mp4")])


if __name__ == "__main__":
    unittest.main()
