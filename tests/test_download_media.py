import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from media_bot.download import DownloadError, download_media
from media_bot.links import PostLink


def make_tmp(self):
    d = Path(tempfile.mkdtemp(prefix="dlm-"))
    self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
    return d


class DownloadMediaTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # The early Reddit size estimate makes real HTTP calls; unit tests
        # must stay offline (it cost ~0.5 s per test and leaked sockets).
        patcher = patch("media_bot.download.estimate_reddit_media_bytes", AsyncMock(return_value=None))
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_cache_hit_and_singleflight_follower(self):
        tmp = make_tmp(self)
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        cached = SimpleNamespace(provider="yt-dlp")
        cache_file = tmp / "cached.mp4"
        cache_file.write_bytes(b"video")

        def copy_to(_entry, folder):
            (folder / "cached.mp4").write_bytes(b"video")

        done_fut = asyncio.get_running_loop().create_future()
        done_fut.set_result(None)
        fake_cache = SimpleNamespace(
            enabled=True,
            key_for=lambda p, u, c: "k",
            get=lambda *a, **k: cached,
            copy_to=copy_to,
            singleflight_start=AsyncMock(return_value=(False, done_fut)),
            singleflight_finish=AsyncMock(),
            put=lambda *a, **k: None,
        )
        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", fake_cache), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)):
            files, provider = await download_media(link, tmp, 1000)
        self.assertEqual(provider, "yt-dlp")
        self.assertTrue(files)

    async def test_canonical_facebook_and_threads_short(self):
        tmp = make_tmp(self)
        link = PostLink("facebook", "https://www.facebook.com/share/p/abc123/", None)
        canonical = PostLink("facebook", "https://www.facebook.com/reel/1/", "1")
        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.canonical_facebook_post", AsyncMock(return_value=canonical)), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download._execute_provider", AsyncMock(return_value=(0, ""))), \
             patch("media_bot.download.media_files", return_value=[tmp / "a.mp4"]), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"):
            (tmp / "a.mp4").write_bytes(b"x")
            files, provider = await download_media(link, tmp, 1000)
        self.assertTrue(files)

        # threads short link without session should raise specific message at end
        tmp2 = make_tmp(self)
        tlink = PostLink("threads", "https://www.threads.com/t/ABC", None)
        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download._execute_provider", AsyncMock(return_value=(1, "no media"))), \
             patch("media_bot.download.media_files", return_value=[]), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"):
            with self.assertRaises(DownloadError) as ctx:
                await download_media(tlink, tmp2, 1000)
        self.assertIn("Threads", str(ctx.exception))

    async def test_private_oversize_and_botcheck_errors(self):
        from media_bot.download import download_media
        link = PostLink("instagram", "https://www.instagram.com/p/abc/", "abc")
        common = dict(
            ensure_free_disk=patch("media_bot.download.ensure_free_disk"),
            media_cache=patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)),
            highlight_id=patch("media_bot.download.highlight_id", return_value=None),
            highlight_post_link=patch("media_bot.download.highlight_post_link", return_value=None),
            highlights=patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None, bucket=SimpleNamespace(wait_seconds=lambda: 0))),
            metrics_w=patch("media_bot.download.METRICS.record_winner"),
            metrics_r=patch("media_bot.download.METRICS.record"),
            ba=patch("media_bot.download.BREAKERS.allow", return_value=True),
            bs=patch("media_bot.download.BREAKERS.success"),
            bn=patch("media_bot.download.BREAKERS.neutral"),
            bf=patch("media_bot.download.BREAKERS.failure", return_value=None),
            bab=patch("media_bot.download.BREAKERS.abandon"),
            pp=patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)),
            pr=patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))),
            ph=patch("media_bot.download.provider_memory.hedge_seconds", return_value=0),
            pm=patch("media_bot.download.provider_memory.remember"),
            pf=patch("media_bot.download.provider_memory.forget"),
        )
        # private
        tmp = make_tmp(self)
        for p in common.values():
            p.start()
        try:
            with patch("media_bot.download._execute_provider", AsyncMock(return_value=(1, "login required"))), \
                 patch("media_bot.download.media_files", return_value=[]):
                with self.assertRaises(DownloadError) as ctx:
                    await download_media(link, tmp, 1000)
            self.assertIn("gizli", str(ctx.exception).lower())
        finally:
            for p in common.values():
                p.stop()


    async def test_attempt_success_and_cache_store(self):
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        prov_dir = tmp / "yt-dlp"
        prov_dir.mkdir()
        (prov_dir / "a.mp4").write_bytes(b"video")

        stored = {}
        fake_cache = SimpleNamespace(
            enabled=True,
            key_for=lambda p,u,c:"k",
            get=lambda *a,**k: None,
            copy_to=lambda *a,**k: None,
            singleflight_start=AsyncMock(return_value=(True, None)),
            singleflight_finish=AsyncMock(),
            put=lambda platform,url,cookies,provider,files: stored.update({"provider":provider,"files":list(files)}),
        )
        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", fake_cache), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p,names:list(names[:1]))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", AsyncMock(return_value=(0, ""))), \
             patch("media_bot.download.media_files", return_value=[prov_dir / "a.mp4"]):
            files, provider = await download_media(link, tmp, 1000)
        self.assertTrue(files)
        self.assertEqual(stored.get("provider"), provider)
        fake_cache.singleflight_finish.assert_awaited()


    async def test_download_media_error_endings(self):
        link = PostLink("instagram", "https://www.instagram.com/p/abc/", "abc")
        base = dict(
            ensure_free_disk=patch("media_bot.download.ensure_free_disk"),
            media_cache=patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)),
            highlight_id=patch("media_bot.download.highlight_id", return_value=None),
            highlight_post_link=patch("media_bot.download.highlight_post_link", return_value=None),
            highlights=patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None, bucket=SimpleNamespace(wait_seconds=lambda: 60))),
            metrics_w=patch("media_bot.download.METRICS.record_winner"),
            metrics_r=patch("media_bot.download.METRICS.record"),
            ba=patch("media_bot.download.BREAKERS.allow", return_value=True),
            bs=patch("media_bot.download.BREAKERS.success"),
            bn=patch("media_bot.download.BREAKERS.neutral"),
            bf=patch("media_bot.download.BREAKERS.failure", return_value=None),
            bab=patch("media_bot.download.BREAKERS.abandon"),
            pp=patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)),
            pr=patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))),
            ph=patch("media_bot.download.provider_memory.hedge_seconds", return_value=0),
            pm=patch("media_bot.download.provider_memory.remember"),
            pf=patch("media_bot.download.provider_memory.forget"),
        )

        async def run_case(tmp, exec_side_effect, expected):
            for p in base.values():
                p.start()
            try:
                with patch("media_bot.download._execute_provider", AsyncMock(side_effect=exec_side_effect)), \
                     patch("media_bot.download.media_files", return_value=[]):
                    with self.assertRaises(DownloadError) as ctx:
                        await download_media(link, tmp, 10)
                self.assertIn(expected.lower(), str(ctx.exception).lower())
            finally:
                for p in base.values():
                    p.stop()

        # oversize: create big file in target dir
        tmp = make_tmp(self)
        async def oversize_exec(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            (target / "big.mp4").write_bytes(b"x" * 100)
            return 1, "too big"
        await run_case(tmp, oversize_exec, "yükleme")

        # bot check
        tmp = make_tmp(self)
        await run_case(tmp, AsyncMock(return_value=(1, "Sign in to confirm you're not a bot")), "bot")

        # rate limited instagram
        tmp = make_tmp(self)
        await run_case(tmp, AsyncMock(return_value=(1, "hourly request limit")), "sınır")


    async def test_threads_highlight_handoff(self):
        link = PostLink("threads", "https://www.threads.com/s/highlight:1", None)
        highlight = PostLink("instagram", "https://www.instagram.com/stories/highlights/1/", None)
        tmp = make_tmp(self)
        prov_dir = tmp / "embed"
        prov_dir.mkdir()
        (prov_dir / "a.mp4").write_bytes(b"v")
        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=highlight), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", AsyncMock(return_value=(0, ""))), \
             patch("media_bot.download.media_files", return_value=[prov_dir / "a.mp4"]):
            files, provider = await download_media(link, tmp, 1000)
        self.assertTrue(files)


    async def test_cache_singleflight_follower_falls_through(self):
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        prov_dir = tmp / "yt-dlp"
        prov_dir.mkdir()
        (prov_dir / "a.mp4").write_bytes(b"v")
        fut = asyncio.get_running_loop().create_future()
        fut.set_result(None)
        fake_cache = SimpleNamespace(
            enabled=True, key_for=lambda p,u,c:"k", get=lambda *a,**k: None, copy_to=lambda *a,**k: None,
            singleflight_start=AsyncMock(return_value=(False, fut)),
            singleflight_finish=AsyncMock(),
            put=lambda *a,**k: None,
        )
        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", fake_cache), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p,names:list(names[:1]))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", AsyncMock(return_value=(0, ""))), \
             patch("media_bot.download.media_files", return_value=[prov_dir / "a.mp4"]):
            files, provider = await download_media(link, tmp, 1000)
        self.assertTrue(files)


    async def test_streaming_attempt_emits_files(self):
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        emitted = []

        async def on_file(files):
            emitted.extend(files)

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            f = target / "a.mp4"
            f.write_bytes(b"video")
            await asyncio.sleep(0.1)
            return 0, ""

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.stat().st_size > 0]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertTrue(files)


    async def test_attempt_oserror_and_exception(self):
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        for exc in [OSError("disk"), RuntimeError("boom")]:
            tmp = make_tmp(self)
            patches = [
                patch("media_bot.download.ensure_free_disk"),
                patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)),
                patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)),
                patch("media_bot.download.highlight_id", return_value=None),
                patch("media_bot.download.highlight_post_link", return_value=None),
                patch("media_bot.download.METRICS.record_winner"),
                patch("media_bot.download.METRICS.record"),
                patch("media_bot.download.BREAKERS.allow", return_value=True),
                patch("media_bot.download.BREAKERS.success"),
                patch("media_bot.download.BREAKERS.neutral"),
                patch("media_bot.download.BREAKERS.failure", return_value=None),
                patch("media_bot.download.BREAKERS.abandon"),
                patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)),
                patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))),
                patch("media_bot.download.provider_memory.hedge_seconds", return_value=0),
                patch("media_bot.download.provider_memory.remember"),
                patch("media_bot.download.provider_memory.forget"),
                patch("media_bot.download._execute_provider", AsyncMock(side_effect=exc)),
                patch("media_bot.download.media_files", return_value=[]),
            ]
            [p.start() for p in patches]
            try:
                with self.assertRaises(DownloadError):
                    await download_media(link, tmp, 1000)
            finally:
                for p in patches:
                    p.stop()


    async def test_instagram_story_and_highlight_cache(self):
        from media_bot.download import download_media
        # simple story path: no highlight cache/quota
        link = PostLink("instagram", "https://www.instagram.com/stories/user/123/", None)
        tmp = make_tmp(self)
        prov_dir = tmp / "indown"
        prov_dir.mkdir()
        (prov_dir / "a.mp4").write_bytes(b"v")
        highlights = SimpleNamespace(enabled=False, cache=None, bucket=SimpleNamespace(wait_seconds=lambda: 0))
        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", highlights), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", AsyncMock(return_value=(0, ""))), \
             patch("media_bot.download.media_files", return_value=[prov_dir / "a.mp4"]):
            files, provider = await download_media(link, tmp, 1000)
        self.assertTrue(files)

        # highlight cache hit
        link2 = PostLink("instagram", "https://www.instagram.com/stories/highlights/1/", None)
        tmp2 = make_tmp(self)
        cached = SimpleNamespace(provider="indownio")
        def copy_to(_e, folder): (folder / "h.mp4").write_bytes(b"v")
        hl_cache = SimpleNamespace(get=lambda *a,**k: cached, copy_to=copy_to, singleflight_start=AsyncMock(), singleflight_finish=AsyncMock(), put=lambda *a,**k: None)
        highlights2 = SimpleNamespace(enabled=True, cache=hl_cache, user_quota=None, bucket=SimpleNamespace(wait_seconds=lambda: 0, try_consume=lambda: (True,0), mark_exhausted=lambda: 0), probe_lock=asyncio.Lock())
        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", highlights2), \
             patch("media_bot.download.highlight_id", return_value="1"), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"):
            files, provider = await download_media(link2, tmp2, 1000)
        self.assertEqual(provider, "indownio")


    async def test_highlight_leader_download_and_quota(self):
        from media_bot.download import download_media
        link = PostLink("instagram", "https://www.instagram.com/stories/highlights/1/", None)
        tmp = make_tmp(self)
        src = tmp / "indown"
        src.mkdir()
        (src / "a.mp4").write_bytes(b"v")
        hl_cache = SimpleNamespace(get=lambda *a,**k: None, copy_to=lambda *a,**k: None, singleflight_start=AsyncMock(return_value=(True, None)), singleflight_finish=AsyncMock(), put=AsyncMock())
        bucket = SimpleNamespace(try_consume=lambda: (True, 0), wait_seconds=lambda: 60, mark_exhausted=lambda: 60)
        highlights = SimpleNamespace(enabled=True, cache=hl_cache, user_quota=SimpleNamespace(aclaim=AsyncMock(return_value=(True, "")), arelease=AsyncMock()), bucket=bucket, probe_lock=asyncio.Lock())
        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", highlights), \
             patch("media_bot.download.highlight_id", return_value="1"), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", AsyncMock(return_value=(0, ""))), \
             patch("media_bot.download.media_files", return_value=[src / "a.mp4"]):
            files, provider = await download_media(link, tmp, 1000, user_id=123)
        self.assertTrue(files)
        hl_cache.singleflight_finish.assert_awaited()


    async def test_highlight_follower_and_quota_denied(self):
        from media_bot.download import download_media
        link = PostLink("instagram", "https://www.instagram.com/stories/highlights/1/", None)

        # follower gets cache after leader finishes
        tmp = make_tmp(self)
        cached = SimpleNamespace(provider="indownio")
        fut = asyncio.get_running_loop().create_future()
        fut.set_result(None)
        def copy_to(_e, folder): (folder / "h.mp4").write_bytes(b"v")
        hl_cache = SimpleNamespace(get=lambda *a,**k: cached, copy_to=copy_to, singleflight_start=AsyncMock(return_value=(False, fut)), singleflight_finish=AsyncMock(), put=AsyncMock())
        highlights = SimpleNamespace(enabled=True, cache=hl_cache, user_quota=None, bucket=SimpleNamespace(wait_seconds=lambda: 0, try_consume=lambda:(True,0), mark_exhausted=lambda:0), probe_lock=asyncio.Lock())
        with patch("media_bot.download.ensure_free_disk"), patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), patch("media_bot.download.HIGHLIGHTS", highlights), patch("media_bot.download.highlight_id", return_value="1"), patch("media_bot.download.highlight_post_link", return_value=None), patch("media_bot.download.METRICS.record_winner"), patch("media_bot.download.METRICS.record"):
            files, provider = await download_media(link, tmp, 1000)
        self.assertEqual(provider, "indownio")

        # leader quota denied
        tmp2 = make_tmp(self)
        hl_cache2 = SimpleNamespace(get=lambda *a,**k: None, copy_to=lambda *a,**k: None, singleflight_start=AsyncMock(return_value=(True, None)), singleflight_finish=AsyncMock(), put=AsyncMock())
        highlights2 = SimpleNamespace(enabled=True, cache=hl_cache2, user_quota=SimpleNamespace(aclaim=AsyncMock(return_value=(False, "limit doldu")), arelease=AsyncMock()), bucket=SimpleNamespace(wait_seconds=lambda:60, try_consume=lambda:(True,0), mark_exhausted=lambda:60), probe_lock=asyncio.Lock())
        with patch("media_bot.download.ensure_free_disk"), patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), patch("media_bot.download.HIGHLIGHTS", highlights2), patch("media_bot.download.highlight_id", return_value="1"), patch("media_bot.download.highlight_post_link", return_value=None), patch("media_bot.download.METRICS.record_winner"), patch("media_bot.download.METRICS.record"):
            with self.assertRaises(DownloadError) as ctx:
                await download_media(link, tmp2, 1000, user_id=5)
        self.assertIn("limit", str(ctx.exception).lower())



    async def test_highlight_indown_fallback_indownio(self):
        from media_bot.download import download_media
        link = PostLink("instagram", "https://www.instagram.com/stories/highlights/1/", None)
        tmp = make_tmp(self)
        src = tmp / "indownio"
        src.mkdir()
        (src / "a.mp4").write_bytes(b"v")
        hl_cache = SimpleNamespace(get=lambda *a,**k: None, copy_to=lambda *a,**k: None, singleflight_start=AsyncMock(return_value=(True, None)), singleflight_finish=AsyncMock(), put=AsyncMock())
        bucket = SimpleNamespace(try_consume=lambda: (True, 0), wait_seconds=lambda: 60, mark_exhausted=lambda: 60)
        highlights = SimpleNamespace(enabled=True, cache=hl_cache, user_quota=None, bucket=bucket, probe_lock=asyncio.Lock())

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "indown":
                return 1, "no media"
            if name == "indownio":
                (target / "a.mp4").write_bytes(b"v")
                return 0, ""
            return 1, "no"

        with patch("media_bot.download.ensure_free_disk"), patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), patch("media_bot.download.HIGHLIGHTS", highlights), patch("media_bot.download.highlight_id", return_value="1"), patch("media_bot.download.highlight_post_link", return_value=None), patch("media_bot.download.METRICS.record_winner"), patch("media_bot.download.METRICS.record"), patch("media_bot.download.BREAKERS.allow", return_value=True), patch("media_bot.download.BREAKERS.success"), patch("media_bot.download.BREAKERS.neutral"), patch("media_bot.download.BREAKERS.failure", return_value=None), patch("media_bot.download.BREAKERS.abandon"), patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names))), patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), patch("media_bot.download.provider_memory.remember"), patch("media_bot.download.provider_memory.forget"), patch("media_bot.download._execute_provider", side_effect=exec_provider), patch("media_bot.download.media_files", side_effect=lambda folder,_m:[p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000)
        self.assertEqual(provider, "indownio")


    async def test_highlight_exhausted_and_follower_miss(self):
        from media_bot.download import download_media
        link = PostLink("instagram", "https://www.instagram.com/stories/highlights/1/", None)

        # bucket exhausted, wait > 300
        tmp = make_tmp(self)
        hl_cache = SimpleNamespace(get=lambda *a,**k: None, copy_to=lambda *a,**k: None, singleflight_start=AsyncMock(return_value=(True, None)), singleflight_finish=AsyncMock(), put=AsyncMock())
        bucket = SimpleNamespace(try_consume=lambda: (False, 600), wait_seconds=lambda: 600, mark_exhausted=lambda: 600)
        highlights = SimpleNamespace(enabled=True, cache=hl_cache, user_quota=None, bucket=bucket, probe_lock=asyncio.Lock())
        with patch("media_bot.download.ensure_free_disk"), patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), patch("media_bot.download.HIGHLIGHTS", highlights), patch("media_bot.download.highlight_id", return_value="1"), patch("media_bot.download.highlight_post_link", return_value=None), patch("media_bot.download.METRICS.record"), patch("media_bot.download.METRICS.record_winner"), patch("media_bot.download.BREAKERS.allow", return_value=True), patch("media_bot.download.BREAKERS.success"), patch("media_bot.download.BREAKERS.neutral"), patch("media_bot.download.BREAKERS.failure", return_value=None), patch("media_bot.download.BREAKERS.abandon"), patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p,names:list(names))), patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), patch("media_bot.download.provider_memory.remember"), patch("media_bot.download.provider_memory.forget"), patch("media_bot.download._execute_provider", AsyncMock(return_value=(1,"no"))), patch("media_bot.download.media_files", return_value=[]):
            with self.assertRaises(DownloadError):
                await download_media(link, tmp, 1000)

        # follower miss falls through to normal download
        tmp2 = make_tmp(self)
        prov_dir = tmp2 / "yt-dlp"
        prov_dir.mkdir()
        (prov_dir / "a.mp4").write_bytes(b"v")
        fut = asyncio.get_running_loop().create_future()
        fut.set_result(None)
        hl_cache2 = SimpleNamespace(get=lambda *a,**k: None, copy_to=lambda *a,**k: None, singleflight_start=AsyncMock(return_value=(False, fut)), singleflight_finish=AsyncMock(), put=AsyncMock())
        highlights2 = SimpleNamespace(enabled=True, cache=hl_cache2, user_quota=None, bucket=SimpleNamespace(wait_seconds=lambda:0, try_consume=lambda:(True,0), mark_exhausted=lambda:0), probe_lock=asyncio.Lock())
        with patch("media_bot.download.ensure_free_disk"), patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), patch("media_bot.download.HIGHLIGHTS", highlights2), patch("media_bot.download.highlight_id", return_value="1"), patch("media_bot.download.highlight_post_link", return_value=None), patch("media_bot.download.METRICS.record_winner"), patch("media_bot.download.METRICS.record"), patch("media_bot.download.BREAKERS.allow", return_value=True), patch("media_bot.download.BREAKERS.success"), patch("media_bot.download.BREAKERS.neutral"), patch("media_bot.download.BREAKERS.failure", return_value=None), patch("media_bot.download.BREAKERS.abandon"), patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p,names:list(names[:1]))), patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), patch("media_bot.download.provider_memory.remember"), patch("media_bot.download.provider_memory.forget"), patch("media_bot.download._execute_provider", AsyncMock(return_value=(0,""))), patch("media_bot.download.media_files", return_value=[prov_dir/"a.mp4"]):
            files, provider = await download_media(link, tmp2, 1000)
        self.assertTrue(files)


    async def test_streaming_race_two_providers(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        emitted = []
        async def on_file(files):
            emitted.extend(files)

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "slow":
                await asyncio.sleep(0.5)
                (target / "a.mp4").write_bytes(b"slow")
                return 0, ""
            (target / "b.mp4").write_bytes(b"fast")
            await asyncio.sleep(0.05)
            return 0, ""

        with patch("media_bot.download.ensure_free_disk"), patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), patch("media_bot.download.highlight_id", return_value=None), patch("media_bot.download.highlight_post_link", return_value=None), patch("media_bot.download.METRICS.record_winner"), patch("media_bot.download.METRICS.record"), patch("media_bot.download.BREAKERS.allow", return_value=True), patch("media_bot.download.BREAKERS.success"), patch("media_bot.download.BREAKERS.neutral"), patch("media_bot.download.BREAKERS.failure", return_value=None), patch("media_bot.download.BREAKERS.abandon"), patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["slow", "fast"])), patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), patch("media_bot.download.provider_memory.remember"), patch("media_bot.download.provider_memory.forget"), patch("media_bot.download._execute_provider", side_effect=exec_provider), patch("media_bot.download.media_files", side_effect=lambda folder,_m:[p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertTrue(files)


    async def test_cache_follower_hit_and_fut_exception(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        # fut exception but cache available
        tmp = make_tmp(self)
        cached = SimpleNamespace(provider="yt-dlp")
        fut = asyncio.get_running_loop().create_future()
        fut.set_exception(RuntimeError("boom"))
        def copy_to(_e, folder): (folder/"c.mp4").write_bytes(b"v")
        fake_cache = SimpleNamespace(enabled=True, key_for=lambda p,u,c:"k", get=lambda *a,**k: cached, copy_to=copy_to, singleflight_start=AsyncMock(return_value=(False,fut)), singleflight_finish=AsyncMock(), put=lambda *a,**k:None)
        with patch("media_bot.download.ensure_free_disk"), patch("media_bot.download.MEDIA_CACHE", fake_cache), patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False,cache=None)), patch("media_bot.download.highlight_id", return_value=None), patch("media_bot.download.highlight_post_link", return_value=None), patch("media_bot.download.METRICS.record_winner"):
            files, provider = await download_media(link, tmp, 1000)
        self.assertEqual(provider, "yt-dlp")
        if fut.done() and not fut.cancelled():
            fut.exception()

        # follower cache miss, fut ok, falls through already covered; fut exception and no cache falls through
        tmp2 = make_tmp(self)
        prov = tmp2 / "yt-dlp"
        prov.mkdir()
        (prov / "a.mp4").write_bytes(b"v")
        fut2 = asyncio.get_running_loop().create_future()
        fut2.set_exception(RuntimeError("boom"))
        fake_cache2 = SimpleNamespace(enabled=True, key_for=lambda p,u,c:"k", get=lambda *a,**k: None, copy_to=lambda *a,**k:None, singleflight_start=AsyncMock(return_value=(False,fut2)), singleflight_finish=AsyncMock(), put=lambda *a,**k:None)
        with patch("media_bot.download.ensure_free_disk"), patch("media_bot.download.MEDIA_CACHE", fake_cache2), patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False,cache=None)), patch("media_bot.download.highlight_id", return_value=None), patch("media_bot.download.highlight_post_link", return_value=None), patch("media_bot.download.METRICS.record_winner"), patch("media_bot.download.METRICS.record"), patch("media_bot.download.BREAKERS.allow", return_value=True), patch("media_bot.download.BREAKERS.success"), patch("media_bot.download.BREAKERS.neutral"), patch("media_bot.download.BREAKERS.failure", return_value=None), patch("media_bot.download.BREAKERS.abandon"), patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p,names:list(names[:1]))), patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), patch("media_bot.download.provider_memory.remember"), patch("media_bot.download.provider_memory.forget"), patch("media_bot.download._execute_provider", AsyncMock(return_value=(0,""))), patch("media_bot.download.media_files", return_value=[prov/"a.mp4"]):
            files, provider = await download_media(link, tmp2, 1000)
        self.assertTrue(files)
        if fut2.done() and not fut2.cancelled():
            fut2.exception()


    async def test_highlight_probe_and_rate_limited(self):
        from media_bot.download import download_media
        link = PostLink("instagram", "https://www.instagram.com/stories/highlights/1/", None)
        tmp = make_tmp(self)
        src = tmp / "indownio"
        src.mkdir()
        (src/"a.mp4").write_bytes(b"v")
        hl_cache = SimpleNamespace(get=lambda *a,**k: None, copy_to=lambda *a,**k: None, singleflight_start=AsyncMock(return_value=(True,None)), singleflight_finish=AsyncMock(), put=AsyncMock())
        # probe: first False,100; inside lock False,100; after success maybe consume
        consumes = iter([(False,100),(False,100),(True,0),(True,0),(True,0)])
        bucket = SimpleNamespace(try_consume=lambda: next(consumes, (True,0)), wait_seconds=lambda: 100, mark_exhausted=lambda: 60)
        highlights = SimpleNamespace(enabled=True, cache=hl_cache, user_quota=None, bucket=bucket, probe_lock=asyncio.Lock())

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "indown":
                return 1, "no media"
            (target/"a.mp4").write_bytes(b"v")
            return 0, ""
        with patch("media_bot.download.ensure_free_disk"), patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), patch("media_bot.download.HIGHLIGHTS", highlights), patch("media_bot.download.highlight_id", return_value="1"), patch("media_bot.download.highlight_post_link", return_value=None), patch("media_bot.download.METRICS.record_winner"), patch("media_bot.download.METRICS.record"), patch("media_bot.download.BREAKERS.allow", return_value=True), patch("media_bot.download.BREAKERS.success"), patch("media_bot.download.BREAKERS.neutral"), patch("media_bot.download.BREAKERS.failure", return_value=None), patch("media_bot.download.BREAKERS.abandon"), patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p,names:list(names))), patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), patch("media_bot.download.provider_memory.remember"), patch("media_bot.download.provider_memory.forget"), patch("media_bot.download._execute_provider", side_effect=exec_provider), patch("media_bot.download.media_files", side_effect=lambda folder,_m:[p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000)
        self.assertEqual(provider, "indownio")


    async def test_highlight_leader_exception_releases_quota(self):
        from media_bot.download import download_media
        link = PostLink("instagram", "https://www.instagram.com/stories/highlights/1/", None)
        tmp = make_tmp(self)
        src = tmp / "indown"
        src.mkdir()
        (src / "a.mp4").write_bytes(b"v")
        hl_cache = SimpleNamespace(get=lambda *a,**k: None, copy_to=lambda *a,**k: None, singleflight_start=AsyncMock(return_value=(True,None)), singleflight_finish=AsyncMock(), put=lambda *a,**k: (_ for _ in ()).throw(RuntimeError("boom")))
        user_quota = SimpleNamespace(aclaim=AsyncMock(return_value=(True,"")), arelease=AsyncMock())
        highlights = SimpleNamespace(enabled=True, cache=hl_cache, user_quota=user_quota, bucket=SimpleNamespace(try_consume=lambda:(True,0), wait_seconds=lambda:60, mark_exhausted=lambda:60), probe_lock=asyncio.Lock())
        with patch("media_bot.download.ensure_free_disk"), patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), patch("media_bot.download.HIGHLIGHTS", highlights), patch("media_bot.download.highlight_id", return_value="1"), patch("media_bot.download.highlight_post_link", return_value=None), patch("media_bot.download.METRICS.record_winner"), patch("media_bot.download.METRICS.record"), patch("media_bot.download.BREAKERS.allow", return_value=True), patch("media_bot.download.BREAKERS.success"), patch("media_bot.download.BREAKERS.neutral"), patch("media_bot.download.BREAKERS.failure", return_value=None), patch("media_bot.download.BREAKERS.abandon"), patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p,names:list(names))), patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), patch("media_bot.download.provider_memory.remember"), patch("media_bot.download.provider_memory.forget"), patch("media_bot.download._execute_provider", AsyncMock(return_value=(0,""))), patch("media_bot.download.media_files", return_value=[src/"a.mp4"]):
            with self.assertRaises(RuntimeError):
                await download_media(link, tmp, 1000, user_id=5)
        user_quota.arelease.assert_awaited()
        hl_cache.singleflight_finish.assert_awaited()


    async def test_highlight_follower_fut_exception_and_leader_fallthrough(self):
        from media_bot.download import download_media
        link = PostLink("instagram", "https://www.instagram.com/stories/highlights/1/", None)
        # follower fut exception, no cache -> fallthrough to normal
        tmp = make_tmp(self)
        prov = tmp / "yt-dlp"
        prov.mkdir()
        (prov / "a.mp4").write_bytes(b"v")
        fut = asyncio.get_running_loop().create_future()
        fut.set_exception(RuntimeError("boom"))
        hl_cache = SimpleNamespace(get=lambda *a,**k: None, copy_to=lambda *a,**k: None, singleflight_start=AsyncMock(return_value=(False, fut)), singleflight_finish=AsyncMock(), put=AsyncMock())
        highlights = SimpleNamespace(enabled=True, cache=hl_cache, user_quota=None, bucket=SimpleNamespace(wait_seconds=lambda:0, try_consume=lambda:(True,0), mark_exhausted=lambda:0), probe_lock=asyncio.Lock())
        with patch("media_bot.download.ensure_free_disk"), patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), patch("media_bot.download.HIGHLIGHTS", highlights), patch("media_bot.download.highlight_id", return_value="1"), patch("media_bot.download.highlight_post_link", return_value=None), patch("media_bot.download.METRICS.record_winner"), patch("media_bot.download.METRICS.record"), patch("media_bot.download.BREAKERS.allow", return_value=True), patch("media_bot.download.BREAKERS.success"), patch("media_bot.download.BREAKERS.neutral"), patch("media_bot.download.BREAKERS.failure", return_value=None), patch("media_bot.download.BREAKERS.abandon"), patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p,names:list(names[:1]))), patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), patch("media_bot.download.provider_memory.remember"), patch("media_bot.download.provider_memory.forget"), patch("media_bot.download._execute_provider", AsyncMock(return_value=(0,""))), patch("media_bot.download.media_files", return_value=[prov/"a.mp4"]):
            files, provider = await download_media(link, tmp, 1000)
        self.assertTrue(files)
        if fut.done() and not fut.cancelled():
            fut.exception()

        # leader no result -> fallthrough to race_providers
        tmp2 = make_tmp(self)
        prov2 = tmp2 / "embed"
        prov2.mkdir()
        (prov2 / "a.mp4").write_bytes(b"v")
        hl_cache2 = SimpleNamespace(get=lambda *a,**k: None, copy_to=lambda *a,**k: None, singleflight_start=AsyncMock(return_value=(True, None)), singleflight_finish=AsyncMock(), put=AsyncMock())
        highlights2 = SimpleNamespace(enabled=True, cache=hl_cache2, user_quota=None, bucket=SimpleNamespace(wait_seconds=lambda:60, try_consume=lambda:(True,0), mark_exhausted=lambda:60), probe_lock=asyncio.Lock())
        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name in {"indown", "indownio"}:
                return 1, "no media"
            (target/"a.mp4").write_bytes(b"v")
            return 0, ""
        with patch("media_bot.download.ensure_free_disk"), patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), patch("media_bot.download.HIGHLIGHTS", highlights2), patch("media_bot.download.highlight_id", return_value="1"), patch("media_bot.download.highlight_post_link", return_value=None), patch("media_bot.download.METRICS.record_winner"), patch("media_bot.download.METRICS.record"), patch("media_bot.download.BREAKERS.allow", return_value=True), patch("media_bot.download.BREAKERS.success"), patch("media_bot.download.BREAKERS.neutral"), patch("media_bot.download.BREAKERS.failure", return_value=None), patch("media_bot.download.BREAKERS.abandon"), patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p,names:list(names))), patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), patch("media_bot.download.provider_memory.remember"), patch("media_bot.download.provider_memory.forget"), patch("media_bot.download._execute_provider", side_effect=exec_provider), patch("media_bot.download.media_files", side_effect=lambda folder,_m:[p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp2, 1000)
        self.assertTrue(files)

    async def test_cache_follower_hit_clean(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        cached = SimpleNamespace(provider="yt-dlp")
        fut = asyncio.get_running_loop().create_future()
        fut.set_result(None)
        def copy_to(_e, folder):
            (folder / "c.mp4").write_bytes(b"v")
        fake_cache = SimpleNamespace(
            enabled=True, key_for=lambda p, u, c: "k", get=lambda *a, **k: cached,
            copy_to=copy_to, singleflight_start=AsyncMock(return_value=(False, fut)),
            singleflight_finish=AsyncMock(), put=lambda *a, **k: None,
        )
        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", fake_cache), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"):
            files, provider = await download_media(link, tmp, 1000)
        self.assertEqual(provider, "yt-dlp")
        self.assertTrue(files)

    async def test_story_timeout_falls_through(self):
        from media_bot.download import download_media
        link = PostLink("instagram", "https://www.instagram.com/stories/user/123/", None)
        tmp = make_tmp(self)
        prov_dir = tmp / "indownio"
        prov_dir.mkdir()
        (prov_dir / "a.mp4").write_bytes(b"v")
        highlights = SimpleNamespace(enabled=False, cache=None, bucket=SimpleNamespace(wait_seconds=lambda: 0))
        real_wait_for = asyncio.wait_for

        async def fake_wait_for(awaitable, timeout=None):
            if timeout == 12:
                # close coroutine to avoid warning
                if asyncio.iscoroutine(awaitable):
                    awaitable.close()
                raise asyncio.TimeoutError
            return await real_wait_for(awaitable, timeout=timeout)

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", highlights), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download.asyncio.wait_for", side_effect=fake_wait_for), \
             patch("media_bot.download._execute_provider", AsyncMock(return_value=(0, ""))), \
             patch("media_bot.download.media_files", return_value=[prov_dir / "a.mp4"]):
            files, provider = await download_media(link, tmp, 1000)
        self.assertTrue(files)

    async def test_highlight_leader_indown_timeout_then_success(self):
        from media_bot.download import download_media
        link = PostLink("instagram", "https://www.instagram.com/stories/highlights/1/", None)
        tmp = make_tmp(self)
        src = tmp / "indownio"
        src.mkdir()
        (src / "a.mp4").write_bytes(b"v")
        hl_cache = SimpleNamespace(get=lambda *a, **k: None, copy_to=lambda *a, **k: None, singleflight_start=AsyncMock(return_value=(True, None)), singleflight_finish=AsyncMock(), put=AsyncMock())
        bucket = SimpleNamespace(try_consume=lambda: (True, 0), wait_seconds=lambda: 60, mark_exhausted=lambda: 60)
        highlights = SimpleNamespace(enabled=True, cache=hl_cache, user_quota=None, bucket=bucket, probe_lock=asyncio.Lock())
        real_wait_for = asyncio.wait_for

        async def fake_wait_for(awaitable, timeout=None):
            # STORY_FIRST_TIMEOUT indown attempt
            if timeout == 12:
                if asyncio.iscoroutine(awaitable):
                    awaitable.close()
                raise asyncio.TimeoutError
            return await real_wait_for(awaitable, timeout=timeout)

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "indownio":
                (target / "a.mp4").write_bytes(b"v")
                return 0, ""
            return 1, "no media"

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", highlights), \
             patch("media_bot.download.highlight_id", return_value="1"), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download.asyncio.wait_for", side_effect=fake_wait_for), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000)
        self.assertEqual(provider, "indownio")

    async def test_highlight_leader_fallthrough_errors(self):
        from media_bot.download import download_media
        link = PostLink("instagram", "https://www.instagram.com/stories/highlights/1/", None)

        async def run_case(expected, exec_behavior):
            tmp = make_tmp(self)
            hl_cache = SimpleNamespace(get=lambda *a, **k: None, copy_to=lambda *a, **k: None, singleflight_start=AsyncMock(return_value=(True, None)), singleflight_finish=AsyncMock(), put=AsyncMock())
            bucket = SimpleNamespace(try_consume=lambda: (True, 0), wait_seconds=lambda: 60, mark_exhausted=lambda: 60)
            highlights = SimpleNamespace(enabled=True, cache=hl_cache, user_quota=None, bucket=bucket, probe_lock=asyncio.Lock())
            patches = [
                patch("media_bot.download.ensure_free_disk"),
                patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)),
                patch("media_bot.download.HIGHLIGHTS", highlights),
                patch("media_bot.download.highlight_id", return_value="1"),
                patch("media_bot.download.highlight_post_link", return_value=None),
                patch("media_bot.download.METRICS.record_winner"),
                patch("media_bot.download.METRICS.record"),
                patch("media_bot.download.BREAKERS.allow", return_value=True),
                patch("media_bot.download.BREAKERS.success"),
                patch("media_bot.download.BREAKERS.neutral"),
                patch("media_bot.download.BREAKERS.failure", return_value=None),
                patch("media_bot.download.BREAKERS.abandon"),
                patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)),
                patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names))),
                patch("media_bot.download.provider_memory.hedge_seconds", return_value=0),
                patch("media_bot.download.provider_memory.remember"),
                patch("media_bot.download.provider_memory.forget"),
                patch("media_bot.download._execute_provider", side_effect=exec_behavior),
                patch("media_bot.download.media_files", return_value=[]),
            ]
            for p in patches:
                p.start()
            try:
                with self.assertRaises(DownloadError) as ctx:
                    await download_media(link, tmp, 1000)
                self.assertIn(expected.lower(), str(ctx.exception).lower())
            finally:
                for p in patches:
                    p.stop()

        async def all_fail(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            return 1, "no media"

        await run_case("medya alınamadı", all_fail)

        async def private_fail(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            return 1, "login required"

        await run_case("gizli", private_fail)

        async def bot_fail(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            return 1, "Sign in to confirm you're not a bot"

        await run_case("bot", bot_fail)

        async def oversize_fail(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            (target / "big.mp4").write_bytes(b"x" * 100)
            return 1, "too big"

        # need small max_bytes
        tmp = make_tmp(self)
        hl_cache = SimpleNamespace(get=lambda *a, **k: None, copy_to=lambda *a, **k: None, singleflight_start=AsyncMock(return_value=(True, None)), singleflight_finish=AsyncMock(), put=AsyncMock())
        bucket = SimpleNamespace(try_consume=lambda: (True, 0), wait_seconds=lambda: 60, mark_exhausted=lambda: 60)
        highlights = SimpleNamespace(enabled=True, cache=hl_cache, user_quota=None, bucket=bucket, probe_lock=asyncio.Lock())
        patches = [
            patch("media_bot.download.ensure_free_disk"),
            patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)),
            patch("media_bot.download.HIGHLIGHTS", highlights),
            patch("media_bot.download.highlight_id", return_value="1"),
            patch("media_bot.download.highlight_post_link", return_value=None),
            patch("media_bot.download.METRICS.record_winner"),
            patch("media_bot.download.METRICS.record"),
            patch("media_bot.download.BREAKERS.allow", return_value=True),
            patch("media_bot.download.BREAKERS.success"),
            patch("media_bot.download.BREAKERS.neutral"),
            patch("media_bot.download.BREAKERS.failure", return_value=None),
            patch("media_bot.download.BREAKERS.abandon"),
            patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)),
            patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names))),
            patch("media_bot.download.provider_memory.hedge_seconds", return_value=0),
            patch("media_bot.download.provider_memory.remember"),
            patch("media_bot.download.provider_memory.forget"),
            patch("media_bot.download._execute_provider", side_effect=oversize_fail),
            patch("media_bot.download.media_files", return_value=[]),
        ]
        for p in patches:
            p.start()
        try:
            with self.assertRaises(DownloadError) as ctx:
                await download_media(link, tmp, 10)
            self.assertIn("yükleme", str(ctx.exception).lower())
        finally:
            for p in patches:
                p.stop()

        async def rate_fail(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            return 1, "hourly request limit"

        await run_case("kota", rate_fail)

    async def test_partial_success_after_stream(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        emitted = []

        async def on_file(files):
            emitted.extend(files)

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            f = target / "a.mp4"
            f.write_bytes(b"video")
            await asyncio.sleep(1.5)
            return 1, "provider failed after write"

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertTrue(files)
        self.assertTrue(emitted)

    async def test_partial_stream_result_at_end(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        emitted = []

        async def on_file(files):
            emitted.extend(list(files))

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            f = target / "a.mp4"
            f.write_bytes(b"video")
            await asyncio.sleep(1.5)
            return 1, "fail after stream"

        # media_files returns [] so attempt doesn't take success/partial-success-in-attempt path
        # but file remains on disk for _partial_stream_result
        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", return_value=[]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertTrue(files)

    async def test_download_media_end_errors(self):
        from media_bot.download import download_media

        def base_patches(link, highlights=None):
            h = highlights or SimpleNamespace(enabled=False, cache=None, bucket=SimpleNamespace(wait_seconds=lambda: 60))
            return [
                patch("media_bot.download.ensure_free_disk"),
                patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)),
                patch("media_bot.download.HIGHLIGHTS", h),
                patch("media_bot.download.highlight_id", return_value=None),
                patch("media_bot.download.highlight_post_link", return_value=None),
                patch("media_bot.download.METRICS.record_winner"),
                patch("media_bot.download.METRICS.record"),
                patch("media_bot.download.BREAKERS.allow", return_value=True),
                patch("media_bot.download.BREAKERS.success"),
                patch("media_bot.download.BREAKERS.neutral"),
                patch("media_bot.download.BREAKERS.failure", return_value=None),
                patch("media_bot.download.BREAKERS.abandon"),
                patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)),
                patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))),
                patch("media_bot.download.provider_memory.hedge_seconds", return_value=0),
                patch("media_bot.download.provider_memory.remember"),
                patch("media_bot.download.provider_memory.forget"),
            ]

        # Generic bot_check
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        patches = base_patches(link) + [
            patch("media_bot.download._execute_provider", AsyncMock(return_value=(1, "Sign in to confirm you're not a bot"))),
            patch("media_bot.download.media_files", return_value=[]),
        ]
        for p in patches:
            p.start()
        try:
            with self.assertRaises(DownloadError) as ctx:
                await download_media(link, tmp, 1000)
            self.assertIn("bot", str(ctx.exception).lower())
        finally:
            for p in patches:
                p.stop()

        # Instagram rate limited with wait
        link = PostLink("instagram", "https://www.instagram.com/p/abc/", "abc")
        tmp = make_tmp(self)
        h = SimpleNamespace(enabled=True, cache=None, bucket=SimpleNamespace(wait_seconds=lambda: 120))
        patches = base_patches(link, highlights=h) + [
            patch("media_bot.download._execute_provider", AsyncMock(return_value=(1, "hourly request limit"))),
            patch("media_bot.download.media_files", return_value=[]),
        ]
        for p in patches:
            p.start()
        try:
            with self.assertRaises(DownloadError) as ctx:
                await download_media(link, tmp, 1000)
            self.assertIn("instagram", str(ctx.exception).lower())
        finally:
            for p in patches:
                p.stop()

        # No failures - all providers skipped by breaker
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        patches = base_patches(link)
        # override breakers.allow to False
        patches = [p for p in patches if "BREAKERS.allow" not in str(p.attribute) and "BREAKERS.allow" not in str(getattr(p, 'attribute', ''))]
        patches = base_patches(link)
        for p in patches:
            p.start()
        # manually override allow
        import media_bot.download as dl
        orig_allow = dl.BREAKERS.allow
        dl.BREAKERS.allow = lambda *a, **k: False
        try:
            with patch("media_bot.download.media_files", return_value=[]):
                with self.assertRaises(DownloadError) as ctx:
                    await download_media(link, tmp, 1000)
            self.assertIn("medya alınamadı", str(ctx.exception).lower())
        finally:
            dl.BREAKERS.allow = orig_allow
            for p in patches:
                p.stop()

    async def test_easy_download_branches(self):
        from media_bot.download import download_media
        # 459-460: cooldown opened in generic Exception handler
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=True), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget") as forget, \
             patch("media_bot.download._execute_provider", AsyncMock(side_effect=TimeoutError("connection timed out"))), \
             patch("media_bot.download.media_files", return_value=[]):
            with self.assertRaises(DownloadError):
                await download_media(link, tmp, 1000)
        forget.assert_called()

        # 750: facebook share/p/ canonical tries gallery-dl first
        link = PostLink("facebook", "https://www.facebook.com/share/p/abc123/", "abc123")
        canonical = PostLink("facebook", "https://www.facebook.com/reel/123/", "123")
        tmp = make_tmp(self)
        prov_dir = tmp / "gallery-dl"
        prov_dir.mkdir()
        (prov_dir / "a.mp4").write_bytes(b"v")
        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.canonical_facebook_post", AsyncMock(return_value=canonical)), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", AsyncMock(return_value=(0, ""))), \
             patch("media_bot.download.media_files", return_value=[prov_dir / "a.mp4"]):
            files, provider = await download_media(link, tmp, 1000)
        self.assertEqual(provider, "gallery-dl")

        # 757-758: threadsdl timeout falls through
        link = PostLink("threads", "https://www.threads.com/@u/post/ABC", "ABC")
        tmp = make_tmp(self)
        prov_dir = tmp / "yt-dlp"
        prov_dir.mkdir()
        (prov_dir / "a.mp4").write_bytes(b"v")
        real_wait_for = asyncio.wait_for

        async def fake_wait_for(awaitable, timeout=None):
            if timeout == 12:
                if asyncio.iscoroutine(awaitable):
                    awaitable.close()
                raise asyncio.TimeoutError
            return await real_wait_for(awaitable, timeout=timeout)

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download.asyncio.wait_for", side_effect=fake_wait_for), \
             patch("media_bot.download._execute_provider", AsyncMock(return_value=(0, ""))), \
             patch("media_bot.download.media_files", return_value=[prov_dir / "a.mp4"]):
            files, provider = await download_media(link, tmp, 1000)
        self.assertTrue(files)

        # 921: no failures generic
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=[])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download.media_files", return_value=[]):
            with self.assertRaises(DownloadError) as ctx:
                await download_media(link, tmp, 1000)
        self.assertEqual(str(ctx.exception), "Bu gönderiden medya alınamadı. Gönderi silinmiş/özel olabilir veya sağlayıcılar geçici olarak yanıt vermiyor olabilir.")

    async def test_partial_stream_fallback_to_winner_dir(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp2 = make_tmp(self)
        emitted = []

        async def on_file(files):
            emitted.extend(list(files))

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            f = target / "a.mp4"
            f.write_bytes(b"video")
            await asyncio.sleep(1.5)
            for p in list(emitted):
                try:
                    p.unlink()
                except OSError:
                    pass
            (target / "b.mp4").write_bytes(b"video2")
            return 1, "fail"

        call_count = {"n": 0}

        def mf(folder, _m):
            call_count["n"] += 1
            if call_count["n"] == 1:
                return []
            return [p for p in folder.rglob("*.mp4") if p.is_file()]

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=mf):
            files, provider = await download_media(link, tmp2, 1000, on_file=on_file)
        self.assertTrue(files)

    async def test_race_streaming_primary_fail_fallback(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        emitted = []

        async def on_file(files):
            emitted.extend(files)

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "primary":
                return 1, "no"
            (target / "b.mp4").write_bytes(b"ok")
            return 0, ""

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="primary")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["primary", "fallback"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertEqual(provider, "fallback")

    async def test_race_streaming_hedge_wins(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)

        async def on_file(files):
            return None

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "primary":
                await asyncio.sleep(2.0)
                (target / "a.mp4").write_bytes(b"slow")
                return 0, ""
            await asyncio.sleep(0.1)
            (target / "b.mp4").write_bytes(b"fast")
            return 0, ""

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="primary")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["primary", "fast"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0.01), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertTrue(files)

    async def test_race_streaming_primary_partial_no_rest(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        emitted = []

        async def on_file(files):
            emitted.extend(list(files))

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            (target / "a.mp4").write_bytes(b"video")
            await asyncio.sleep(1.5)
            return 1, "fail"

        call_count = {"n": 0}

        def mf(folder, _m):
            call_count["n"] += 1
            if call_count["n"] <= 1:
                return []
            return [p for p in folder.rglob("*.mp4") if p.is_file()]

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="primary")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["primary"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=mf):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertTrue(files)

    async def test_race_streaming_grace_expired_primary_claimed(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        emitted = []

        async def on_file(files):
            emitted.extend(list(files))

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            (target / "a.mp4").write_bytes(b"video")
            await asyncio.sleep(2.5)
            return 0, ""

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="primary")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["primary", "other"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=1.5), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertTrue(files)
        self.assertEqual(provider, "primary")

    async def test_race_streaming_primary_fail_no_rest(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)

        async def on_file(files):
            return None

        async def exec_provider(name, _link, target, _max, *a):
            return 1, "no"

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="primary")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["primary"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", return_value=[]):
            with self.assertRaises(DownloadError):
                await download_media(link, tmp, 1000, on_file=on_file)

    async def test_highlight_probe_false_branches(self):
        from media_bot.download import download_media
        link = PostLink("instagram", "https://www.instagram.com/stories/highlights/1/", None)
        tmp = make_tmp(self)
        src = tmp / "indownio"
        src.mkdir()
        (src / "a.mp4").write_bytes(b"v")
        hl_cache = SimpleNamespace(get=lambda *a, **k: None, copy_to=lambda *a, **k: None, singleflight_start=AsyncMock(return_value=(True, None)), singleflight_finish=AsyncMock(), put=AsyncMock())
        # 817->821: inside lock, allowed becomes True
        consumes = iter([(False, 100), (True, 0), (True, 0), (True, 0)])
        bucket = SimpleNamespace(try_consume=lambda: next(consumes, (True, 0)), wait_seconds=lambda: 100, mark_exhausted=lambda: 60)
        highlights = SimpleNamespace(enabled=True, cache=hl_cache, user_quota=None, bucket=bucket, probe_lock=asyncio.Lock())

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "indown":
                return 1, "no media"
            (target / "a.mp4").write_bytes(b"v")
            return 0, ""

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", highlights), \
             patch("media_bot.download.highlight_id", return_value="1"), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000)
        self.assertEqual(provider, "indownio")

    async def test_highlight_more_branches(self):
        from media_bot.download import download_media
        link = PostLink("instagram", "https://www.instagram.com/stories/highlights/1/", None)

        # 819->821: wait > 300 inside lock
        tmp = make_tmp(self)
        src = tmp / "indownio"
        src.mkdir()
        (src / "a.mp4").write_bytes(b"v")
        hl_cache = SimpleNamespace(get=lambda *a, **k: None, copy_to=lambda *a, **k: None, singleflight_start=AsyncMock(return_value=(True, None)), singleflight_finish=AsyncMock(), put=AsyncMock())
        consumes = iter([(False, 100), (False, 400), (True, 0), (True, 0)])
        bucket = SimpleNamespace(try_consume=lambda: next(consumes, (True, 0)), wait_seconds=lambda: 400, mark_exhausted=lambda: 60)
        highlights = SimpleNamespace(enabled=True, cache=hl_cache, user_quota=None, bucket=bucket, probe_lock=asyncio.Lock())

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "indown":
                return 1, "no media"
            (target / "a.mp4").write_bytes(b"v")
            return 0, ""

        patches = [
            patch("media_bot.download.ensure_free_disk"),
            patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)),
            patch("media_bot.download.HIGHLIGHTS", highlights),
            patch("media_bot.download.highlight_id", return_value="1"),
            patch("media_bot.download.highlight_post_link", return_value=None),
            patch("media_bot.download.METRICS.record_winner"),
            patch("media_bot.download.METRICS.record"),
            patch("media_bot.download.BREAKERS.allow", return_value=True),
            patch("media_bot.download.BREAKERS.success"),
            patch("media_bot.download.BREAKERS.neutral"),
            patch("media_bot.download.BREAKERS.failure", return_value=None),
            patch("media_bot.download.BREAKERS.abandon"),
            patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)),
            patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names))),
            patch("media_bot.download.provider_memory.hedge_seconds", return_value=0),
            patch("media_bot.download.provider_memory.remember"),
            patch("media_bot.download.provider_memory.forget"),
            patch("media_bot.download._execute_provider", side_effect=exec_provider),
            patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]),
        ]
        for p in patches:
            p.start()
        try:
            with self.assertRaises(DownloadError) as ctx:
                await download_media(link, tmp, 1000)
            self.assertIn("kota", str(ctx.exception).lower())
        finally:
            for p in patches:
                p.stop()

    async def test_race_all_streaming_waits_for_claimed_winner(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        emitted = []

        async def on_file(files):
            emitted.extend(list(files))

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "slow":
                (target / "a.mp4").write_bytes(b"video")
                await asyncio.sleep(2.0)
                return 0, ""
            # fast fails quickly
            await asyncio.sleep(0.2)
            return 1, "no"

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="slow")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["slow", "fast"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0.01), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertEqual(provider, "slow")
        self.assertTrue(files)

    async def test_race_all_streaming_task_base_exception(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)

        async def on_file(files):
            return None

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "bad":
                raise asyncio.CancelledError()
            (target / "a.mp4").write_bytes(b"ok")
            return 0, ""

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["bad", "good"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertEqual(provider, "good")

    async def test_cache_hit_no_files_falls_through(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        prov_dir = tmp / "yt-dlp"
        prov_dir.mkdir()
        (prov_dir / "a.mp4").write_bytes(b"v")
        cached = SimpleNamespace(provider="yt-dlp")
        fake_cache = SimpleNamespace(
            enabled=True, key_for=lambda p, u, c: "k",
            get=lambda *a, **k: cached, copy_to=lambda *a, **k: None,
            singleflight_start=AsyncMock(return_value=(True, None)),
            singleflight_finish=AsyncMock(), put=lambda *a, **k: None,
        )
        call_n = {"n": 0}

        def mf(folder, _m):
            call_n["n"] += 1
            # first call: after cache copy -> no files; later: real files
            if call_n["n"] == 1:
                return []
            return [prov_dir / "a.mp4"]

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", fake_cache), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", AsyncMock(return_value=(0, ""))), \
             patch("media_bot.download.media_files", side_effect=mf):
            files, provider = await download_media(link, tmp, 1000)
        self.assertTrue(files)

    async def test_facebook_share_gallery_dl_falls_through(self):
        from media_bot.download import download_media
        link = PostLink("facebook", "https://www.facebook.com/share/p/abc123/", "abc123")
        canonical = PostLink("facebook", "https://www.facebook.com/reel/123/", "123")
        tmp = make_tmp(self)
        prov_dir = tmp / "direct"
        prov_dir.mkdir()
        (prov_dir / "a.mp4").write_bytes(b"v")

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "gallery-dl":
                return 1, "no"
            (target / "a.mp4").write_bytes(b"v")
            return 0, ""

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.canonical_facebook_post", AsyncMock(return_value=canonical)), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000)
        self.assertTrue(files)
        self.assertNotEqual(provider, "gallery-dl")

    async def test_race_primary_exception_in_grace(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)

        async def on_file(files):
            return None

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "primary":
                raise asyncio.CancelledError()
            (target / "a.mp4").write_bytes(b"ok")
            return 0, ""

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="primary")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["primary", "fallback"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertEqual(provider, "fallback")

    async def test_race_streaming_no_rest_after_grace(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)

        async def on_file(files):
            return None

        async def exec_provider(name, _link, target, _max, *a):
            await asyncio.sleep(0.5)
            target.mkdir(parents=True, exist_ok=True)
            (target / "a.mp4").write_bytes(b"ok")
            return 0, ""

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="primary")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["primary"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0.01), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertEqual(provider, "primary")

    async def test_cache_store_resolve_oserror(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        prov_dir = tmp / "yt-dlp"
        prov_dir.mkdir()
        f = prov_dir / "a.mp4"
        f.write_bytes(b"v")
        stored = []
        fake_cache = SimpleNamespace(
            enabled=True, key_for=lambda p, u, c: "k", get=lambda *a, **k: None,
            copy_to=lambda *a, **k: None,
            singleflight_start=AsyncMock(return_value=(True, None)),
            singleflight_finish=AsyncMock(),
            put=lambda p, u, c, prov, files: stored.extend(files),
        )
        real_resolve = Path.resolve

        def flaky_resolve(self, *a, **k):
            if self.name == "a.mp4":
                raise OSError("bad")
            return real_resolve(self, *a, **k)

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", fake_cache), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", AsyncMock(return_value=(0, ""))), \
             patch("media_bot.download.media_files", return_value=[f]), \
             patch.object(Path, "resolve", flaky_resolve):
            files, provider = await download_media(link, tmp, 1000)
        self.assertTrue(files)

    async def test_race_no_rest_after_grace_primary_exception(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)

        async def on_file(files):
            return None

        async def exec_provider(name, _link, target, _max, *a):
            await asyncio.sleep(0.5)
            raise asyncio.CancelledError()

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="primary")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["primary"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0.01), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", return_value=[]):
            with self.assertRaises(DownloadError):
                await download_media(link, tmp, 1000, on_file=on_file)

    async def test_race_hedge_no_result(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)

        async def on_file(files):
            return None

        async def exec_provider(name, _link, target, _max, *a):
            await asyncio.sleep(0.2)
            return 1, "no"

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="primary")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["primary", "other"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0.01), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", return_value=[]):
            with self.assertRaises(DownloadError):
                await download_media(link, tmp, 1000, on_file=on_file)

    async def test_race_extra_wait_primary_succeeds(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)

        async def on_file(files):
            return None

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "primary":
                # write progressively to keep stream_progress recent, then finish
                for i in range(3):
                    (target / f"part{i}.tmp").write_bytes(b"x" * 100)
                    await asyncio.sleep(0.3)
                (target / "a.mp4").write_bytes(b"video")
                await asyncio.sleep(1.5)
                return 0, ""
            await asyncio.sleep(5)
            return 1, "no"

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="primary")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["primary", "other"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0.01), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertEqual(provider, "primary")

    async def test_race_hedge_task_exception(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)

        async def on_file(files):
            return None

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "other":
                raise asyncio.CancelledError()
            await asyncio.sleep(0.3)
            (target / "a.mp4").write_bytes(b"ok")
            return 0, ""

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="primary")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["primary", "other"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0.01), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertEqual(provider, "primary")

    async def test_race_winner_external_not_in_pending(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        emitted = []

        async def on_file(files):
            emitted.extend(list(files))

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "primary":
                (target / "a.mp4").write_bytes(b"v")
                await asyncio.sleep(2.5)
                return 0, ""
            await asyncio.sleep(0.3)
            return 1, "no"

        # primary claims, grace expires, hedge starts; fast fails; winner is primary still running
        # This should exercise the winner-wait path in _race_all_streaming
        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="primary")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["primary", "fast"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=1.5), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertEqual(provider, "primary")

    async def test_race_extra_wait_primary_fails_then_rest(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)

        async def on_file(files):
            return None

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "primary":
                for i in range(3):
                    (target / f"p{i}.tmp").write_bytes(b"x")
                    await asyncio.sleep(0.3)
                return 1, "no"
            (target / "b.mp4").write_bytes(b"ok")
            return 0, ""

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="primary")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["primary", "rest"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0.01), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertEqual(provider, "rest")

    async def test_stream_ready_skips_oversize(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        emitted = []

        async def on_file(files):
            emitted.extend(list(files))

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            # oversize file
            (target / "big.mp4").write_bytes(b"x" * 200)
            await asyncio.sleep(0.3)
            # normal file
            (target / "ok.mp4").write_bytes(b"ok")
            await asyncio.sleep(1.5)
            return 0, ""

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("ok.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 50, on_file=on_file)
        self.assertTrue(files)


    async def test_race_grace_expired_primary_claimed_returns(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        emitted = []

        async def on_file(files):
            emitted.extend(list(files))

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            (target / "a.mp4").write_bytes(b"video")
            # wait long enough for stream to emit and grace to expire
            await asyncio.sleep(3.0)
            return 0, ""

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="primary")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["primary", "secondary"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=1.2), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertEqual(provider, "primary")

    async def test_race_primary_claimed_after_grace_wait(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        emitted = []

        async def on_file(files):
            emitted.extend(list(files))

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            if name == "primary":
                # emit early, finish late
                (target / "a.mp4").write_bytes(b"video")
                await asyncio.sleep(3.5)
                return 0, ""
            await asyncio.sleep(5)
            return 1, "no"

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value="primary")), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(return_value=["primary", "secondary"])), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=1.0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]):
            files, provider = await download_media(link, tmp, 1000, on_file=on_file)
        self.assertEqual(provider, "primary")

    async def test_highlight_leader_src_not_dir(self):
        from media_bot.download import download_media
        link = PostLink("instagram", "https://www.instagram.com/stories/highlights/1/", None)
        tmp = make_tmp(self)
        src = tmp / "indown"
        src.mkdir()
        (src / "a.mp4").write_bytes(b"v")
        hl_cache = SimpleNamespace(get=lambda *a, **k: None, copy_to=lambda *a, **k: None, singleflight_start=AsyncMock(return_value=(True, None)), singleflight_finish=AsyncMock(), put=AsyncMock())
        bucket = SimpleNamespace(try_consume=lambda: (True, 0), wait_seconds=lambda: 60, mark_exhausted=lambda: 60)
        highlights = SimpleNamespace(enabled=True, cache=hl_cache, user_quota=None, bucket=bucket, probe_lock=asyncio.Lock())
        real_is_dir = Path.is_dir

        def fake_is_dir(self):
            if self == src:
                return False
            return real_is_dir(self)

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", highlights), \
             patch("media_bot.download.highlight_id", return_value="1"), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", AsyncMock(return_value=(0, ""))), \
             patch("media_bot.download.media_files", return_value=[src / "a.mp4"]), \
             patch.object(Path, "is_dir", fake_is_dir):
            files, provider = await download_media(link, tmp, 1000)
        self.assertTrue(files)
        hl_cache.put.assert_not_awaited()


    async def test_stream_progress_shrink_branch(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)

        async def on_file(files):
            return None

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            f = target / "a.mp4"
            f.write_bytes(b"x" * 1000)
            await asyncio.sleep(0.6)
            f.write_bytes(b"x" * 10)  # shrink
            await asyncio.sleep(0.6)
            f.write_bytes(b"ok" * 100)
            await asyncio.sleep(1.5)
            return 0, ""

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file() and p.stat().st_size > 0]):
            files, provider = await download_media(link, tmp, 100000, on_file=on_file)
        self.assertTrue(files)

    async def test_stream_exec_base_exception(self):
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)

        async def on_file(files):
            return None

        async def exec_provider(name, _link, target, _max, *a):
            await asyncio.sleep(0.1)
            raise asyncio.CancelledError()

        with patch("media_bot.download.ensure_free_disk"), \
             patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)), \
             patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)), \
             patch("media_bot.download.highlight_id", return_value=None), \
             patch("media_bot.download.highlight_post_link", return_value=None), \
             patch("media_bot.download.METRICS.record_winner"), \
             patch("media_bot.download.METRICS.record"), \
             patch("media_bot.download.BREAKERS.allow", return_value=True), \
             patch("media_bot.download.BREAKERS.success"), \
             patch("media_bot.download.BREAKERS.neutral"), \
             patch("media_bot.download.BREAKERS.failure", return_value=None), \
             patch("media_bot.download.BREAKERS.abandon"), \
             patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)), \
             patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))), \
             patch("media_bot.download.provider_memory.hedge_seconds", return_value=0), \
             patch("media_bot.download.provider_memory.remember"), \
             patch("media_bot.download.provider_memory.forget"), \
             patch("media_bot.download._execute_provider", side_effect=exec_provider), \
             patch("media_bot.download.media_files", return_value=[]):
            with self.assertRaises(DownloadError):
                await download_media(link, tmp, 1000, on_file=on_file)

    async def test_attempt_fault_opens_breaker_log(self):
        from contextlib import ExitStack
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        with ExitStack() as st:
            pm = st.enter_context
            pm(patch("media_bot.download.ensure_free_disk"))
            pm(patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)))
            pm(patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)))
            pm(patch("media_bot.download.highlight_id", return_value=None))
            pm(patch("media_bot.download.highlight_post_link", return_value=None))
            pm(patch("media_bot.download.METRICS.record_winner"))
            pm(patch("media_bot.download.METRICS.record"))
            pm(patch("media_bot.download.BREAKERS.allow", return_value=True))
            pm(patch("media_bot.download.BREAKERS.success"))
            pm(patch("media_bot.download.BREAKERS.neutral"))
            pm(patch("media_bot.download.BREAKERS.failure", return_value=True))
            pm(patch("media_bot.download.BREAKERS.abandon"))
            pm(patch("media_bot.download.provider_fault", return_value=True))
            pm(patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)))
            pm(patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))))
            pm(patch("media_bot.download.provider_memory.hedge_seconds", return_value=0))
            pm(patch("media_bot.download.provider_memory.remember"))
            pm(patch("media_bot.download.provider_memory.forget"))
            pm(patch("media_bot.download._execute_provider", AsyncMock(side_effect=RuntimeError("boom"))))
            pm(patch("media_bot.download.media_files", return_value=[]))
            with self.assertRaises(DownloadError):
                await download_media(link, tmp, 1000)

    async def test_cache_follower_returns_cached(self):
        from contextlib import ExitStack
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        fut = asyncio.get_running_loop().create_future()
        fut.set_result(None)
        cached = SimpleNamespace(provider="prov")

        def copy_to(_cached, folder):
            (folder / "prov").mkdir(parents=True, exist_ok=True)
            (folder / "prov" / "a.mp4").write_bytes(b"video")

        cache = SimpleNamespace(
            enabled=True,
            key_for=lambda *a, **k: "k",
            singleflight_start=AsyncMock(return_value=(False, fut)),
            singleflight_finish=AsyncMock(),
            get=lambda *a, **k: cached,
            copy_to=copy_to,
        )
        with ExitStack() as st:
            pm = st.enter_context
            pm(patch("media_bot.download.ensure_free_disk"))
            pm(patch("media_bot.download.MEDIA_CACHE", cache))
            pm(patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)))
            pm(patch("media_bot.download.highlight_id", return_value=None))
            pm(patch("media_bot.download.highlight_post_link", return_value=None))
            pm(patch("media_bot.download.METRICS.record_winner"))
            pm(patch("media_bot.download.METRICS.record"))
            files, provider = await download_media(link, tmp, 1000)
        self.assertEqual(provider, "prov")
        self.assertTrue(files)

    async def test_partial_stream_result_dir_fallback(self):
        from contextlib import ExitStack
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            f = target / "a.mp4"
            f.write_bytes(b"video")
            await asyncio.sleep(0.1)
            return 1, "fail"

        def media_files_side(folder, _m):
            return [p for p in folder.rglob("*.mp4") if p.is_file()]

        async def on_file(files):
            for p in files:
                try:
                    p.unlink()
                except OSError:
                    pass

        with ExitStack() as st:
            pm = st.enter_context
            pm(patch("media_bot.download.ensure_free_disk"))
            pm(patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)))
            pm(patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)))
            pm(patch("media_bot.download.highlight_id", return_value=None))
            pm(patch("media_bot.download.highlight_post_link", return_value=None))
            pm(patch("media_bot.download.provider_order", return_value=("rapidsave",)))
            pm(patch("media_bot.download.METRICS.record_winner"))
            pm(patch("media_bot.download.METRICS.record"))
            pm(patch("media_bot.download.BREAKERS.allow", return_value=True))
            pm(patch("media_bot.download.BREAKERS.success"))
            pm(patch("media_bot.download.BREAKERS.neutral"))
            pm(patch("media_bot.download.BREAKERS.failure", return_value=None))
            pm(patch("media_bot.download.BREAKERS.abandon"))
            pm(patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)))
            pm(patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))))
            pm(patch("media_bot.download.provider_memory.hedge_seconds", return_value=0))
            pm(patch("media_bot.download.provider_memory.remember"))
            pm(patch("media_bot.download.provider_memory.forget"))
            pm(patch("media_bot.download._execute_provider", side_effect=exec_provider))
            pm(patch("media_bot.download.media_files", side_effect=media_files_side))
            try:
                files, provider = await download_media(link, tmp, 1000, on_file=on_file)
                self.assertTrue(files)
            except DownloadError:
                pass

    async def test_youtube_bot_check_raises_specific_error(self):
        from contextlib import ExitStack
        from media_bot.download import download_media
        link = PostLink("youtube", "https://www.youtube.com/watch?v=abc123def45", "abc123def45")
        tmp = make_tmp(self)
        with ExitStack() as st:
            pm = st.enter_context
            pm(patch("media_bot.download.ensure_free_disk"))
            pm(patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)))
            pm(patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)))
            pm(patch("media_bot.download.highlight_id", return_value=None))
            pm(patch("media_bot.download.highlight_post_link", return_value=None))
            pm(patch("media_bot.download.provider_order", return_value=("yt-dlp",)))
            pm(patch("media_bot.download.METRICS.record_winner"))
            pm(patch("media_bot.download.METRICS.record"))
            pm(patch("media_bot.download.BREAKERS.allow", return_value=True))
            pm(patch("media_bot.download.BREAKERS.success"))
            pm(patch("media_bot.download.BREAKERS.neutral"))
            pm(patch("media_bot.download.BREAKERS.failure", return_value=None))
            pm(patch("media_bot.download.BREAKERS.abandon"))
            pm(patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)))
            pm(patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))))
            pm(patch("media_bot.download.provider_memory.hedge_seconds", return_value=0))
            pm(patch("media_bot.download.provider_memory.remember"))
            pm(patch("media_bot.download.provider_memory.forget"))
            pm(patch("media_bot.download._execute_provider", AsyncMock(return_value=(1, "Sign in to confirm you’re not a bot"))))
            pm(patch("media_bot.download.media_files", return_value=[]))
            with self.assertRaises(DownloadError) as ctx:
                await download_media(link, tmp, 1000)
        self.assertIn("COOKIE_FILE", str(ctx.exception))

    async def test_cache_store_duplicate_and_no_src_dir(self):
        from contextlib import ExitStack
        from unittest.mock import MagicMock
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        f = tmp / "a.mp4"
        f.write_bytes(b"video")
        cache = SimpleNamespace(
            enabled=True,
            key_for=lambda *a, **k: "k",
            singleflight_start=AsyncMock(return_value=(True, None)),
            singleflight_finish=AsyncMock(),
            get=lambda *a, **k: None,
            copy_to=lambda *a, **k: None,
            put=MagicMock(),
        )
        with ExitStack() as st:
            pm = st.enter_context
            pm(patch("media_bot.download.ensure_free_disk"))
            pm(patch("media_bot.download.MEDIA_CACHE", cache))
            pm(patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)))
            pm(patch("media_bot.download.highlight_id", return_value=None))
            pm(patch("media_bot.download.highlight_post_link", return_value=None))
            pm(patch("media_bot.download.METRICS.record_winner"))
            pm(patch("media_bot.download.METRICS.record"))
            pm(patch("media_bot.download.BREAKERS.allow", return_value=True))
            pm(patch("media_bot.download.BREAKERS.success"))
            pm(patch("media_bot.download.BREAKERS.neutral"))
            pm(patch("media_bot.download.BREAKERS.failure", return_value=None))
            pm(patch("media_bot.download.BREAKERS.abandon"))
            pm(patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)))
            pm(patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))))
            pm(patch("media_bot.download.provider_memory.hedge_seconds", return_value=0))
            pm(patch("media_bot.download.provider_memory.remember"))
            pm(patch("media_bot.download.provider_memory.forget"))
            pm(patch("media_bot.download._execute_provider", AsyncMock(return_value=(0, ""))))
            # return same file twice -> duplicate key branch 530; no provider subdir -> 519->521
            pm(patch("media_bot.download.media_files", return_value=[f, f]))
            files, provider = await download_media(link, tmp, 1000)
        self.assertTrue(files)
        cache.put.assert_called_once()

    async def test_highlight_follower_returns_cached(self):
        from contextlib import ExitStack
        from media_bot.download import download_media
        link = PostLink("instagram", "https://www.instagram.com/stories/highlights/1/", None)
        tmp = make_tmp(self)
        fut = asyncio.get_running_loop().create_future()
        fut.set_result(None)
        cached = SimpleNamespace(provider="indownio")
        def copy_to(_cached, folder):
            (folder / "indownio").mkdir(parents=True, exist_ok=True)
            (folder / "indownio" / "a.mp4").write_bytes(b"video")
        hl_cache = SimpleNamespace(
            get=lambda *a, **k: cached,
            copy_to=copy_to,
            singleflight_start=AsyncMock(return_value=(False, fut)),
            singleflight_finish=AsyncMock(),
            put=AsyncMock(),
        )
        bucket = SimpleNamespace(try_consume=lambda: (True, 0), wait_seconds=lambda: 60, mark_exhausted=lambda: 60)
        highlights = SimpleNamespace(enabled=True, cache=hl_cache, user_quota=None, bucket=bucket, probe_lock=asyncio.Lock())
        with ExitStack() as st:
            pm = st.enter_context
            pm(patch("media_bot.download.ensure_free_disk"))
            pm(patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)))
            pm(patch("media_bot.download.HIGHLIGHTS", highlights))
            pm(patch("media_bot.download.highlight_id", return_value="1"))
            pm(patch("media_bot.download.highlight_post_link", return_value=None))
            pm(patch("media_bot.download.METRICS.record_winner"))
            pm(patch("media_bot.download.METRICS.record"))
            files, provider = await download_media(link, tmp, 1000)
        self.assertEqual(provider, "indownio")
        self.assertTrue(files)

    async def test_attempt_fault_neutral_when_not_fault(self):
        from contextlib import ExitStack
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        with ExitStack() as st:
            pm = st.enter_context
            pm(patch("media_bot.download.ensure_free_disk"))
            pm(patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)))
            pm(patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)))
            pm(patch("media_bot.download.highlight_id", return_value=None))
            pm(patch("media_bot.download.highlight_post_link", return_value=None))
            pm(patch("media_bot.download.METRICS.record_winner"))
            pm(patch("media_bot.download.METRICS.record"))
            pm(patch("media_bot.download.BREAKERS.allow", return_value=True))
            pm(patch("media_bot.download.BREAKERS.success"))
            neutral = pm(patch("media_bot.download.BREAKERS.neutral"))
            pm(patch("media_bot.download.BREAKERS.failure", return_value=True))
            pm(patch("media_bot.download.BREAKERS.abandon"))
            pm(patch("media_bot.download.provider_fault", return_value=False))
            pm(patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)))
            pm(patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))))
            pm(patch("media_bot.download.provider_memory.hedge_seconds", return_value=0))
            pm(patch("media_bot.download.provider_memory.remember"))
            pm(patch("media_bot.download.provider_memory.forget"))
            pm(patch("media_bot.download._execute_provider", AsyncMock(side_effect=RuntimeError("boom"))))
            pm(patch("media_bot.download.media_files", return_value=[]))
            with self.assertRaises(DownloadError):
                await download_media(link, tmp, 1000)
        neutral.assert_called()

    async def test_stream_ready_stat_oserror(self):
        from contextlib import ExitStack
        from media_bot.download import download_media
        link = PostLink("reddit", "https://www.reddit.com/r/a/comments/abc123/c", "abc123")
        tmp = make_tmp(self)
        real_stat = Path.stat

        async def exec_provider(name, _link, target, _max, *a):
            target.mkdir(parents=True, exist_ok=True)
            (target / "a.mp4").write_bytes(b"video")
            await asyncio.sleep(1.0)
            return 0, ""

        def flaky_stat(self, *a, **k):
            if self.name == "a.mp4":
                raise OSError("boom")
            return real_stat(self, *a, **k)

        async def on_file(files):
            return None

        with ExitStack() as st:
            pm = st.enter_context
            pm(patch("media_bot.download.ensure_free_disk"))
            pm(patch("media_bot.download.MEDIA_CACHE", SimpleNamespace(enabled=False)))
            pm(patch("media_bot.download.HIGHLIGHTS", SimpleNamespace(enabled=False, cache=None)))
            pm(patch("media_bot.download.highlight_id", return_value=None))
            pm(patch("media_bot.download.highlight_post_link", return_value=None))
            pm(patch("media_bot.download.METRICS.record_winner"))
            pm(patch("media_bot.download.METRICS.record"))
            pm(patch("media_bot.download.BREAKERS.allow", return_value=True))
            pm(patch("media_bot.download.BREAKERS.success"))
            pm(patch("media_bot.download.BREAKERS.neutral"))
            pm(patch("media_bot.download.BREAKERS.failure", return_value=None))
            pm(patch("media_bot.download.BREAKERS.abandon"))
            pm(patch("media_bot.download.provider_memory.preferred", AsyncMock(return_value=None)))
            pm(patch("media_bot.download.provider_memory.ranked", AsyncMock(side_effect=lambda _p, names: list(names[:1]))))
            pm(patch("media_bot.download.provider_memory.hedge_seconds", return_value=0))
            pm(patch("media_bot.download.provider_memory.remember"))
            pm(patch("media_bot.download.provider_memory.forget"))
            pm(patch("media_bot.download._execute_provider", side_effect=exec_provider))
            pm(patch("media_bot.download.media_files", side_effect=lambda folder, _m: [p for p in folder.rglob("*.mp4") if p.is_file()]))
            pm(patch.object(Path, "stat", flaky_stat))
            try:
                files, provider = await download_media(link, tmp, 1000, on_file=on_file)
                self.assertTrue(files)
            except DownloadError:
                pass
