import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from media_bot.cobalt import _same_instance
from media_bot.direct_providers import download_direct
from media_bot.discord_support import media_gallery_view
from media_bot.disk import disk_status
from media_bot.download import provider_order
from media_bot.errors import classify
from media_bot.highlight_state import HighlightCache
from media_bot.links import PostLink, find_links, parse_link
from media_bot.progress import ProgressReporter
from media_bot.reddit_post import _rss_post
from media_bot.request_log import RequestLog
from media_bot.spotify import SpotifyTrack, choose_match
from media_bot.video_fit import extract_audio_mp3
from media_bot.web_providers import _same_origin_url, _snapsave_decode, download_web
from tests.test_web_providers_download import FakeClient, FakeResponse


class SecurityAndBugfixTests(unittest.IsolatedAsyncioTestCase):
    def test_instagram_short_token_rejects_injection(self):
        evil_highlight = base64.urlsafe_b64encode(b"highlight:123/../../admin?x=1").decode().rstrip("=")
        evil_post = base64.urlsafe_b64encode(b"post:abc/../../etc").decode().rstrip("=")
        good_highlight = base64.urlsafe_b64encode(b"highlight:18023864549864045").decode().rstrip("=")
        self.assertIsNone(parse_link(f"https://www.instagram.com/s/{evil_highlight}"))
        self.assertIsNone(parse_link(f"https://www.instagram.com/s/{evil_post}"))
        parsed = parse_link(f"https://www.instagram.com/s/{good_highlight}")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.url, "https://www.instagram.com/stories/highlights/18023864549864045/")

    def test_vk_z_query_preserved(self):
        link = parse_link("https://vk.com/feed?z=video-12345_67890")
        self.assertIsNotNone(link)
        self.assertEqual(link.platform, "vk")
        self.assertIn("?z=video-12345_67890", link.url)

    def test_extra_nine_platforms_have_routes_and_gallery(self):
        for platform in ("pinterest", "vimeo", "twitch", "soundcloud", "tumblr", "snapchat", "loom", "vk", "bilibili"):
            with self.subTest(platform=platform):
                routes = provider_order(platform)
                self.assertIn("yt-dlp", routes)
                self.assertIn("cobalt", provider_order(platform, cobalt_enabled=True))
                view = media_gallery_view(platform, [Path("clip.mp4")], "caption", f"https://example.com/{platform}")
                self.assertIsNotNone(view)
        self.assertEqual(provider_order("pinterest")[0], "savepin")
        self.assertEqual(provider_order("vimeo")[0], "direct")
        self.assertEqual(provider_order("twitch")[0], "direct")
        self.assertEqual(provider_order("loom")[0], "direct")
        self.assertEqual(provider_order("bilibili")[0], "direct")
        self.assertEqual(provider_order("tumblr")[0], "direct")
        self.assertEqual(provider_order("snapchat")[0], "direct")

    def test_spotify_choose_match_handles_none_duration(self):
        track = SpotifyTrack("Hello World", "Artist", duration=None)
        entries = [{"id": "abcdefghijk", "title": "Artist - Hello World", "duration": 210, "channel": "Artist"}]
        self.assertEqual(choose_match(entries, track), "abcdefghijk")

    def test_disk_status_includes_ok_and_bytes(self):
        status = disk_status(Path("."))
        self.assertIn("ok", status)
        self.assertIn("free_bytes", status)
        self.assertIn("total_bytes", status)
        self.assertIsInstance(status["ok"], bool)

    def test_cobalt_same_instance_normalizes_default_ports(self):
        self.assertTrue(_same_instance("https://cobalt.example.com:443/tunnel?id=1", "https://cobalt.example.com/"))
        self.assertTrue(_same_instance("http://127.0.0.1:80/tunnel", "http://127.0.0.1/"))
        self.assertFalse(_same_instance("https://evil.example.com/tunnel", "https://cobalt.example.com/"))

    def test_turkish_error_classification(self):
        self.assertEqual(classify("YouTube bot doğrulaması istedi"), "error_bot_check")
        self.assertEqual(classify("Dosya Discord yükleme sınırını aşıyor"), "error_too_large")
        self.assertEqual(classify("Bu hesap gizli veya giriş gerektiriyor"), "error_private")
        self.assertEqual(classify("Saatlik kota doldu"), "error_rate_limit")

    def test_snapsave_decode_guards_malformed_dos(self):
        huge_part = "a" * 50
        malformed = f'eval(function(h,u,n,t,e,r){{}}("{huge_part}",1,"abcdefghij",0,5,1))'
        self.assertEqual(_snapsave_decode(malformed), malformed)

    def test_same_origin_url_blocks_ssrf(self):
        self.assertIsNone(_same_origin_url("https://savetwt.com", "http://127.0.0.1/admin"))
        self.assertIsNone(_same_origin_url("https://savetwt.com", "https://169.254.169.254/latest"))
        self.assertIsNone(_same_origin_url("https://savetwt.com", "https://savetwt.com:8080/x"))
        self.assertEqual(_same_origin_url("https://savetwt.com", "/result/123"), "https://savetwt.com/result/123")

    def test_reddit_rss_rejects_doctype_and_entity(self):
        link = PostLink("reddit", "https://www.reddit.com/r/aww/comments/abc123/", "abc123")
        xml = '<!DOCTYPE lolz [<!ENTITY lol "lol">]><feed xmlns="http://www.w3.org/2005/Atom"></feed>'
        self.assertIsNone(_rss_post(xml, link, None))

    def test_highlight_cache_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = HighlightCache(Path(tmp))
            with self.assertRaises(ValueError):
                cache._dir("../escape")

    def test_request_log_csv_neutralizes_formulas(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = RequestLog(Path(tmp) / "req.sqlite3")
            log.record(
                guild_id=1, guild_name="=CMD|' /C calc'!A0", channel_id=2,
                user_id=3, user_name="+evil", platform="x",
                url="https://x.com/i/status/12345", outcome="success", detail="-note",
            )
            csv_path = Path(tmp) / "out.csv"
            count = log.export_csv(csv_path)
            self.assertEqual(count, 1)
            text = csv_path.read_text(encoding="utf-8")
            self.assertIn("'=CMD|", text)
            self.assertIn("'+evil", text)
            self.assertIn("'-note", text)

    async def test_facebed_and_tnktok_providers(self):
        with tempfile.TemporaryDirectory() as tmp:
            fb_link = PostLink("facebook", "https://www.facebook.com/cnn/videos/10155529876156509/")
            fb_html = '<meta property="og:video" content="https://video.xx.fbcdn.net/v/clip.mp4?a=1&amp;b=2" />'
            client = FakeClient(get=lambda *a, **k: FakeResponse(text=fb_html))
            with patch("media_bot.web_providers.shared_client", return_value=client), \
                 patch("media_bot.web_providers._stream", AsyncMock(side_effect=lambda c, u, s, o, m: o.write_bytes(b"mp4") or True)):
                count, err = await download_web("facebed", fb_link, Path(tmp), 10_000_000)
            self.assertEqual(count, 1)
            self.assertEqual(err, "")

            tt_link = PostLink("tiktok", "https://www.tiktok.com/@tiktok/video/7106594312292453675")
            tt_html = '<meta property="og:video" content="https://tnktok.com/generate/video/7106594312292453675.mp4" />'
            client = FakeClient(get=lambda *a, **k: FakeResponse(text=tt_html))
            with patch("media_bot.web_providers.shared_client", return_value=client), \
                 patch("media_bot.web_providers._stream", AsyncMock(side_effect=lambda c, u, s, o, m: o.write_bytes(b"mp4") or True)):
                count, err = await download_web("tnktok", tt_link, Path(tmp), 10_000_000)
            self.assertEqual(count, 1)
            self.assertEqual(err, "")

            pin_link = PostLink("pinterest", "https://www.pinterest.com/pin/99360735500167749/")
            pin_html = '<a href="force-save.php?url=https%3A%2F%2Fv1.pinimg.com%2Fvideos%2Fmc%2F720p%2Fclip.mp4">DL</a>'
            client = FakeClient(get=lambda *a, **k: FakeResponse(text=pin_html))
            with patch("media_bot.web_providers.shared_client", return_value=client), \
                 patch("media_bot.web_providers._stream", AsyncMock(side_effect=lambda c, u, s, o, m: o.write_bytes(b"mp4") or True)):
                count, err = await download_web("savepin", pin_link, Path(tmp), 10_000_000)
            self.assertEqual(count, 1)
            self.assertEqual(err, "")

            x_link = PostLink("x", "https://x.com/i/status/1696256659889565950", "1696256659889565950")
            x_json = {"status": "ok", "data": '<div class="tw-video"><a href="https://video.twimg.com/clip.mp4">Download MP4 (720p)</a></div>'}
            client = FakeClient(post=lambda *a, **k: FakeResponse(json_data=x_json))
            with patch("media_bot.web_providers.shared_client", return_value=client), \
                 patch("media_bot.web_providers._stream", AsyncMock(side_effect=lambda c, u, s, o, m: o.write_bytes(b"mp4") or True)):
                count, err = await download_web("x2twitter", x_link, Path(tmp), 10_000_000)
            self.assertEqual(count, 1)
            self.assertEqual(err, "")

            th_link = PostLink("threads", "https://www.threads.com/@nasa/post/DaDiBxclMT9")
            th_json = {"status": "ok", "data": '<div class="download-items"><a href="https://dl.snapcdn.app/get?token=abc">Download Photo</a></div>'}
            client = FakeClient(post=lambda *a, **k: FakeResponse(json_data=th_json))
            with patch("media_bot.web_providers.shared_client", return_value=client), \
                 patch("media_bot.web_providers._stream", AsyncMock(side_effect=lambda c, u, s, o, m: o.write_bytes(b"jpg") or True)):
                count, err = await download_web("lovethreads", th_link, Path(tmp), 10_000_000)
            self.assertEqual(count, 1)
            self.assertEqual(err, "")

    async def test_direct_extractors_for_new_platforms(self):
        stream_ok = AsyncMock(side_effect=lambda c, u, s, o, m: o.write_bytes(b"mp4") or True)
        with tempfile.TemporaryDirectory() as tmp:
            # Vimeo
            vimeo_client = FakeClient(get=lambda *a, **k: FakeResponse(
                json_data={"request": {"files": {"progressive": [{"height": 720, "url": "https://vod.vimeocdn.com/v.mp4"}]}}}
            ))
            with patch("media_bot.direct_providers.shared_client", return_value=vimeo_client), \
                 patch("media_bot.direct_providers._stream", stream_ok):
                count, err = await download_direct(PostLink("vimeo", "https://vimeo.com/76979871"), Path(tmp), 10_000_000)
            self.assertEqual((count, err), (1, ""))

            # Twitch clip
            twitch_client = FakeClient(post=lambda *a, **k: FakeResponse(json_data={
                "data": {"clip": {
                    "videoQualities": [{"quality": "720", "sourceURL": "https://production.assets.clips.twitchcdn.net/c.mp4"}],
                    "playbackAccessToken": {"signature": "sig", "value": "tok"},
                }}
            }))
            with patch("media_bot.direct_providers.shared_client", return_value=twitch_client), \
                 patch("media_bot.direct_providers._stream", stream_ok):
                count, err = await download_direct(PostLink("twitch", "https://clips.twitch.tv/CoolClip"), Path(tmp), 10_000_000)
            self.assertEqual((count, err), (1, ""))

            # Loom
            loom_client = FakeClient(post=lambda *a, **k: FakeResponse(json_data={"url": "https://cdn.loom.com/sessions/video.mp4"}))
            with patch("media_bot.direct_providers.shared_client", return_value=loom_client), \
                 patch("media_bot.direct_providers._stream", stream_ok):
                count, err = await download_direct(PostLink("loom", "https://www.loom.com/share/abc123def456"), Path(tmp), 10_000_000)
            self.assertEqual((count, err), (1, ""))

            # Bilibili
            bili_responses = [
                FakeResponse(json_data={"data": {"cid": 12345}}),
                FakeResponse(json_data={"data": {"durl": [{"url": "https://upos.bilivideo.com/v.mp4"}]}}),
            ]
            bili_client = FakeClient(get=lambda *a, **k: bili_responses.pop(0))
            with patch("media_bot.direct_providers.shared_client", return_value=bili_client), \
                 patch("media_bot.direct_providers._stream", stream_ok):
                count, err = await download_direct(PostLink("bilibili", "https://www.bilibili.com/video/BV1GJ411x7h7"), Path(tmp), 10_000_000)
            self.assertEqual((count, err), (1, ""))

            # Tumblr & Snapchat
            tumblr_client = FakeClient(get=lambda *a, **k: FakeResponse(text='<video src="https://va.media.tumblr.com/v.mp4">'))
            with patch("media_bot.direct_providers.shared_client", return_value=tumblr_client), \
                 patch("media_bot.direct_providers._stream", stream_ok):
                count, err = await download_direct(PostLink("tumblr", "https://staff.tumblr.com/post/12345"), Path(tmp), 10_000_000)
            self.assertEqual((count, err), (1, ""))

            snap_client = FakeClient(get=lambda *a, **k: FakeResponse(text='<meta property="og:video" content="https://cf-st.sc-cdn.net/v.mp4">'))
            with patch("media_bot.direct_providers.shared_client", return_value=snap_client), \
                 patch("media_bot.direct_providers._stream", stream_ok):
                count, err = await download_direct(PostLink("snapchat", "https://www.snapchat.com/spotlight/W7_abc123"), Path(tmp), 10_000_000)
            self.assertEqual((count, err), (1, ""))

    def test_spoiler_link_detection(self):
        links = find_links("bak ||https://x.com/NASA/status/1845880511622103437|| ve https://streamable.com/o6xqa3")
        self.assertEqual(len(links), 2)
        self.assertTrue(links[0].spoiler)
        self.assertFalse(links[1].spoiler)
        view = media_gallery_view("x", [Path("clip.mp4")], "cap", links[0].url, spoiler=True)
        self.assertIsNotNone(view)

    async def test_progress_done_blocks_stale_edits(self):
        edits = []

        class FakeMsg:
            async def edit(self, *, content):
                edits.append(content)

        reporter = ProgressReporter(FakeMsg(), "tr", interval=0.0)
        await reporter.done(1)
        await reporter.downloading(force=True)
        self.assertEqual(len(edits), 1)

    async def test_extract_audio_mp3_passthrough_and_ffmpeg(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "song.mp3"
            dst = Path(tmp) / "out.mp3"
            src.write_bytes(b"ID3data")
            self.assertTrue(await extract_audio_mp3(src, dst, 1024))
            self.assertEqual(dst.read_bytes(), b"ID3data")


if __name__ == "__main__":
    unittest.main()
