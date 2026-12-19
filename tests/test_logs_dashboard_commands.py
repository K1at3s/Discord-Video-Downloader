"""Unit tests for dedicated log files, dashboard recent activity, /altyazi, and /thread."""

from __future__ import annotations

import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from media_bot.bot_runtime import _configure_logging
from media_bot.health import render_dashboard_html
from media_bot.x_card import (
    fetch_thread_chain,
    normalize_fxtwitter,
    normalize_syndication,
    normalize_vxtwitter,
)
from media_bot.youtube import _parse_vtt, fetch_youtube_transcript


class LoggingConfigTests(unittest.TestCase):
    def test_creates_bot_and_error_logs_with_level_filter(self) -> None:
        root = logging.getLogger()
        old_handlers = list(root.handlers)
        old_level = root.level
        try:
            with tempfile.TemporaryDirectory() as tmp:
                bot_log = Path(tmp) / "logs" / "bot.log"
                err_log = Path(tmp) / "logs" / "errors.log"
                with patch.dict(os.environ, {
                    "LOG_FILE": str(bot_log),
                    "ERROR_LOG_FILE": str(err_log),
                    "LOG_LEVEL": "INFO",
                    "LOG_FORMAT": "text",
                }):
                    _configure_logging()
                    test_logger = logging.getLogger("test.dedicated_logs")
                    test_logger.info("bilgi-satiri")
                    test_logger.warning("uyari-satiri")
                    for h in root.handlers:
                        h.flush()
                    bot_text = bot_log.read_text(encoding="utf-8")
                    err_text = err_log.read_text(encoding="utf-8")
                    self.assertIn("bilgi-satiri", bot_text)
                    self.assertIn("uyari-satiri", bot_text)
                    self.assertNotIn("bilgi-satiri", err_text)
                    self.assertIn("uyari-satiri", err_text)
                    for h in list(root.handlers):
                        root.removeHandler(h)
                        h.close()
        finally:
            for h in list(root.handlers):
                root.removeHandler(h)
            for h in old_handlers:
                root.addHandler(h)
            root.setLevel(old_level)

    def test_off_disables_file_handlers(self) -> None:
        root = logging.getLogger()
        old_handlers = list(root.handlers)
        old_level = root.level
        try:
            with patch.dict(os.environ, {"LOG_FILE": "off", "ERROR_LOG_FILE": "off"}):
                _configure_logging()
                self.assertEqual(len(root.handlers), 1)
                self.assertIsInstance(root.handlers[0], logging.StreamHandler)
        finally:
            for h in list(root.handlers):
                root.removeHandler(h)
            for h in old_handlers:
                root.addHandler(h)
            root.setLevel(old_level)


class DashboardTests(unittest.TestCase):
    def test_renders_recent_requests_errors_and_escapes_xss(self) -> None:
        payload = {
            "status": "ok",
            "uptime_seconds": 3661,
            "guilds": 2,
            "latency_ms": 42,
            "queue": {"active": 1, "waiting": 0, "capacity": 4},
            "disk": {"free_mb": 5120},
            "cache": {"entries": 3, "hits": 3, "misses": 1},
            "card_cache": {"entries": 2, "hits": 1, "misses": 1},
            "providers": {"cobalt": {"open": True}},
            "provider_metrics_24h": "youtube: ok=5",
            "recent_requests": [
                {
                    "platform": "youtube",
                    "outcome": "success",
                    "user": "<script>alert(1)</script>",
                    "guild": "Test",
                    "files": 1,
                    "detail": "ok",
                }
            ],
            "recent_errors": [
                {
                    "platform": "instagram",
                    "user": "alice",
                    "detail": "<img src=x onerror=alert(2)>",
                }
            ],
        }
        doc = render_dashboard_html(payload)
        self.assertIn("75.0% isabet", doc)
        self.assertIn("50.0% isabet", doc)
        self.assertIn("cobalt", doc)
        self.assertIn("youtube: ok=5", doc)
        self.assertNotIn("<script>alert(1)</script>", doc)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", doc)
        self.assertNotIn("<img src=x onerror=alert(2)>", doc)
        self.assertIn("&lt;img src=x onerror=alert(2)&gt;", doc)


class TranscriptTests(unittest.IsolatedAsyncioTestCase):
    def test_parse_vtt_strips_metadata_tags_and_duplicates(self) -> None:
        sample = """WEBVTT
Kind: captions
Language: tr

NOTE comment to skip
still skipped

1
00:00:00.000 --> 00:00:02.000
<c>Merhaba</c> dünya &amp; arkadaşlar

2
00:00:02.000 --> 00:00:04.000
Merhaba dünya & arkadaşlar
İkinci satır
"""
        self.assertEqual(_parse_vtt(sample), "Merhaba dünya & arkadaşlar\nİkinci satır")

    async def test_fetch_youtube_transcript_rejects_non_youtube_url(self) -> None:
        self.assertIsNone(await fetch_youtube_transcript("https://example.com/watch?v=12345678901"))
        self.assertIsNone(await fetch_youtube_transcript("http://youtube.com/watch?v=12345678901"))


class ThreadChainTests(unittest.IsolatedAsyncioTestCase):
    def test_normalizers_include_reply_to(self) -> None:
        vx = normalize_vxtwitter({"text": "hi", "replyingToID": "111111"})
        syn = normalize_syndication({"text": "hi", "in_reply_to_status_id_str": "222222"})
        fx = normalize_fxtwitter({"text": "hi", "replying_to_status": "333333"})
        self.assertEqual(vx["reply_to"], "111111")
        self.assertEqual(syn["reply_to"], "222222")
        self.assertEqual(fx["reply_to"], "333333")

    async def test_fetch_thread_chain_orders_oldest_first_and_stops_on_other_author(self) -> None:
        posts = {
            "10003": {"id": "10003", "text": "üçüncü", "author": {"screen_name": "alice"}, "reply_to": "10002"},
            "10002": {"id": "10002", "text": "ikinci", "author": {"screen_name": "Alice"}, "reply_to": "10001"},
            "10001": {"id": "10001", "text": "birinci", "author": {"screen_name": "alice"}, "reply_to": "10000"},
            "10000": {"id": "10000", "text": "başka yazar", "author": {"screen_name": "bob"}, "reply_to": None},
        }
        with patch("media_bot.x_card.fetch_post", new=AsyncMock(side_effect=lambda pid, **_kw: posts.get(pid))):
            chain = await fetch_thread_chain("10003", max_items=6)
        self.assertEqual([p["id"] for p in chain], ["10001", "10002", "10003"])

    async def test_fetch_thread_chain_guards_against_cycle(self) -> None:
        posts = {
            "20001": {"id": "20001", "text": "a", "author": {"screen_name": "alice"}, "reply_to": "20002"},
            "20002": {"id": "20002", "text": "b", "author": {"screen_name": "alice"}, "reply_to": "20001"},
        }
        with patch("media_bot.x_card.fetch_post", new=AsyncMock(side_effect=lambda pid, **_kw: posts.get(pid))):
            chain = await fetch_thread_chain("20002", max_items=6)
        self.assertEqual([p["id"] for p in chain], ["20001", "20002"])


if __name__ == "__main__":
    unittest.main()
