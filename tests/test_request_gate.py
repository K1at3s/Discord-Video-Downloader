"""Slash commands and buttons obey the same limits as links posted in chat."""

import contextlib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from media_bot.discord_support import RequestedMessage, _ExtractMp3Button
from media_bot.links import PostLink
from media_bot.mp3 import send_mp3
from media_bot.reddit_post import RedditPost
from media_bot.request_gate import check_request, run_link, unpack_result

ALLOW = SimpleNamespace(allowed=True)
DENY = SimpleNamespace(allowed=False, kind="hourly", limit=1, retry_after=60)
REDDIT = PostLink("reddit", "https://www.reddit.com/r/x/comments/abc/", "abc")


def make_bot(**extra):
    @contextlib.asynccontextmanager
    async def slot(_user_id):
        yield
    values = dict(
        owner_id=1, channel_ids=set(), upload_bytes=0, cookie_file=None, cobalt_url=None,
        cobalt_key=None, gallery_rs_path=None, job_slots=SimpleNamespace(slot=slot),
        user_quota=SimpleNamespace(aclaim=AsyncMock(return_value=ALLOW)),
        guild_quota=SimpleNamespace(aclaim=AsyncMock(return_value=ALLOW)),
        adult_quota=SimpleNamespace(aclaim=AsyncMock(return_value=True)),
        link_burst=SimpleNamespace(allow=lambda _uid: (True, 0)),
        _handle_link=AsyncMock(return_value=("success", [])),
    )
    return SimpleNamespace(**{**values, **extra})


def make_interaction(user_id=2, nsfw=False):
    return SimpleNamespace(
        id=5, locale="tr", user=SimpleNamespace(id=user_id, name="u"),
        guild=SimpleNamespace(id=10, name="g", filesize_limit=10_000_000),
        channel=SimpleNamespace(id=20, is_nsfw=lambda: nsfw),
        response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )


class RequestGateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = patch("media_bot.request_gate.REQUESTS.record", return_value=7)
        self.record = patcher.start()
        self.addCleanup(patcher.stop)

    async def _check(self, bot, user_id=2):
        return await check_request(bot, user_id=user_id, guild_id=10, platform="x", locale="tr")

    async def test_blocked_user_does_not_use_up_the_server_quota(self):
        bot = make_bot(user_quota=SimpleNamespace(aclaim=AsyncMock(return_value=DENY)))
        self.assertEqual((await self._check(bot)).detail, "quota")
        bot.guild_quota.aclaim.assert_not_awaited()

    async def test_burst_guild_quota_and_owner(self):
        bot = make_bot(guild_quota=SimpleNamespace(aclaim=AsyncMock(return_value=DENY)))
        self.assertEqual((await self._check(bot)).detail, "guild_quota")
        self.assertIsNone(await self._check(bot, user_id=1))
        bot = make_bot(link_burst=SimpleNamespace(allow=lambda _uid: (False, 9)))
        self.assertEqual((await self._check(bot)).detail, "burst")
        bot.user_quota.aclaim.assert_not_awaited()

    async def test_run_link_charges_and_logs_the_requesting_user(self):
        bot = make_bot()
        original = SimpleNamespace(author=SimpleNamespace(id=99, name="author"), id=3,
                                   guild=SimpleNamespace(id=10, name="g"),
                                   channel=SimpleNamespace(id=20))
        message = RequestedMessage(original, SimpleNamespace(id=2, name="clicker"))
        self.assertIsNone(await run_link(bot, message, PostLink("x", "https://x.com/i/status/1", "1"), "tr"))
        bot.user_quota.aclaim.assert_awaited_once_with(2)
        self.assertEqual(bot._handle_link.await_args.args[0].author.id, 2)
        self.assertEqual(message.id, 3)
        self.assertEqual(self.record.call_args.kwargs["user_id"], 2)

    async def test_run_link_refusal_and_crash_are_logged(self):
        link = PostLink("x", "https://x.com/i/status/1", "1")
        message = SimpleNamespace(author=SimpleNamespace(id=2, name="u"), guild=None, channel=None)
        bot = make_bot(user_quota=SimpleNamespace(aclaim=AsyncMock(return_value=DENY)))
        self.assertEqual((await run_link(bot, message, link, "tr")).detail, "quota")
        bot._handle_link.assert_not_awaited()
        self.assertEqual(self.record.call_args.kwargs["outcome"], "skipped")
        bot = make_bot(_handle_link=AsyncMock(side_effect=RuntimeError("boom")))
        with self.assertRaises(RuntimeError):
            await run_link(bot, message, link, "tr")
        self.assertEqual(self.record.call_args.kwargs["outcome"], "failure")

    def test_unpack_result_keeps_size_and_provider(self):
        result = unpack_result(("success", [], None, 123, "yt-dlp"))
        self.assertEqual((result.outcome, result.total_bytes, result.detail), ("success", 123, "yt-dlp"))
        self.assertEqual(unpack_result(None).outcome, "success")
        self.assertEqual(unpack_result("skipped").outcome, "skipped")


