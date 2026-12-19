import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from media_bot.discord_support import _DeleteMediaButton, _ExtractMp3Button, media_gallery_view
from media_bot.guild_settings import GuildSettingsStore
from media_bot.health import render_dashboard_html
from media_bot.request_log import RequestLog
from scripts.check_updates import check_packages


class MessageActionButtonsTests(unittest.IsolatedAsyncioTestCase):
    def test_gallery_view_includes_action_buttons_when_owner_set(self):
        view = media_gallery_view(
            "x", [Path("clip.mp4")], "cap", "https://x.com/i/status/123456",
            owner_id=42, bot_owner_id=99, bot=SimpleNamespace(job_slots=object()),
        )
        self.assertIsNotNone(view)
        # Walk children to confirm both MP3 and Sil buttons were added.
        labels = []
        for item in view.walk_children():
            label = getattr(item, "label", None)
            if label:
                labels.append(label)
        self.assertIn("Kaynak", labels)
        self.assertIn("MP3", labels)
        self.assertIn("Sil", labels)

    def test_gallery_view_without_video_omits_mp3_button(self):
        view = media_gallery_view(
            "x", [Path("photo.jpg")], "cap", "https://x.com/i/status/123456",
            owner_id=42, bot_owner_id=99, bot=SimpleNamespace(job_slots=object()),
        )
        labels = [getattr(item, "label", None) for item in view.walk_children() if getattr(item, "label", None)]
        self.assertIn("Kaynak", labels)
        self.assertIn("Sil", labels)
        self.assertNotIn("MP3", labels)

    async def test_delete_button_permission_checks(self):
        btn = _DeleteMediaButton(owner_id=10, bot_owner_id=99)

        # Unauthorized user cannot delete
        denied = SimpleNamespace(
            user=SimpleNamespace(id=20, guild_permissions=SimpleNamespace(manage_messages=False)),
            response=SimpleNamespace(send_message=AsyncMock()),
            message=SimpleNamespace(delete=AsyncMock()),
        )
        await btn.callback(denied)
        denied.message.delete.assert_not_awaited()
        denied.response.send_message.assert_awaited_once()

        # Owner can delete
        allowed = SimpleNamespace(
            user=SimpleNamespace(id=10, guild_permissions=SimpleNamespace(manage_messages=False)),
            response=SimpleNamespace(send_message=AsyncMock()),
            message=SimpleNamespace(delete=AsyncMock()),
        )
        await btn.callback(allowed)
        allowed.message.delete.assert_awaited_once()

        # Moderator with manage_messages can delete
        mod = SimpleNamespace(
            user=SimpleNamespace(id=30, guild_permissions=SimpleNamespace(manage_messages=True)),
            response=SimpleNamespace(send_message=AsyncMock()),
            message=SimpleNamespace(delete=AsyncMock()),
        )
        await btn.callback(mod)
        mod.message.delete.assert_awaited_once()

    async def test_extract_mp3_button_rejects_bad_url(self):
        btn = _ExtractMp3Button(bot=SimpleNamespace(), source_url="https://example.com/nope", owner_id=1)
        inter = SimpleNamespace(
            response=SimpleNamespace(send_message=AsyncMock()),
        )
        await btn.callback(inter)
        inter.response.send_message.assert_awaited_once()


class ChannelSettingsTests(unittest.TestCase):
    def test_disabled_channels_persist_and_validate(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = GuildSettingsStore(Path(tmp) / "gs.sqlite3")
            s = store.update(1, disabled_channels=("<#123>", "456", 123))
            self.assertEqual(s.disabled_channels, (123, 456))
            self.assertFalse(s.channel_enabled(123))
            self.assertTrue(s.channel_enabled(789))
            with self.assertRaises(ValueError):
                store.update(1, disabled_channels=("not-a-channel",))
            # Reload from disk
            reloaded = GuildSettingsStore(Path(tmp) / "gs.sqlite3").get(1)
            self.assertEqual(reloaded.disabled_channels, (123, 456))


class RequestLogVacuumSafetyTests(unittest.TestCase):
    def test_migrates_legacy_table_and_preserves_id_across_vacuum(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "req.sqlite3"
            # Create legacy table without explicit id column
            with closing(sqlite3.connect(db_path)) as db, db:
                db.execute(
                    "CREATE TABLE request_log ("
                    "at REAL NOT NULL, guild_id INTEGER, guild_name TEXT, "
                    "channel_id INTEGER, user_id INTEGER, user_name TEXT, "
                    "platform TEXT NOT NULL, url TEXT NOT NULL, "
                    "outcome TEXT NOT NULL, detail TEXT, "
                    "elapsed_ms INTEGER NOT NULL DEFAULT 0, "
                    "file_count INTEGER NOT NULL DEFAULT 0, "
                    "bytes INTEGER NOT NULL DEFAULT 0)"
                )
                now = time.time()
                db.execute(
                    "INSERT INTO request_log VALUES (?, 1, 'g', 2, 3, 'u', 'youtube', 'u', 'pending', '', 0, 0, 0)",
                    (now - 10,),
                )
                db.execute(
                    "INSERT INTO request_log VALUES (?, 1, 'g', 2, 3, 'u', 'youtube', 'u2', 'pending', '', 0, 0, 0)",
                    (now,),
                )
                # Delete first row so rowids have a gap before VACUUM
                db.execute("DELETE FROM request_log WHERE rowid = 1")
            log = RequestLog(db_path)
            with closing(sqlite3.connect(db_path)) as db, db:
                db.execute("VACUUM")
            # Explicit id=2 must survive VACUUM and still be updatable!
            self.assertTrue(log.update(2, outcome="success", detail="720p", file_count=1, bytes=5000))
            with closing(sqlite3.connect(db_path)) as db:
                row = db.execute("SELECT outcome, detail, bytes FROM request_log WHERE id = 2").fetchone()
            self.assertEqual(row, ("success", "720p", 5000))


class DashboardAndUpdatesTests(unittest.TestCase):
    def test_render_dashboard_html_escapes_untrusted_values(self):
        html_out = render_dashboard_html({
            "status": "ok",
            "uptime_seconds": 3661,
            "guilds": 3,
            "latency_ms": 42,
            "queue": {"active": 1, "waiting": 0, "capacity": 2},
            "disk": {"free_mb": 10240},
            "media_cache": {"hit_rate": 0.5, "entries": 4},
            "card_cache": {"hit_rate": 0.25, "entries": 2},
            "breakers": {"open": {"<script>x</script>": "120s"}},
            "backup": {"last": "20261219-010000", "age_hours": 1.2},
            "db_maintenance": {"ok": True},
            "provider_metrics": "<b>raw</b>",
        })
        self.assertIn("Discord Video Bot", html_out)
        self.assertNotIn("<script>x</script>", html_out)
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", html_out)
        self.assertNotIn("<b>raw</b>", html_out)
        self.assertIn("&lt;b&gt;raw&lt;/b&gt;", html_out)

    def test_check_packages_detects_outdated(self):
        fake_resp = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"info": {"version": "9999.0.0"}},
        )
        class FakeClient:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def get(self, _url):
                return fake_resp

        with patch("scripts.check_updates.httpx.Client", return_value=FakeClient()), \
             patch("scripts.check_updates._installed_version", return_value="1.0.0"):
            outdated = check_packages()
        self.assertEqual(len(outdated), 3)
        self.assertEqual(outdated[0], ("yt-dlp", "1.0.0", "9999.0.0"))


if __name__ == "__main__":
    unittest.main()
