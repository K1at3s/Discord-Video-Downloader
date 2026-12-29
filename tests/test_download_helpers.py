import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from media_bot.download import (
    DownloadError,
    _cookies,
    looks_bot_check,
    looks_private,
    media_files,
    provider_order,
    provider_skip,
    provider_variant,
)
from media_bot.links import PostLink


class DownloadHelperTests(unittest.TestCase):
    def test_looks_private_and_bot_check(self):
        self.assertTrue(looks_private("This account is private"))
        self.assertTrue(looks_private("login required"))
        self.assertFalse(looks_private("other error"))
        self.assertTrue(looks_bot_check("Sign in to confirm you're not a bot"))
        self.assertTrue(looks_bot_check("use --cookies for authentication"))
        self.assertFalse(looks_bot_check("timeout"))

    def test_provider_variant_and_order(self):
        self.assertEqual(provider_variant(PostLink("instagram", "https://www.instagram.com/stories/a/1/", None)), "story")
        self.assertEqual(provider_variant(PostLink("threads", "https://www.threads.com/@u/post/1", "1")), "post")
        self.assertEqual(provider_variant(PostLink("reddit", "https://reddit.com/r/a/comments/b/c", "b")), "")

        order = provider_order("instagram", cobalt_enabled=True, gallery_rs_enabled=True)
        self.assertIn("cobalt", order)
        self.assertIn("gallery-dl-rs", order)
        with self.assertRaises(ValueError):
            provider_order("unknown")

    def test_provider_skip_rules(self):
        self.assertTrue(provider_skip(PostLink("tiktok", "https://www.tiktok.com/@u/photo/1", "1"), "yt-dlp"))
        self.assertFalse(provider_skip(PostLink("tiktok", "https://www.tiktok.com/@u/video/1", "1"), "yt-dlp"))
        self.assertTrue(provider_skip(PostLink("reddit", "https://www.reddit.com/gallery/abc", "abc"), "yt-dlp"))
        self.assertFalse(provider_skip(PostLink("reddit", "https://www.reddit.com/r/a/comments/b/c", "b"), "yt-dlp"))
        # Douyin /note/ image posts are handled by the direct SSR extractor.
        self.assertFalse(provider_skip(PostLink("douyin", "https://www.douyin.com/note/1", None), "direct"))
        self.assertFalse(provider_skip(PostLink("douyin", "https://www.douyin.com/video/1", None), "direct"))
        self.assertTrue(provider_skip(PostLink("threads", "https://www.threads.com/t/abc", None), "threads-page"))
        self.assertFalse(provider_skip(PostLink("threads", "https://www.threads.com/@u/post/1", "1"), "threads-page"))
        self.assertFalse(provider_skip(PostLink("tiktok", "https://www.tiktok.com/@u/photo/1", "1"), "direct"))
        story = PostLink("instagram", "https://www.instagram.com/stories/user/123456/", None)
        self.assertTrue(provider_skip(story, "embed"))
        self.assertTrue(provider_skip(story, "instaloader"))
        self.assertTrue(provider_skip(story, "fastdl"))
        self.assertFalse(provider_skip(story, "indown"))
        highlight = PostLink("instagram", "https://www.instagram.com/stories/highlights/123/", None)
        self.assertTrue(provider_skip(highlight, "embed"))
        post = PostLink("instagram", "https://www.instagram.com/p/abc/", "abc")
        self.assertFalse(provider_skip(post, "embed"))
        self.assertFalse(provider_skip(post, "instaloader"))

    def test_media_files_and_cookies(self):
        tmp = Path(tempfile.mkdtemp(prefix="dlh-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        (tmp / "a.mp4").write_bytes(b"123")
        (tmp / "b.txt").write_bytes(b"123")
        (tmp / "c.mp4").write_bytes(b"1" * 20)
        files = media_files(tmp, 10)
        self.assertEqual([p.name for p in files], ["a.mp4"])
        self.assertEqual(_cookies(None), [])
        cookie = tmp / "cookies.txt"
        cookie.write_text("# Netscape HTTP Cookie File\n")
        self.assertEqual(_cookies(cookie), ["--cookies", str(cookie)])


class DownloadMediaBranchTests(unittest.IsolatedAsyncioTestCase):
    async def test_low_disk_raises(self):
        from media_bot.download import download_media

        tmp = Path(tempfile.mkdtemp(prefix="dlm-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/b/c", "b")
        with patch("media_bot.download.ensure_free_disk", side_effect=__import__("media_bot.disk", fromlist=["LowDiskError"]).LowDiskError("disk")):
            with self.assertRaises(DownloadError):
                await download_media(link, tmp, 1000)

class ExecuteProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_execute_provider_dispatch(self):
        from media_bot.download import _execute_provider
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = Path(tempfile.mkdtemp(prefix="ep-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))

        with patch("media_bot.download._yt_dlp", AsyncMock(return_value=(0, ""))):
            self.assertEqual(await _execute_provider("yt-dlp", link, tmp, 100, None, None, None, None), (0, ""))
        with patch("media_bot.download._gallery_dl", AsyncMock(return_value=(0, ""))):
            self.assertEqual(await _execute_provider("gallery-dl", link, tmp, 100, None, None, None, None), (0, ""))
        with patch("media_bot.download._instaloader", AsyncMock(return_value=(0, ""))):
            self.assertEqual(await _execute_provider("instaloader", link, tmp, 100, None, None, None, None), (0, ""))
        with patch("media_bot.download._you_get", AsyncMock(return_value=(0, ""))):
            self.assertEqual(await _execute_provider("you-get", link, tmp, 100, None, None, None, None), (0, ""))
        with patch("media_bot.download._gallery_rs", AsyncMock(return_value=(0, ""))):
            self.assertEqual(await _execute_provider("gallery-dl-rs", link, tmp, 100, None, None, None, tmp), (0, ""))
        with patch("media_bot.download.download_direct", AsyncMock(return_value=(1, "no"))):
            self.assertEqual(await _execute_provider("direct", link, tmp, 100, None, None, None, None), (0, "no"))
        with patch("media_bot.download.download_gendownload", AsyncMock(return_value=(2, ""))):
            self.assertEqual(await _execute_provider("gendownload", link, tmp, 100, None, None, None, None), (0, ""))
        with patch("media_bot.download.download_vxtwitter", AsyncMock(return_value=(0, "x"))):
            self.assertEqual(await _execute_provider("vxtwitter", link, tmp, 100, None, None, None, None), (1, "x"))
        with patch("media_bot.download.download_indownio", AsyncMock(return_value=(1, ""))):
            self.assertEqual(await _execute_provider("indownio", link, tmp, 100, None, None, None, None), (0, ""))
        with patch("media_bot.download.download_web", AsyncMock(return_value=(0, "e"))):
            self.assertEqual(await _execute_provider("indown", link, tmp, 100, None, None, None, None), (1, "e"))
        with patch("media_bot.download.download_cobalt", AsyncMock(return_value=(1, ""))):
            self.assertEqual(await _execute_provider("cobalt", link, tmp, 100, None, "http://c", None, None), (0, ""))

        # timeout branches
        async def slow(*a, **k):
            await asyncio.sleep(10)

        async def fake_wait_for(coro, *a, **k):
            coro.close()
            raise asyncio.TimeoutError

        for name, target_name in [
            ("direct", "media_bot.download.download_direct"),
            ("gendownload", "media_bot.download.download_gendownload"),
            ("vxtwitter", "media_bot.download.download_vxtwitter"),
            ("indownio", "media_bot.download.download_indownio"),
            ("indown", "media_bot.download.download_web"),
            ("cobalt", "media_bot.download.download_cobalt"),
        ]:
            args = (link, tmp, 100, None, "http://c", None, None) if name == "cobalt" else (link, tmp, 100, None, None, None, None)
            with patch(target_name, side_effect=slow), patch("media_bot.download.asyncio.wait_for", side_effect=fake_wait_for):
                code, _ = await _execute_provider(name, *args)
                self.assertEqual(code, -1)


class RunAndProviderWrapperTests(unittest.IsolatedAsyncioTestCase):
    async def test_provider_wrappers_call_run(self):
        from media_bot.download import _gallery_dl, _gallery_rs, _instaloader, _you_get, _yt_dlp
        tmp = Path(tempfile.mkdtemp(prefix="pw-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        link = PostLink("instagram", "https://www.instagram.com/p/abc/", "abc")
        with patch("media_bot.download._run", AsyncMock(return_value=(0, "ok"))) as run:
            self.assertEqual(await _yt_dlp(link, tmp, 1000, None), (0, "ok"))
            self.assertEqual(await _gallery_dl(link, tmp, 1000, None), (0, "ok"))
            self.assertEqual(await _instaloader(link, tmp, 1000, None), (0, "ok"))
            self.assertEqual(await _you_get(link, tmp, 1000), (0, "ok"))
            self.assertEqual(await _gallery_rs(link, tmp, 1000, None, tmp / "grs.exe"), (0, "ok"))
            self.assertGreaterEqual(run.await_count, 5)

        # threads yt-dlp uses --yes-playlist
        tlink = PostLink("threads", "https://www.threads.com/@u/post/ABC", "ABC")
        with patch("media_bot.download._run", AsyncMock(return_value=(0, ""))) as run:
            await _yt_dlp(tlink, tmp, 1000, tmp / "cookies.txt")
            cmd = run.await_args.args[0]
            self.assertIn("--yes-playlist", cmd)

    async def test_run_success_timeout_and_cancel(self):
        from media_bot.download import _run
        tmp = Path(tempfile.mkdtemp(prefix="run-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))

        class Proc:
            def __init__(self, rc=0, stderr=b"err", wait_steps=0):
                self.returncode = rc
                self._stderr = stderr
                self.killed = False
                self.wait_steps = wait_steps
            async def communicate(self):
                for _ in range(self.wait_steps):
                    await asyncio.sleep(0)
                self.returncode = self.returncode if self.returncode is not None else 0
                return b"", self._stderr
            def kill(self):
                self.killed = True

        proc = Proc(rc=0, stderr=b"hello")
        with patch("media_bot.download.asyncio.create_subprocess_exec", AsyncMock(return_value=proc)):
            code, err = await _run(["echo"], timeout=5)
        self.assertEqual(code, 0)
        self.assertIn("hello", err)

        # timeout
        async def never_done():
            fut = asyncio.get_running_loop().create_future()
            return await fut
        proc2 = Proc(rc=None)
        # Like a real process: the output only ends once it is killed.
        killed = asyncio.Event()
        async def comm():
            await killed.wait()
            return b"", b"late"
        proc2.communicate = comm
        proc2.kill = killed.set
        real_wait_for = asyncio.wait_for
        calls = {"n": 0}
        async def fake_wait_for(awaitable, timeout):
            calls["n"] += 1
            if calls["n"] == 1:
                raise asyncio.TimeoutError
            return await real_wait_for(awaitable, timeout=timeout)
        with patch("media_bot.download.asyncio.create_subprocess_exec", AsyncMock(return_value=proc2)), \
             patch("media_bot.download.asyncio.wait_for", side_effect=fake_wait_for), \
             patch("media_bot.download.asyncio.get_running_loop") as grl:
            loop = asyncio.get_running_loop()
            grl.return_value = loop
            # make deadline already passed on second check
            orig_time = loop.time
            times = iter([0.0, 10.0, 10.0, 10.0])
            loop.time = lambda: next(times, 10.0)
            try:
                code, err = await _run(["x"], timeout=1)
            finally:
                loop.time = orig_time
        self.assertEqual(code, -1)


    async def test_run_max_total_bytes(self):
        from media_bot.download import _run
        tmp = Path(tempfile.mkdtemp(prefix="run2-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        (tmp / "big.bin").write_bytes(b"x" * 200)

        class Proc:
            returncode = None
            killed = False
            async def communicate(self):
                for _ in range(200):
                    if self.killed:
                        self.returncode = -9
                        return b"", b"big"
                    await asyncio.sleep(0.01)
                self.returncode = -9
                return b"", b"big"
            def kill(self):
                self.killed = True

        proc = Proc()
        real_wait_for = asyncio.wait_for
        calls = {"n": 0}
        async def fake_wait_for(awaitable, timeout):
            calls["n"] += 1
            if calls["n"] == 1:
                raise asyncio.TimeoutError
            return await real_wait_for(awaitable, timeout=timeout)
        with patch("media_bot.download.asyncio.create_subprocess_exec", AsyncMock(return_value=proc)), \
             patch("media_bot.download.asyncio.wait_for", side_effect=fake_wait_for):
            code, err = await _run(["x"], timeout=10, folder=tmp, max_total_bytes=10)
        self.assertEqual(code, -1)
        self.assertIn("sınır", err.lower())

    async def test_run_cancelled_kills_proc(self):
        from media_bot.download import _run
        import asyncio as aio

        class Proc:
            returncode = None
            killed = False
            def __init__(self):
                self.ended = aio.Event()
            async def communicate(self):
                try:
                    await self.ended.wait()
                except aio.CancelledError:
                    self.returncode = -9
                    raise
                return b"", b""
            def kill(self):
                self.killed = True
                self.ended.set()

        proc = Proc()
        with patch("media_bot.download.asyncio.create_subprocess_exec", AsyncMock(return_value=proc)):
            task = aio.create_task(_run(["x"], timeout=10))
            await aio.sleep(0.05)
            task.cancel()
            with self.assertRaises(aio.CancelledError):
                await task
        self.assertTrue(proc.killed)

    async def test_instaloader_and_gallery_rs_with_cookie(self):
        from media_bot.download import _instaloader, _gallery_rs
        from media_bot.links import PostLink
        import tempfile
        from pathlib import Path
        tmp = Path(tempfile.mkdtemp())
        jar = tmp / "cookies.txt"
        jar.write_text("# Netscape HTTP Cookie File\n.example.com\tTRUE\t/\tTRUE\t0\ta\tb\n")
        link = PostLink("instagram", "https://www.instagram.com/p/abc123/", "abc123")
        with patch("media_bot.download._run", AsyncMock(return_value=(0, ""))) as run:
            code, _ = await _instaloader(link, tmp, 1000, jar)
            self.assertEqual(code, 0)
            cmd = run.call_args[0][0]
            self.assertIn("--cookiefile", cmd)
        exe = tmp / "gallery-rs.exe"
        exe.write_bytes(b"")
        with patch("media_bot.download._run", AsyncMock(return_value=(0, ""))) as run:
            code, _ = await _gallery_rs(link, tmp, 1000, jar, exe)
            self.assertEqual(code, 0)
            cmd = run.call_args[0][0]
            self.assertIn("-C", cmd)

    async def test_run_cancelled_after_process_done(self):
        from media_bot.download import _run
        import asyncio as aio

        class Proc:
            returncode = 0
            killed = False
            async def communicate(self):
                return b"", b"done"
            def kill(self):
                self.killed = True

        # simulate cancellation path where returncode already set: 123->125
        proc = Proc()
        async def fake_wait_for(awaitable, timeout=None):
            # cancel the task during wait
            raise aio.CancelledError()

        with patch("media_bot.download.asyncio.create_subprocess_exec", AsyncMock(return_value=proc)), \
             patch("media_bot.download.asyncio.wait_for", side_effect=fake_wait_for), \
             patch("media_bot.download.asyncio.shield", side_effect=lambda x: x):
            with self.assertRaises(aio.CancelledError):
                await _run(["x"], timeout=10)
        self.assertFalse(proc.killed)

    async def test_run_size_check_oserror(self):
        from media_bot.download import _run
        import asyncio as aio
        import tempfile

        class Proc:
            returncode = None
            async def communicate(self):
                await aio.sleep(1.5)
                self.returncode = 0
                return b"", b""
            def kill(self):
                self.returncode = -9

        proc = Proc()
        folder = Path(tempfile.mkdtemp())
        (folder / "f.bin").write_bytes(b"x")

        real_rglob = Path.rglob
        def bad_rglob(self, pattern):
            if self == folder:
                raise OSError("boom")
            return real_rglob(self, pattern)

        with patch("media_bot.download.asyncio.create_subprocess_exec", AsyncMock(return_value=proc)), \
             patch.object(Path, "rglob", bad_rglob):
            code, err = await _run(["x"], timeout=5, folder=folder, max_total_bytes=10)
        # should complete (OSError caught -> total=0), not hit size limit
        self.assertEqual(code, 0)

    async def test_run_size_limit_exceeded(self):
        from media_bot.download import _run
        import asyncio as aio
        import tempfile

        class Proc:
            returncode = None
            killed = False
            def __init__(self):
                self.ended = aio.Event()
            async def communicate(self):
                await self.ended.wait()
                return b"", b""
            def kill(self):
                self.killed = True
                self.ended.set()
                self.returncode = -9

        proc = Proc()
        folder = Path(tempfile.mkdtemp())
        (folder / "big.bin").write_bytes(b"x" * 200)

        with patch("media_bot.download.asyncio.create_subprocess_exec", AsyncMock(return_value=proc)):
            code, err = await _run(["x"], timeout=10, folder=folder, max_total_bytes=10)
        self.assertEqual(code, -1)
        self.assertIn("sınırı", err)
        self.assertTrue(proc.killed)
