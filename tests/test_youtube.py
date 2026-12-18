import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from media_bot.links import PostLink
from media_bot.youtube import _convert1s, _convert1s_host_ok, _yt_dlp, gendownload_options, song_filename
from media_bot.youtube_view import YoutubeChoiceView


class YoutubeTests(unittest.TestCase):
    def test_qualities_and_audio(self):
        root = "https://dl.gendownload.com/api/stream?t=abc&i="
        data = {"formats": [
            {"label": "1080p", "type": "video", "ext": "mp4", "filesize": 30, "url": root + "0"},
            {"label": "720p", "type": "video", "ext": "mp4", "filesize": 20, "url": root + "1"},
            {"label": "360p", "type": "video", "ext": "mp4", "filesize": 10, "url": root + "2"},
            {"label": "Audio", "type": "audio", "ext": "m4a", "url": root + "3"},
            {"label": "720p", "type": "video", "ext": "mp4", "url": "https://evil.test/api/stream"},
        ]}
        self.assertEqual(gendownload_options(data, "360", 25), [(root + "2", "mp4")])
        self.assertEqual(gendownload_options(data, "720", 25)[:1], [(root + "1", "mp4")])
        self.assertEqual(gendownload_options(data, "1080", 25)[:1], [(root + "1", "mp4")])
        self.assertEqual(gendownload_options(data, "mp3", 25), [(root + "3", "m4a")])

    def test_song_filename_uses_artist_and_title(self):
        self.assertEqual(song_filename("MOTIVE", "MOTIVE - LACİVERT"), "MOTIVE - LACİVERT.mp3")
        self.assertEqual(song_filename("Artist", "Song"), "Artist - Song.mp3")
        self.assertEqual(song_filename("Artist", "Song (Official Video)"), "Artist - Song.mp3")
        self.assertEqual(song_filename("Artist", "Song [Lyrics]"), "Artist - Song.mp3")
        self.assertEqual(song_filename(None, "Only Title"), "Only Title.mp3")
        self.assertEqual(song_filename(None, None, fallback="youtube"), "youtube.mp3")
        self.assertEqual(song_filename("a/b", 'c:d*e?f"g<h>i|j'), "a b - c d e f g h i j.mp3")

    def test_song_filename_is_limited(self):
        name = song_filename("Artist", "x" * 200)
        self.assertLessEqual(len(name), 94)  # 90 chars + ".mp3"
        self.assertTrue(name.endswith(".mp3"))

    def test_components_v2_prompt_has_four_buttons(self):
        class Author:
            id = 1

        class Message:
            author = Author()

        view = YoutubeChoiceView(bot=None, source_message=Message(),
                                 link=PostLink("youtube", "https://www.youtube.com/watch?v=jNQXAC9IVRw", "jNQXAC9IVRw"),
                                 title="Example")
        payload = view.to_components()
        self.assertEqual(payload[0]["type"], 17)  # Components V2 container
        rows = [item for item in payload[0]["components"] if item["type"] == 1]
        self.assertEqual([len(row["components"]) for row in rows], [1, 3])


class YoutubeDownloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_mp3_retries_403_with_another_player_client(self):
        commands = []

        async def fake_run(command, **_kwargs):
            commands.append(command)
            return (1, "HTTP Error 403: Forbidden") if len(commands) == 1 else (0, "")

        link = PostLink("youtube", "https://www.youtube.com/watch?v=TeJzEnHCIWY", "TeJzEnHCIWY")
        with tempfile.TemporaryDirectory() as temp, patch("media_bot.youtube._run", new=fake_run):
            code, _ = await _yt_dlp(link, Path(temp), "mp3", 20 * 1024 * 1024, 80 * 1024 * 1024, None)
        self.assertEqual(code, 0)
        self.assertEqual(len(commands), 2)
        self.assertNotEqual(commands[0][commands[0].index("--extractor-args") + 1],
                            commands[1][commands[1].index("--extractor-args") + 1])

    async def test_format_reserves_audio_space_without_remote_ejs_by_default(self):
        commands = []

        async def fake_run(command, **kwargs):
            commands.append(command)
            folder = kwargs.get("folder")
            if folder:
                (Path(folder) / "youtube.mp4").write_bytes(b"video")
            return 0, ""

        link = PostLink("youtube", "https://www.youtube.com/watch?v=TeJzEnHCIWY", "TeJzEnHCIWY")
        with tempfile.TemporaryDirectory() as temp, \
                patch("media_bot.youtube._run", new=fake_run), \
                patch.dict("os.environ", {"YTDLP_REMOTE_EJS": "0"}):
            await _yt_dlp(link, Path(temp), "720", 20 * 1024 * 1024, 80 * 1024 * 1024, None)
        command = commands[0]
        self.assertNotIn("--remote-components", command)
        formats = command[command.index("-f") + 1]
        self.assertIn("[filesize<15728640]", formats)
        self.assertIn("[filesize<5242880]", formats)
        self.assertIn("[height<=720]", formats)

    async def test_remote_ejs_requires_explicit_setting(self):
        commands = []

        async def fake_run(command, **kwargs):
            commands.append(command)
            folder = kwargs.get("folder")
            if folder:
                (Path(folder) / "youtube.mp4").write_bytes(b"video")
            return 0, ""

        link = PostLink("youtube", "https://www.youtube.com/watch?v=TeJzEnHCIWY", "TeJzEnHCIWY")
        with tempfile.TemporaryDirectory() as temp, \
                patch("media_bot.youtube._run", new=fake_run), \
                patch.dict("os.environ", {"YTDLP_REMOTE_EJS": "1"}):
            await _yt_dlp(link, Path(temp), "720", 20 * 1024 * 1024, 80 * 1024 * 1024, None)
        self.assertEqual(commands[0][commands[0].index("--remote-components") + 1], "ejs:github")