class Mp3Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = patch("media_bot.request_gate.REQUESTS.record", return_value=7)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def _reddit(self, post, *, nsfw=False):
        interaction = make_interaction(nsfw=nsfw)

        async def download(_link, folder, *_args, **_kwargs):
            source = Path(folder) / "a.mp4"
            source.write_bytes(b"video")
            return [source], "yt-dlp"

        async def extract(_source, target, _limit):
            target.write_bytes(b"audio")
            return True

        with patch("media_bot.reddit_post.fetch_reddit_post", AsyncMock(return_value=post)), \
                patch("media_bot.bot.reddit_adult_status",
                      AsyncMock(return_value=post.over_18 if post else None)), \
                patch("media_bot.download.download_media", side_effect=download) as fetched, \
                patch("media_bot.video_fit.extract_audio_mp3", side_effect=extract):
            await send_mp3(make_bot(), interaction, REDDIT)
        sent = [call for call in interaction.followup.send.await_args_list if "file" in call.kwargs]
        return fetched.called, bool(sent)

    def _post(self, over_18):
        return RedditPost("t", "", "x", "a", REDDIT.url, over_18=over_18)

    async def test_adult_reddit_audio_needs_an_nsfw_channel(self):
        self.assertEqual(await self._reddit(self._post(True)), (False, False))
        self.assertEqual(await self._reddit(self._post(True), nsfw=True), (True, True))

    async def test_unknown_maturity_is_refused_and_safe_post_is_sent(self):
        self.assertEqual(await self._reddit(self._post(None)), (False, False))
        self.assertEqual(await self._reddit(None), (False, False))
        self.assertEqual(await self._reddit(self._post(False)), (True, True))

    async def test_sensitive_x_audio_needs_an_nsfw_channel(self):
        link = PostLink("x", "https://x.com/i/status/1", "1")
        for post, nsfw, fetched in (({"text": "t", "sensitive": True}, False, False), (None, False, False),
                                    ({"text": "t", "sensitive": True}, True, True),
                                    ({"text": "t"}, False, True)):
            with patch("media_bot.x_card.fetch_post", AsyncMock(return_value=post)), \
                    patch("media_bot.download.download_media", AsyncMock(return_value=([], ""))) as download:
                await send_mp3(make_bot(), make_interaction(nsfw=nsfw), link)
            self.assertEqual(download.called, fetched)

    async def test_quota_and_channel_filter_apply(self):
        link = PostLink("x", "https://x.com/i/status/1", "1")
        for bot in (make_bot(user_quota=SimpleNamespace(aclaim=AsyncMock(return_value=DENY))),
                    make_bot(channel_ids={999})):
            interaction = make_interaction()
            with patch("media_bot.download.download_media", AsyncMock()) as fetched:
                await send_mp3(bot, interaction, link)
            fetched.assert_not_awaited()
            interaction.response.defer.assert_not_awaited()
            interaction.response.send_message.assert_awaited_once()

    async def test_card_button_uses_the_same_path_and_resets(self):
        button = _ExtractMp3Button(bot=make_bot(), source_url="https://x.com/i/status/1", audio_name="a.mp3")
        with patch("media_bot.mp3.send_mp3", AsyncMock(side_effect=RuntimeError("boom"))) as send:
            with self.assertRaises(RuntimeError):
                await button.callback(make_interaction())
        self.assertEqual(send.await_args.kwargs["audio_name"], "a.mp3")
        self.assertFalse(button._busy)


if __name__ == "__main__":
    unittest.main()