class _FakeStreamResponse:
    is_redirect = False
    headers = {"content-type": "audio/mpeg", "content-length": "4"}
    status_code = 200

    def raise_for_status(self):
        return None

    async def aiter_bytes(self, _size):
        yield b"data"


class _Convert1sClient:
    def __init__(self, poll_payloads):
        self.poll_payloads = list(poll_payloads)
        self.posts = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def post(self, url, **kwargs):
        self.posts.append((url, kwargs.get("json") or {}))

        class Resp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"domain": "vps-job.example.shop",
                        "statusUrl": "https://vps-job.example.shop/api/status/t?token=x"}

        return Resp()

    async def get(self, url, **kwargs):
        payload = self.poll_payloads.pop(0) if self.poll_payloads else {"status": "processing"}

        class Resp:
            def raise_for_status(self):
                return None

            def json(self):
                return payload

        return Resp()

    def stream(self, method, url, **kwargs):
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def _stream():
            yield _FakeStreamResponse()

        return _stream()


class Convert1sTests(unittest.TestCase):
    def test_host_ok_requires_declared_host(self):
        self.assertTrue(_convert1s_host_ok("vps-job.example.shop", "vps-job.example.shop"))
        self.assertFalse(_convert1s_host_ok("evil.example.shop", "vps-job.example.shop"))
        self.assertFalse(_convert1s_host_ok("sub.vps-job.example.shop", "vps-job.example.shop"))
        self.assertTrue(_convert1s_host_ok("vps-a.mmmnmmnmmmnmrnm.shop", ""))
        self.assertFalse(_convert1s_host_ok("evil.example", ""))


class Convert1sFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_mp3_poll_and_stream(self):
        from unittest.mock import AsyncMock

        link = PostLink("youtube", "https://www.youtube.com/watch?v=jNQXAC9IVRw", "jNQXAC9IVRw")
        client = _Convert1sClient([
            {"status": "processing", "progress": 40},
            {"status": "completed", "downloadUrl": "https://vps-job.example.shop/files/x/output.mp3?token=t"},
        ])
        with tempfile.TemporaryDirectory() as temp, \
                patch("media_bot.youtube.shared_client", return_value=client), \
                patch("media_bot.youtube.ensure_public_url", AsyncMock(return_value=True)), \
                patch("media_bot.youtube.asyncio.sleep", AsyncMock()):
            count, err = await _convert1s(link, Path(temp), "mp3", 10**9, 10**9)
            self.assertEqual((count, err), (1, ""))
            self.assertEqual((Path(temp) / "youtube.mp3").read_bytes(), b"data")
        self.assertEqual(client.posts[0][1]["output"]["format"], "mp3")

    async def test_untrusted_download_host_is_rejected(self):
        from unittest.mock import AsyncMock

        link = PostLink("youtube", "https://www.youtube.com/watch?v=jNQXAC9IVRw", "jNQXAC9IVRw")
        client = _Convert1sClient([
            {"status": "completed", "downloadUrl": "https://evil.example/files/x/output.mp3"},
        ])
        with tempfile.TemporaryDirectory() as temp, \
                patch("media_bot.youtube.shared_client", return_value=client), \
                patch("media_bot.youtube.ensure_public_url", AsyncMock(return_value=True)), \
                patch("media_bot.youtube.asyncio.sleep", AsyncMock()):
            count, err = await _convert1s(link, Path(temp), "mp3", 10**9, 10**9)
        self.assertEqual((count, err), (0, "uygun kalite bulunamadı"))

    async def test_failed_status_surfaces_error(self):
        from unittest.mock import AsyncMock

        link = PostLink("youtube", "https://www.youtube.com/watch?v=jNQXAC9IVRw", "jNQXAC9IVRw")
        client = _Convert1sClient([{"status": "error", "error": "unsupported url"}])
        with tempfile.TemporaryDirectory() as temp, \
                patch("media_bot.youtube.shared_client", return_value=client), \
                patch("media_bot.youtube.ensure_public_url", AsyncMock(return_value=True)), \
                patch("media_bot.youtube.asyncio.sleep", AsyncMock()):
            count, err = await _convert1s(link, Path(temp), "720", 10**9, 10**9)
        self.assertEqual((count, err), (0, "unsupported url"))


if __name__ == "__main__":
    unittest.main()
