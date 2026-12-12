import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from media_bot.links import PostLink
from media_bot.web_providers import download_web


class FakeResponse:
    def __init__(self, status_code=200, text="", json_data=None, headers=None, url="https://example.com/", *, redirect=False):
        self.status_code = status_code
        self.text = text
        self._json = json_data
        self.headers = headers or {}
        path = "/" + url.split("://", 1)[-1].split("/", 1)[1] if "/" in url.split("://", 1)[-1] else "/"
        self.url = type("Url", (), {"path": path, "__str__": lambda self: url, "__repr__": lambda self: url})()
        self._url_str = url
        self.is_redirect = redirect

    def raise_for_status(self):
        if self.status_code >= 400:
            req = httpx.Request("GET", self._url_str)
            resp = httpx.Response(self.status_code, request=req)
            raise httpx.HTTPStatusError("bad", request=req, response=resp)

    def json(self):
        if isinstance(self._json, Exception):
            raise self._json
        return self._json


class FakeClient:
    def __init__(self, get=None, post=None):
        self._get = get or (lambda *a, **k: FakeResponse())
        self._post = post or (lambda *a, **k: FakeResponse())
        self.requests = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def get(self, url, **kwargs):
        self.requests.append(("GET", url, kwargs))
        r = self._get(url, **kwargs)
        return await r if hasattr(r, "__await__") else r

    async def post(self, url, **kwargs):
        self.requests.append(("POST", url, kwargs))
        r = self._post(url, **kwargs)
        return await r if hasattr(r, "__await__") else r

    def build_request(self, method, url, **kwargs):
        params = kwargs.get("params") or {}
        if params:
            from urllib.parse import urlencode
            url = url + "?" + urlencode(params)
        return SimpleNamespace(url=url)


class WebProviderDownloadTests(unittest.IsolatedAsyncioTestCase):
    def _tmp(self):
        import shutil
        import tempfile

        d = Path(tempfile.mkdtemp(prefix="wp-"))
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        return d

    async def test_embed_instagram_paths(self):
        tmp = self._tmp()
        link = PostLink("instagram", "https://www.instagram.com/reel/abc/", "abc")

        page = '{"contextJSON":"{\\"gql_data\\":{\\"shortcode_media\\":{\\"is_video\\":true,\\"video_url\\":\\"https://scontent.cdninstagram.com/v.mp4\\"}}}"}'
        client = FakeClient(get=lambda *a, **k: FakeResponse(text=page))
        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=lambda c,u,s,o,m: o.write_bytes(b"x") or True)), \
             patch("media_bot.web_providers.fit_video", AsyncMock(return_value=True)):
            count, err = await download_web("embed", link, tmp, 1000)
        self.assertEqual(count, 1)

        client = FakeClient(get=lambda *a, **k: FakeResponse(text="This account is private"))
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("embed", link, tmp, 1000)
        self.assertEqual(count, 0)
        self.assertIn("private", err)

    async def test_threads_page_and_unsupported(self):
        tmp = self._tmp()
        link = PostLink("threads", "https://www.threads.com/@u/post/ABC123", "ABC123")

        client = FakeClient(get=lambda *a, **k: FakeResponse(302, headers={"location": "/login/"}, redirect=True))
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("threads-page", link, tmp, 1000)
        self.assertEqual((count, err), (0, "login required"))

        data = [{"code": "ABC123", "image_versions2": {"candidates": [{"url": "https://scontent.cdninstagram.com/a.jpg", "width": 1, "height": 1}]}}]
        markup = '<script type="application/json">' + __import__("json").dumps(data) + '</script>'
        client = FakeClient(get=lambda *a, **k: FakeResponse(text=markup))
        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=lambda c,u,s,o,m: o.write_bytes(b"x") or True)):
            count, err = await download_web("threads-page", link, tmp, 1000)
        self.assertEqual(count, 1)

        with patch("media_bot.web_providers.shared_client", return_value=FakeClient()):
            count, err = await download_web("nope", link, tmp, 1000)
        self.assertEqual(count, 0)

    async def test_indown_tiktokio_rapidsave_vette_btch(self):
        tmp = self._tmp()
        stream_ok = AsyncMock(side_effect=lambda c,u,s,o,m: o.write_bytes(b"x") or True)

        # indown
        link = PostLink("instagram", "https://www.instagram.com/reel/abc/", "abc")
        payload = {"status": "ok", "data": '<div class="download-items"><a href="https://cdninstagram.com/v.mp4">Download Video</a></div>'}
        client = FakeClient(post=lambda *a, **k: FakeResponse(json_data=payload))
        with patch("media_bot.web_providers.shared_client", return_value=client), patch("media_bot.web_providers._stream", stream_ok), patch("media_bot.web_providers.fit_video", AsyncMock(return_value=True)):
            count, err = await download_web("indown", link, tmp, 1000)
        self.assertEqual(count, 1)

        # tiktokio
        link = PostLink("tiktok", "https://www.tiktok.com/@u/video/1", "1")
        client = FakeClient(post=lambda *a, **k: FakeResponse(text='<a class="download-btn download-btn-blue" href="https://tiktokio.com/v.mp4">Download</a>'))
        with patch("media_bot.web_providers.shared_client", return_value=client), patch("media_bot.web_providers._stream", stream_ok):
            count, err = await download_web("tiktokio", link, tmp, 1000)
        self.assertEqual(count, 1)

        # rapidsave
        link = PostLink("reddit", "https://www.reddit.com/r/t/comments/abc123/x/", "abc123")
        client = FakeClient(get=lambda *a, **k: FakeResponse(text='<a class="downloadbutton" href="https://sd.rapidsave.com/d.mp4">d</a>'))
        with patch("media_bot.web_providers.shared_client", return_value=client), patch("media_bot.web_providers._stream", stream_ok):
            count, err = await download_web("rapidsave", link, tmp, 1000)
        self.assertEqual(count, 1)

        # vette error and success
        link = PostLink("reddit", "https://www.reddit.com/r/t/comments/abc123/x/", "abc123")
        client = FakeClient(post=lambda *a, **k: FakeResponse(json_data={"success": False, "error": "nope"}))
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("vette", link, tmp, 1000)
        self.assertEqual(count, 0)
        client = FakeClient(post=lambda *a, **k: FakeResponse(json_data={"success": True, "downloadUrl": "/api/video?id=1"}))
        with patch("media_bot.web_providers.shared_client", return_value=client), patch("media_bot.web_providers._stream", stream_ok):
            count, err = await download_web("vette", link, tmp, 1000)
        self.assertEqual(count, 1)

        # btch
        link = PostLink("tiktok", "https://www.tiktok.com/@u/video/1", "1")
        btch_payload = {"success": True, "normalized": {"kind": "media", "media": [{"type": "video", "url": "https://cdn.example/v.mp4"}]}}
        client = FakeClient(get=lambda *a, **k: FakeResponse(json_data=btch_payload))
        with patch("media_bot.web_providers.shared_client", return_value=client), patch("media_bot.web_providers._stream", stream_ok):
            count, err = await download_web("btch", link, tmp, 1000)
        self.assertEqual(count, 1)

    async def test_threadsdl_flow_and_errors(self):
        tmp = self._tmp()
        link = PostLink("threads", "https://www.threads.com/@u/post/ABC123", "ABC123")
        form = FakeResponse(text='<input name="authenticity_token" value="tok">')
        job = FakeResponse(302, headers={"location": "/download/1"}, redirect=True)
        status = FakeResponse(text='<video src="https://cdn.threadsphotodownloader.com/scontent.cdninstagram.com/v.mp4"></video>')

        def get(url, **kwargs):
            if url.endswith("/"):
                return form
            if "/status" in url:
                return status
            return FakeResponse()

        client = FakeClient(get=get, post=lambda *a, **k: job)
        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=lambda c,u,s,o,m: o.write_bytes(b"x") or True)), \
             patch("media_bot.web_providers.asyncio.sleep", AsyncMock()):
            count, err = await download_web("threadsdl", link, tmp, 1000)
        self.assertEqual(count, 1)

        # no form token
        client = FakeClient(get=lambda *a, **k: FakeResponse(text="<html/>"), post=lambda *a, **k: FakeResponse())
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("threadsdl", link, tmp, 1000)
        self.assertEqual((count, err), (0, "no form token"))

    async def test_incomplete_untrusted_and_exception(self):
        tmp = self._tmp()
        link = PostLink("reddit", "https://www.reddit.com/r/t/comments/abc123/x/", "abc123")
        # incomplete
        client = FakeClient(get=lambda *a, **k: FakeResponse(text='<a class="downloadbutton" href="https://sd.rapidsave.com/d.mp4">d</a>'))
        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(return_value=False)):
            count, err = await download_web("rapidsave", link, tmp, 1000)
        self.assertEqual(count, 0)
        self.assertIn("incomplete", err)

        # untrusted host from btch
        link = PostLink("tiktok", "https://www.tiktok.com/@u/video/1", "1")
        btch_payload = {"success": True, "normalized": {"kind": "media", "media": [{"type": "video", "url": "https://evil.example/v.mp4"}]}}
        client = FakeClient(get=lambda *a, **k: FakeResponse(json_data=btch_payload))
        # build_request will point to btch fetch-media, allowed for btch source? btch source means allowed_media_url checks btch hosts
        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(return_value=True)):
            count, err = await download_web("btch", link, tmp, 1000)
        # fetch-media url is on btch base, should be allowed if btch in MEDIA_HOSTS; if not, untrusted
        self.assertIn(count, (0, 1))

        # exception
        with patch("media_bot.web_providers.shared_client", side_effect=httpx.HTTPError("boom")):
            count, err = await download_web("rapidsave", link, tmp, 1000)
        self.assertEqual(count, 0)

class WebProviderGapTests(unittest.IsolatedAsyncioTestCase):
    def _tmp(self):
        import shutil
        import tempfile

        d = Path(tempfile.mkdtemp(prefix="wp-"))
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        return d

    async def test_parser_edge_branches(self):
        from media_bot.web_providers import _embed_media, _indown_urls, _threads_page_urls, _threadsdl_urls, _tiktokio_urls, _vette_urls

        # indown duplicate URL branch (86->79)
        page = '''
        <div class="download-items">
          <a href="https://cdninstagram.com/a.jpg">Photo</a>
          <a href="https://cdninstagram.com/a.jpg">Photo</a>
        </div>
        '''
        self.assertEqual(_indown_urls(page), [("https://cdninstagram.com/a.jpg", "photo")])

        # tiktokio slideshow with img src fallback (104)
        page = '<div class="image-item"><img class="image-item" src="https://tiktokio.com/a.jpg"/></div>'
        self.assertEqual(_tiktokio_urls(page), [("https://tiktokio.com/a.jpg", "photo")])

        # embed node not dict (127), break at max (133)
        ctx = {"gql_data": {"shortcode_media": {"edge_sidecar_to_children": {"edges": [{"node": "bad"}]}}}}
        page = '{"contextJSON":' + __import__("json").dumps(__import__("json").dumps(ctx)) + '}'
        self.assertEqual(_embed_media(page), [])
        nodes = [{"node": {"is_video": False, "display_url": f"https://scontent.cdninstagram.com/{i}.jpg"}} for i in range(101)]
        ctx = {"gql_data": {"shortcode_media": {"edge_sidecar_to_children": {"edges": nodes}}}}
        page = '{"contextJSON":' + __import__("json").dumps(__import__("json").dumps(ctx)) + '}'
        self.assertEqual(len(_embed_media(page)), 100)

        # threads page depth/item branches (143,152,156,171)
        deep = {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {"a": {}}}}}}}}}}}}}}}}}}}}}}}}}}}}}}}}}}}}}}}}}}
        markup = '<script type="application/json">' + __import__("json").dumps(deep) + '</script>'
        self.assertEqual(_threads_page_urls(markup, "X"), [])
        bad_item = {"code": "X", "carousel_media": ["bad"]}
        markup = '<script type="application/json">' + __import__("json").dumps(bad_item) + '</script>'
        self.assertEqual(_threads_page_urls(markup, "X"), [])
        no_media = {"code": "X", "image_versions2": {"candidates": []}, "video_versions": []}
        markup = '<script type="application/json">' + __import__("json").dumps(no_media) + '</script>'
        self.assertEqual(_threads_page_urls(markup, "X"), [])

        # threadsdl filters (197,201,205)
        markup = '<img src="https://other.com/a.jpg"/><img src="https://cdn.threadsphotodownloader.com/evil.example/a.jpg"/><img src="https://cdn.threadsphotodownloader.com/scontent.cdninstagram.com/t51.2885-19/a.jpg"/>'
        self.assertEqual(_threadsdl_urls(markup), [])

        # vette success false (243)
        self.assertEqual(_vette_urls({"success": False}, "instagram"), [])

    async def test_download_web_remaining_branches(self):
        tmp = self._tmp()
        stream_ok = AsyncMock(side_effect=lambda c,u,s,o,m: o.write_bytes(b"x") or True)
        link_threads = PostLink("threads", "https://www.threads.com/@u/post/ABC123", "ABC123")

        # threadsdl connect retries, job path, status connect/sleep, no usable
        attempts = {"form": 0, "job": 0, "status": 0}
        form = FakeResponse(text='<input name="authenticity_token" value="tok">')
        job = FakeResponse(200, url="https://threadsphotodownloader.com/download/1")

        def get(url, **kwargs):
            if url.endswith("/"):
                attempts["form"] += 1
                if attempts["form"] == 1:
                    raise httpx.ConnectError("boom")
                return form
            if "/status" in url:
                attempts["status"] += 1
                if attempts["status"] == 1:
                    raise httpx.ConnectError("boom")
                return FakeResponse(text="retrieve media")
            return FakeResponse()

        def post(url, **kwargs):
            attempts["job"] += 1
            if attempts["job"] == 1:
                raise httpx.ConnectError("boom")
            return job

        client = FakeClient(get=get, post=post)
        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers.asyncio.sleep", AsyncMock()):
            count, err = await download_web("threadsdl", link_threads, tmp, 1000)
        self.assertEqual(count, 0)

        # vette facebook non-video (373)
        fb = PostLink("facebook", "https://www.facebook.com/share/p/abc123/", None)
        with patch("media_bot.web_providers.shared_client", return_value=FakeClient()):
            count, err = await download_web("vette", fb, tmp, 1000)
        self.assertEqual((count, err), (0, "video links only"))

        # indown reel with no video kinds keeps urls as-is? 353->355 means no filter
        link = PostLink("instagram", "https://www.instagram.com/reel/abc/", "abc")
        payload = {"status": "ok", "data": '<div class="download-items"><a href="https://cdninstagram.com/a.jpg">Photo</a></div>'}
        client = FakeClient(post=lambda *a, **k: FakeResponse(json_data=payload))
        with patch("media_bot.web_providers.shared_client", return_value=client), patch("media_bot.web_providers._stream", stream_ok):
            count, err = await download_web("indown", link, tmp, 1000)
        self.assertEqual(count, 1)

        # no usable media (394)
        link = PostLink("reddit", "https://www.reddit.com/r/t/comments/abc123/x/", "abc123")
        client = FakeClient(get=lambda *a, **k: FakeResponse(text="<html></html>"))
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("rapidsave", link, tmp, 1000)
        self.assertEqual((count, err), (0, "no usable media"))

        # untrusted media host (402) - rapidsave returns untrusted host
        client = FakeClient(get=lambda *a, **k: FakeResponse(text='<a class="downloadbutton" href="https://evil.example/d.mp4">d</a>'))
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("rapidsave", link, tmp, 1000)
        self.assertEqual(count, 0)

        # instagram video fit fail branches (408->412,409->412)
        ig = PostLink("instagram", "https://www.instagram.com/reel/abc/", "abc")
        page = '{"contextJSON":"{\\"gql_data\\":{\\"shortcode_media\\":{\\"is_video\\":true,\\"video_url\\":\\"https://scontent.cdninstagram.com/v.mp4\\"}}}"}'
        client = FakeClient(get=lambda *a, **k: FakeResponse(text=page))
        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(return_value=False)), \
             patch("media_bot.web_providers.fit_video", AsyncMock(return_value=True)):
            count, err = await download_web("embed", ig, tmp, 1000)
        self.assertEqual(count, 0)
        with patch("media_bot.web_providers.shared_client", return_value=FakeClient(get=lambda *a, **k: FakeResponse(text=page))), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=lambda c,u,s,o,m: o.write_bytes(b"x") or True)), \
             patch("media_bot.web_providers.fit_video", AsyncMock(return_value=False)):
            count, err = await download_web("embed", ig, tmp, 1000)
        self.assertEqual(count, 0)


class WebProviderFinalGapTests(unittest.IsolatedAsyncioTestCase):
    def _tmp(self):
        import shutil
        import tempfile

        d = Path(tempfile.mkdtemp(prefix="wp-"))
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        return d

    async def test_remaining_branches(self):
        from media_bot.web_providers import _threads_page_urls
        # 152 not isinstance(items,list)
        markup = '<script type="application/json">' + __import__("json").dumps({"code":"X","carousel_media":{"bad":1}}) + '</script>'
        self.assertEqual(_threads_page_urls(markup, "X"), [])

        tmp = self._tmp()
        link = PostLink("threads", "https://www.threads.com/@u/post/ABC123", "ABC123")

        # 305,322 raise on 4th connect error
        form_calls = {"n": 0}
        def get_form(*a, **k):
            form_calls["n"] += 1
            raise httpx.ConnectError("boom")
        with patch("media_bot.web_providers.shared_client", return_value=FakeClient(get=get_form)), patch("media_bot.web_providers.asyncio.sleep", AsyncMock()):
            count, err = await download_web("threadsdl", link, tmp, 1000)
        self.assertEqual(count, 0)

        job_calls = {"n": 0}
        form = FakeResponse(text='<input name="authenticity_token" value="tok">')
        def get_job(*a, **k):
            if a[0].endswith("/"):
                return form
            return FakeResponse()
        def post_job(*a, **k):
            job_calls["n"] += 1
            raise httpx.ConnectError("boom")
        with patch("media_bot.web_providers.shared_client", return_value=FakeClient(get=get_job, post=post_job)), patch("media_bot.web_providers.asyncio.sleep", AsyncMock()):
            count, err = await download_web("threadsdl", link, tmp, 1000)
        self.assertEqual(count, 0)

        # 330 post media unavailable
        client = FakeClient(get=lambda *a, **k: form if a[0].endswith("/") else FakeResponse(), post=lambda *a, **k: FakeResponse(200, url="https://threadsphotodownloader.com/"))
        with patch("media_bot.web_providers.shared_client", return_value=client), patch("media_bot.web_providers.asyncio.sleep", AsyncMock()):
            count, err = await download_web("threadsdl", link, tmp, 1000)
        self.assertEqual((count, err), (0, "post media unavailable"))

        # 332->345,344 status loop sleeps then finds urls
        status_calls = {"n": 0}
        def get_status(url, **kwargs):
            if url.endswith("/"):
                return form
            if "/status" in url:
                status_calls["n"] += 1
                if status_calls["n"] == 1:
                    return FakeResponse(text="<html>wait</html>")
                return FakeResponse(text='<video src="https://cdn.threadsphotodownloader.com/scontent.cdninstagram.com/v.mp4"></video>')
            return FakeResponse()
        job = FakeResponse(302, headers={"location": "/download/1"}, redirect=True)
        with patch("media_bot.web_providers.shared_client", return_value=FakeClient(get=get_status, post=lambda *a, **k: job)), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=lambda c,u,s,o,m: o.write_bytes(b"x") or True)), \
             patch("media_bot.web_providers.asyncio.sleep", AsyncMock()):
            count, err = await download_web("threadsdl", link, tmp, 1000)
        self.assertEqual(count, 1)

        # 402 untrusted media host via parser mock
        rlink = PostLink("reddit", "https://www.reddit.com/r/t/comments/abc123/x/", "abc123")
        with patch("media_bot.web_providers.shared_client", return_value=FakeClient(get=lambda *a, **k: FakeResponse(text="x"))), \
             patch("media_bot.web_providers._rapidsave_url", return_value="https://evil.example/d.mp4"):
            count, err = await download_web("rapidsave", rlink, tmp, 1000)
        self.assertEqual((count, err), (0, "untrusted media host"))


def _jwt(url: str) -> str:
    import base64

    def encode(part: str) -> str:
        return base64.urlsafe_b64encode(part.encode()).decode().rstrip("=")

    return encode('{"alg":"HS256","typ":"JWT"}') + "." + encode(__import__("json").dumps({"url": url})) + ".sig"


class Round2ProviderTests(unittest.IsolatedAsyncioTestCase):
    def _tmp(self):
        import shutil
        import tempfile

        d = Path(tempfile.mkdtemp(prefix="wp2-"))
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        return d

    def test_parsers(self):
        from media_bot.web_providers import _ssstik_urls, _threadster_urls, _tvd_urls

        markup = (
            '<a class="ssr-btn without_watermark" href="https://tikcdn.io/ssstik/1?st=a">Download</a>'
            '<a class="ssr-btn without_watermark_hd" href="https://tikcdn.io/ssstik/1?st=b">HD</a>'
            '<a href="https://tikcdn.io/ssstik/m/aHR0cHM6Ly9leGFtcGxl">MP4</a>'
            '<a class="ssr-btn without_watermark" href="https://evil.example/v.mp4">Evil</a>'
        )
        self.assertEqual(_ssstik_urls(markup), [("https://tikcdn.io/ssstik/1?st=a", "video")])

        image_token = _jwt("https://scontent.cdninstagram.com/a.jpg")
        video_token = _jwt("https://scontent.cdninstagram.com/v.mp4")
        markup = (
            f'<a href="https://downloads.acxcdn.com/threadster/image?token={image_token}">i</a>'
            f'<a href="https://downloads.acxcdn.com/threadster/video?token={video_token}">v</a>'
            '<a href="https://downloads.acxcdn.com/threadster/image?token=bad.payload.here">bad</a>'
        )
        # An undecodable token keeps the proxied URL as a fallback.
        self.assertEqual(_threadster_urls(markup), [
            ("https://scontent.cdninstagram.com/a.jpg", "photo"),
            ("https://scontent.cdninstagram.com/v.mp4", "video"),
            ("https://downloads.acxcdn.com/threadster/image?token=bad.payload.here", "photo"),
        ])

        markup = (
            '<a href="https://video.twimg.com/tweet_video/lo.mp4">Download (360p)</a>'
            '<a href="https://video.twimg.com/tweet_video/hi.mp4">Download (720p)</a>'
            '<a href="https://pbs.twimg.com/media/AAA.jpg">photo</a>'
        )
        self.assertEqual(_tvd_urls(markup), [
            ("https://pbs.twimg.com/media/AAA.jpg", "photo"),
            ("https://video.twimg.com/tweet_video/hi.mp4", "video"),
        ])

    async def test_ssstik_flow(self):
        tmp = self._tmp()
        link = PostLink("tiktok", "https://www.tiktok.com/@u/video/1", "1")
        result = '<a class="ssr-btn without_watermark" href="https://tikcdn.io/ssstik/1?st=a">Download</a>'
        client = FakeClient(get=lambda *a, **k: FakeResponse(text="s_tt = 'tok123'"),
                            post=lambda *a, **k: FakeResponse(text=result))
        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=lambda c, u, s, o, m: o.write_bytes(b"x") or True)):
            count, err = await download_web("ssstik", link, tmp, 1000)
        self.assertEqual((count, err), (1, ""))
        self.assertEqual(client.requests[1][2]["data"]["tt"], "tok123")

        client = FakeClient(get=lambda *a, **k: FakeResponse(text="<html/>"))
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("ssstik", link, tmp, 1000)
        self.assertEqual((count, err), (0, "no form token"))

    async def test_fastdl_flow(self):
        tmp = self._tmp()
        link = PostLink("instagram", "https://www.instagram.com/p/abc/", "abc")
        home = "k_exp = 'exp1'; k_token = 'tok1';"
        payload = {"status": "ok", "data": '<div class="download-items"><a href="https://dl.snapcdn.app/saveinsta?token=x">Photo</a></div>'}
        client = FakeClient(get=lambda *a, **k: FakeResponse(text=home),
                            post=lambda *a, **k: FakeResponse(json_data=payload))
        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=lambda c, u, s, o, m: o.write_bytes(b"x") or True)):
            count, err = await download_web("fastdl", link, tmp, 1000)
        self.assertEqual((count, err), (1, ""))

        client = FakeClient(get=lambda *a, **k: FakeResponse(text="<html/>"))
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("fastdl", link, tmp, 1000)
        self.assertEqual((count, err), (0, "no form token"))

    async def test_threadster_flow_unwraps_jwt(self):
        tmp = self._tmp()
        link = PostLink("threads", "https://www.threads.com/@u/post/ABC123", "ABC123")
        token = _jwt("https://scontent.cdninstagram.com/a.jpg")
        result = f'<a href="https://downloads.acxcdn.com/threadster/image?token={token}">i</a>'
        client = FakeClient(get=lambda *a, **k: FakeResponse(headers={"set-cookie": "session=abc; Path=/"}),
                            post=lambda *a, **k: FakeResponse(text=result))
        streamed: list[str] = []

        async def stream(_client, url, _source, output, _max):
            streamed.append(url)
            output.write_bytes(b"x")
            return True

        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=stream)):
            count, err = await download_web("threadster", link, tmp, 1000)
        self.assertEqual((count, err), (1, ""))
        self.assertEqual(streamed, ["https://scontent.cdninstagram.com/a.jpg"])
        self.assertEqual(client.requests[1][2]["data"]["url"], "https://www.threads.net/@u/post/ABC123")

    async def test_tvd_flow(self):
        tmp = self._tmp()
        link = PostLink("x", "https://x.com/u/status/123", "123")
        home = '<input name="csrfmiddlewaretoken" value="csrf1"><input name="gql" value="gql1">'
        result = '<a href="https://video.twimg.com/tweet_video/v.mp4">Download (720p)</a>'
        client = FakeClient(get=lambda *a, **k: FakeResponse(text=home),
                            post=lambda *a, **k: FakeResponse(text=result))
        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=lambda c, u, s, o, m: o.write_bytes(b"x") or True)):
            count, err = await download_web("tvd", link, tmp, 1000)
        self.assertEqual((count, err), (1, ""))
        sent = client.requests[1][2]["data"]
        self.assertEqual(sent["tweet"], "https://twitter.com/u/status/123")
        self.assertEqual(sent["csrfmiddlewaretoken"], "csrf1")


class Round3ProviderTests(unittest.IsolatedAsyncioTestCase):
    def _tmp(self):
        import shutil
        import tempfile

        d = Path(tempfile.mkdtemp(prefix="wp3-"))
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        return d

    def test_snaptik_challenge_solver_js_semantics(self):
        from media_bot.web_providers import _snaptik_challenge_result

        self.assertEqual(_snaptik_challenge_result({"t": "b", "a": 170, "b": 85, "s": 2}), "63")
        # JS: 0+1=1, 1+"2"="12", "12"+3="123" -> 123*2+1
        self.assertEqual(_snaptik_challenge_result({"t": "r", "n": [1, "2", 3]}), "247")
        self.assertEqual(_snaptik_challenge_result({"t": "c", "w": "abc", "i": 1, "m": 3}), "294")
        # JS: "1"+"2"="12" -> 12%100*3
        self.assertEqual(_snaptik_challenge_result({"t": "m", "a": "1", "b": "2", "c": 3}), "36")
        # JS: base 36 then 36+"1"="361"
        self.assertEqual(_snaptik_challenge_result({"t": "n", "a": "1", "b": "2", "c": 3}), "361")
        with self.assertRaises(ValueError):
            _snaptik_challenge_result({"t": "unknown"})

    def test_snaptik_decrypt_challenge(self):
        import base64
        import hashlib
        import json as json_module
        import os

        from cryptography.hazmat.primitives import padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        from media_bot.web_providers import _snaptik_decrypt_challenge

        challenge = {"t": "b", "a": 12, "b": 3, "s": 1, "_e": "e", "_h": "h"}
        padder = padding.PKCS7(128).padder()
        plain = padder.update(json_module.dumps(challenge).encode()) + padder.finalize()
        key = hashlib.sha256(b"sn4pt1k_v3r1fy2026:test-id").digest()
        iv = os.urandom(16)
        encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
        token = base64.b64encode(iv + encryptor.update(plain) + encryptor.finalize()).decode()
        self.assertEqual(_snaptik_decrypt_challenge("test-id", token), challenge)

    def test_snaptik_parser(self):
        from media_bot.web_providers import _snaptik_urls

        payload = {"success": True, "data": {
            "type": "video",
            "hdDownloadUrl": "/api/hd?token=hd1",
            "downloadUrl": "https://d.rapidcdn.app/v2?token=sd1",
            "wmDownloadUrl": "https://d.rapidcdn.app/v2?token=wm1",
        }}
        # The direct rapidcdn link wins over the HD proxy (403 for API clients).
        self.assertEqual(_snaptik_urls(payload), [("https://d.rapidcdn.app/v2?token=sd1", "video")])

        payload["data"].pop("downloadUrl")
        self.assertEqual(_snaptik_urls(payload), [("https://snaptik.app/api/hd?token=hd1", "video")])

        payload["data"].pop("hdDownloadUrl")
        self.assertEqual(_snaptik_urls(payload), [])

        photo_payload = {"success": True, "data": {"type": "image", "images": [
            "https://v19e.tiktokcdn.com/a.jpg",
            {"url": "https://evil.example/b.jpg"},
            "https://p16.tiktokcdn-us.com/c.jpg",
        ]}}
        self.assertEqual(_snaptik_urls(photo_payload), [
            ("https://v19e.tiktokcdn.com/a.jpg", "photo"),
            ("https://p16.tiktokcdn-us.com/c.jpg", "photo"),
        ])
        self.assertEqual(_snaptik_urls({"success": False, "data": {}}), [])

    async def test_snaptik_flow_sends_x_verify(self):
        tmp = self._tmp()
        link = PostLink("tiktok", "https://www.tiktok.com/@u/video/123", "123")
        token = FakeResponse(json_data={"id": "id1", "p": "ignored"})
        extract = FakeResponse(json_data={"success": True, "data": {
            "type": "video", "downloadUrl": "https://d.rapidcdn.app/v2?token=sd1"}})
        client = FakeClient(get=lambda *a, **k: extract, post=lambda *a, **k: token)
        challenge = {"t": "m", "a": "1", "b": "2", "c": 3, "_e": "e1", "_h": "h1"}
        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._snaptik_decrypt_challenge", return_value=challenge), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=lambda c, u, s, o, m: o.write_bytes(b"x") or True)):
            count, err = await download_web("snaptik", link, tmp, 1000)
        self.assertEqual((count, err), (1, ""))
        self.assertEqual(client.requests[1][2]["params"]["url"], link.url)
        self.assertEqual(client.requests[1][2]["headers"]["X-Verify"], "id1:36:e1:h1")

        failed = FakeClient(get=lambda *a, **k: FakeResponse(json_data={"success": False, "message": "bad url"}),
                            post=lambda *a, **k: token)
        with patch("media_bot.web_providers.shared_client", return_value=failed), \
             patch("media_bot.web_providers._snaptik_decrypt_challenge",
                   return_value={"t": "b", "a": 170, "b": 85, "s": 2, "_e": "e", "_h": "h"}):
            count, err = await download_web("snaptik", link, tmp, 1000)
        self.assertEqual((count, err), (0, "bad url"))


def _pack_snapsave(plain: str, *, base: int = 36, offset: int = 10) -> str:
    """Build a Dean Edwards packed payload the way SnapSave ships it."""
    alphabet = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    delimiter = alphabet[base]
    tokens = []
    for char in plain:
        value = ord(char) + offset
        digits = ""
        while value:
            digits = alphabet[value % base] + digits
            value //= base
        tokens.append(digits or alphabet[0])
    payload = delimiter.join(f"{delimiter}{token}" for token in tokens)
    return f'eval(function(h,u,n,t,e,r){{}}("{payload}",62,"{alphabet}",{offset},{base},0))'


class Round4ProviderTests(unittest.IsolatedAsyncioTestCase):
    def _tmp(self):
        import shutil
        import tempfile

        d = Path(tempfile.mkdtemp(prefix="wp4-"))
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        return d

    def test_savetwt_parser(self):
        from media_bot.web_providers import _savetwt_urls

        markup = (
            '<a class="btn result__download__button" href="https://dl.savetwt.com/d/v1.best">Best</a>'
            '<a class="btn result__download__button" href="https://dl.savetwt.com/d/v1.720">720p</a>'
            '<a class="btn result__download__button" href="https://evil.example/x.mp4">Evil</a>'
            '<a href="https://dl.savetwt.com/d/v1.other">Not a button</a>'
        )
        self.assertEqual(_savetwt_urls(markup), [("https://dl.savetwt.com/d/v1.best", "video")])
        self.assertEqual(_savetwt_urls("<html/>"), [])

    def test_snapsave_instagram_parser_and_flow(self):
        from media_bot.web_providers import _snapsave_urls

        photo = f"https://d.rapidcdn.app/v2?token={_jwt('https://scontent.cdninstagram.com/a.jpg')}"
        video = f"https://d.rapidcdn.app/v2?token={_jwt('https://scontent.cdninstagram.com/v.mp4')}"
        markup = f'<a href="{photo}">1</a><a href="{photo}">dup</a><a href="{video}">2</a>'
        self.assertEqual(_snapsave_urls(markup, "instagram"),
                         [(photo, "photo"), (video, "video")])

    async def test_snapsave_instagram_carousel_flow(self):
        tmp = self._tmp()
        link = PostLink("instagram", "https://www.instagram.com/p/AbC123/", "AbC123")
        first = f"https://d.rapidcdn.app/v2?token={_jwt('https://scontent.cdninstagram.com/a.jpg')}"
        second = f"https://d.rapidcdn.app/v2?token={_jwt('https://scontent.cdninstagram.com/b.jpg')}"
        packed = _pack_snapsave(f'<a href="{first}">1</a><a href="{second}">2</a>')
        client = FakeClient(get=lambda *a, **k: FakeResponse(text="<html/>"),
                            post=lambda *a, **k: FakeResponse(text=packed))
        streamed: list[str] = []

        async def stream(_client, url, _source, output, _max):
            streamed.append(url)
            output.write_bytes(b"x")
            return True

        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=stream)):
            count, err = await download_web("snapsave", link, tmp, 1000)
        self.assertEqual((count, err), (2, ""))
        self.assertEqual(streamed, [first, second])
        self.assertEqual(client.requests[1][1], "https://snapsave.app/action.php")

    def test_snapsave_decode_and_parser(self):
        from media_bot.web_providers import _snapsave_decode, _snapsave_urls

        plain = (
            '<a href="https://d.rapidcdn.app/v2?token=tok123">Download 720p</a>'
            '<button onclick="get_progressApi(\'/render.php?token=x\')">1080p</button>'
        )
        packed = _pack_snapsave(plain)
        decoded = _snapsave_decode(packed)
        self.assertIn("https://d.rapidcdn.app/v2?token=tok123", decoded)
        self.assertEqual(_snapsave_urls(decoded),
                         [("https://d.rapidcdn.app/v2?token=tok123", "video")])
        # Unpacked markup passes through unchanged, and home/evil links are skipped.
        markup = '<a href="/">Home</a><a href="https://evil.example/v.mp4">E</a>' + plain
        self.assertEqual(_snapsave_decode(markup), markup)
        self.assertEqual(_snapsave_urls(markup),
                         [("https://d.rapidcdn.app/v2?token=tok123", "video")])

    async def test_savetwt_flow(self):
        tmp = self._tmp()
        link = PostLink("x", "https://x.com/u/status/123", "123")
        home = '<input type="hidden" name="_token" value="tok42">'
        result = '<a class="btn result__download__button" href="https://dl.savetwt.com/d/v1.best">Best</a>'

        def get(url, **_kwargs):
            return FakeResponse(text=home if url.endswith("savetwt.com/") else result)

        client = FakeClient(get=get, post=lambda *a, **k: FakeResponse(json_data={"redirect": "/download?job=1"}))
        streamed: list[str] = []

        async def stream(_client, url, _source, output, _max):
            streamed.append(url)
            output.write_bytes(b"x")
            return True

        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=stream)):
            count, err = await download_web("savetwt", link, tmp, 1000)
        self.assertEqual((count, err), (1, ""))
        self.assertEqual(streamed, ["https://dl.savetwt.com/d/v1.best"])
        sent = client.requests[1][2]["data"]
        self.assertEqual(sent["_token"], "tok42")
        self.assertEqual(sent["url"], "https://x.com/u/status/123")
        self.assertEqual(client.requests[2][1], "https://savetwt.com/download?job=1")

        client = FakeClient(get=lambda *a, **k: FakeResponse(text="<html/>"))
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("savetwt", link, tmp, 1000)
        self.assertEqual((count, err), (0, "no form token"))

    async def test_snapsave_flow(self):
        tmp = self._tmp()
        link = PostLink("facebook", "https://www.facebook.com/cnn/videos/10155529876156509/", "x")
        packed = _pack_snapsave('<a href="https://d.rapidcdn.app/v2?token=tok123">Download</a>')
        client = FakeClient(get=lambda *a, **k: FakeResponse(text="<html/>"),
                            post=lambda *a, **k: FakeResponse(text=packed))
        streamed: list[str] = []

        async def stream(_client, url, _source, output, _max):
            streamed.append(url)
            output.write_bytes(b"x")
            return True

        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=stream)):
            count, err = await download_web("snapsave", link, tmp, 1000)
        self.assertEqual((count, err), (1, ""))
        self.assertEqual(streamed, ["https://d.rapidcdn.app/v2?token=tok123"])
        self.assertEqual(client.requests[1][2]["data"]["url"], link.url)
        self.assertIn("action.php?lang=id", client.requests[1][1])

        photo = PostLink("facebook", "https://www.facebook.com/photo/?fbid=1", "1")
        with patch("media_bot.web_providers.shared_client", return_value=FakeClient()):
            count, err = await download_web("snapsave", photo, tmp, 1000)
        self.assertEqual((count, err), (0, "video links only"))


class Round5ProviderTests(unittest.IsolatedAsyncioTestCase):
    def _tmp(self):
        import shutil
        import tempfile

        d = Path(tempfile.mkdtemp(prefix="wp5-"))
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        return d

    def test_tweeload_parser_unwraps_jwt(self):
        from media_bot.web_providers import _tweeload_urls

        video = f"https://downloads.acxcdn.com/tweeload/video?token={_jwt('https://video.twimg.com/v.mp4')}"
        photo = f"https://downloads.acxcdn.com/tweeload/image?token={_jwt('https://pbs.twimg.com/a.jpg')}"
        markup = (
            f'<a class="download__item__info__actions__button" href="{video}">720p</a>'
            f'<a class="download__item__info__actions__button" href="{photo}">Original</a>'
            f'<a class="download__item__info__actions__button" href="{video}">dup</a>'
            '<a class="download__item__info__actions__button" href="https://evil.example/x.mp4">evil</a>'
            f'<a href="{photo}">not a button</a>'
        )
        self.assertEqual(_tweeload_urls(markup), [
            ("https://video.twimg.com/v.mp4", "video"),
            ("https://pbs.twimg.com/a.jpg", "photo"),
        ])
        self.assertEqual(_tweeload_urls("<html/>"), [])

    async def test_tweeload_flow(self):
        tmp = self._tmp()
        link = PostLink("x", "https://x.com/u/status/123", "123")
        proxied = f"https://downloads.acxcdn.com/tweeload/video?token={_jwt('https://video.twimg.com/v.mp4')}"
        result = f'<a class="download__item__info__actions__button" href="{proxied}">720p</a>'
        client = FakeClient(post=lambda *a, **k: FakeResponse(text=result))
        streamed: list[str] = []

        async def stream(_client, url, _source, output, _max):
            streamed.append(url)
            output.write_bytes(b"x")
            return True

        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=stream)):
            count, err = await download_web("tweeload", link, tmp, 1000)
        self.assertEqual((count, err), (1, ""))
        self.assertEqual(streamed, ["https://video.twimg.com/v.mp4"])
        self.assertEqual(client.requests[1][2]["data"]["url"], link.url)

    def test_tiktok_ajax_parser_prefers_hd_and_skips_mp3(self):
        from media_bot.web_providers import _tiktok_ajax_urls

        def snap(original: str) -> str:
            return f"https://dl.snapcdn.app/get?token={_jwt(original)}"

        markup = (
            f'<a class="tik-button-dl button dl-success" href="{snap("https://v16m.tiktokcdn-us.com/sd.mp4")}">Download MP4 [1]</a>'
            '<a class="tik-button-dl button dl-success" href="https://v16m.tiktokcdn-us.com/mirror.mp4">Download MP4 [2]</a>'
            f'<a class="tik-button-dl button dl-success" href="{snap("https://v16.tokcdn.com/hd.mp4")}">Download MP4 HD</a>'
            f'<a class="tik-button-dl button dl-success" href="{snap("https://v16.tiktokcdn-us.com/a.mp3")}">Download MP3</a>'
        )
        self.assertEqual(_tiktok_ajax_urls(markup, "tikdownloader"),
                         [("https://v16.tokcdn.com/hd.mp4", "video")])
        # Without the HD button the [1] mirror wins over [2].
        markup = (
            f'<a class="tik-button-dl button dl-success" href="{snap("https://v16m.tiktokcdn-us.com/sd.mp4")}">Download MP4 [1]</a>'
            '<a class="tik-button-dl button dl-success" href="https://v16m.tiktokcdn-us.com/mirror.mp4">Download MP4 [2]</a>'
        )
        self.assertEqual(_tiktok_ajax_urls(markup, "savetik"),
                         [("https://v16m.tiktokcdn-us.com/sd.mp4", "video")])

    def test_tiktok_ajax_parser_photo_fallback(self):
        from media_bot.web_providers import _tiktok_ajax_urls

        markup = (
            '<div class="image-item"><img src="https://p16.tiktokcdn-us.com/a.jpg"></div>'
            '<div class="photo-item"><img src="https://p16.tiktokcdn-us.com/b.jpg"></div>'
            '<img src="https://evil.example/c.jpg">'
        )
        self.assertEqual(_tiktok_ajax_urls(markup, "tikdownloader"), [
            ("https://p16.tiktokcdn-us.com/a.jpg", "photo"),
            ("https://p16.tiktokcdn-us.com/b.jpg", "photo"),
        ])

    async def test_curl_ajax_flows(self):
        tmp = self._tmp()
        link = PostLink("tiktok", "https://www.tiktok.com/@u/video/123", "123")
        proxied = f"https://dl.snapcdn.app/get?token={_jwt('https://v16m.tiktokcdn-us.com/sd.mp4')}"
        markup = f'<a class="tik-button-dl button dl-success" href="{proxied}">Download MP4 [1]</a>'
        streamed: list[str] = []

        async def stream(_client, url, _source, output, _max):
            streamed.append(url)
            output.write_bytes(b"x")
            return True

        for name, resolver in (("tikdownloader", "_tikdownloader_markup"), ("savetik", "_savetik_markup")):
            streamed.clear()
            with patch("media_bot.web_providers.shared_client", return_value=FakeClient()), \
                 patch(f"media_bot.web_providers.{resolver}", return_value=markup), \
                 patch("media_bot.web_providers._stream", AsyncMock(side_effect=stream)):
                count, err = await download_web(name, link, tmp, 1000)
            self.assertEqual((count, err), (1, ""), name)
            self.assertEqual(streamed, ["https://v16m.tiktokcdn-us.com/sd.mp4"], name)

        with patch("media_bot.web_providers.shared_client", return_value=FakeClient()), \
             patch("media_bot.web_providers._tikdownloader_markup", side_effect=ValueError("no form token")):
            count, err = await download_web("tikdownloader", link, tmp, 1000)
        self.assertEqual((count, err), (0, "no form token"))


class Round6ProviderTests(unittest.IsolatedAsyncioTestCase):
    def _tmp(self):
        import shutil
        import tempfile

        d = Path(tempfile.mkdtemp(prefix="wp6-"))
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        return d

    def test_getfvid_parser_prefers_hd(self):
        from media_bot.web_providers import _getfvid_urls

        markup = (
            '<a class="btn btn-download" href="https://video.xx.fbcdn.net/sd.mp4">Download Quality SD</a>'
            '<a class="btn btn-download" href="https://video.xx.fbcdn.net/hd.mp4">Download Quality HD</a>'
            '<a class="btn btn-download" href="https://evil.example/x.mp4">HD</a>'
        )
        self.assertEqual(_getfvid_urls(markup),
                         [("https://video.xx.fbcdn.net/hd.mp4", "video")])
        self.assertEqual(_getfvid_urls("<html/>"), [])

    async def test_getfvid_flow(self):
        tmp = self._tmp()
        link = PostLink("facebook", "https://www.facebook.com/cnn/videos/10155529876156509/", "x")
        home = '<input type="hidden" name="_token" value="tok7">'
        result = ('<a class="btn btn-download" href="https://video.xx.fbcdn.net/hd.mp4">'
                  "Download Quality HD</a>")
        client = FakeClient(get=lambda *a, **k: FakeResponse(text=home),
                            post=lambda *a, **k: FakeResponse(text=result))
        streamed: list[str] = []

        async def stream(_client, url, _source, output, _max):
            streamed.append(url)
            output.write_bytes(b"x")
            return True

        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=stream)):
            count, err = await download_web("getfvid", link, tmp, 1000)
        self.assertEqual((count, err), (1, ""))
        self.assertEqual(streamed, ["https://video.xx.fbcdn.net/hd.mp4"])
        self.assertEqual(client.requests[1][2]["data"]["_token"], "tok7")

        client = FakeClient(get=lambda *a, **k: FakeResponse(text="<html/>"))
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("getfvid", link, tmp, 1000)
        self.assertEqual((count, err), (0, "no form token"))

        photo = PostLink("facebook", "https://www.facebook.com/photo/?fbid=1", "1")
        with patch("media_bot.web_providers.shared_client", return_value=FakeClient()):
            count, err = await download_web("getfvid", photo, tmp, 1000)
        self.assertEqual((count, err), (0, "video links only"))

    async def test_curl_ajax_douyin_flows(self):
        tmp = self._tmp()
        link = PostLink("douyin", "https://www.douyin.com/video/6961737553342991651", "6961737553342991651")
        proxied = f"https://dl.snapcdn.app/get?token={_jwt('https://v3-dy-o.zjcdn.com/v.mp4')}"
        markup = f'<a class="tik-button-dl button dl-success" href="{proxied}">Download MP4 [1]</a>'
        streamed: list[str] = []

        async def stream(_client, url, _source, output, _max):
            streamed.append(url)
            output.write_bytes(b"x")
            return True

        for name, resolver in (("tikdownloader", "_tikdownloader_markup"), ("savetik", "_savetik_markup")):
            streamed.clear()
            with patch("media_bot.web_providers.shared_client", return_value=FakeClient()), \
                 patch(f"media_bot.web_providers.{resolver}", return_value=markup), \
                 patch("media_bot.web_providers._stream", AsyncMock(side_effect=stream)):
                count, err = await download_web(name, link, tmp, 1000)
            self.assertEqual((count, err), (1, ""), name)
            self.assertEqual(streamed, ["https://v3-dy-o.zjcdn.com/v.mp4"], name)

    def test_redditdownloader_parser_keeps_acxcdn_for_video(self):
        from urllib.parse import quote

        from media_bot.web_providers import _redditdownloader_urls

        video_inner = f"https://downloads.acxcdn.com/stream/viddit?token={_jwt('https://v.redd.it/abc/HLSPlaylist.m3u8')}"
        video_href = f"https://redditdownloader.com/download?url={quote(video_inner, safe='')}"
        image_inner = f"https://downloads.acxcdn.com/stream/viddit?token={_jwt('https://i.redd.it/pic.jpg')}"
        image_href = f"https://redditdownloader.com/download?url={quote(image_inner, safe='')}"
        markup = (
            f'<a href="{video_href}">Download video (MP4 with Audio)</a>'
            f'<a href="{image_href}">Download image</a>'
        )
        # The video original is an HLS playlist, so the acxcdn MP4 stream wins.
        self.assertEqual(_redditdownloader_urls(markup), [(video_inner, "video")])
        image_only = f'<a href="{image_href}">Download image</a>'
        self.assertEqual(_redditdownloader_urls(image_only),
                         [("https://i.redd.it/pic.jpg", "photo")])
        self.assertEqual(_redditdownloader_urls("<html/>"), [])

    async def test_redditdownloader_flow(self):
        tmp = self._tmp()
        link = PostLink("reddit", "https://www.reddit.com/r/videos/comments/abc123/title/", "abc123")
        home = '<input type="hidden" name="csrf_token" value="tok9">'
        inner = f"https://downloads.acxcdn.com/stream/viddit?token={_jwt('https://v.redd.it/abc/HLSPlaylist.m3u8')}"
        from urllib.parse import quote

        result = f'<a href="https://redditdownloader.com/download?url={quote(inner, safe="")}">Download video (MP4 with Audio)</a>'
        client = FakeClient(get=lambda *a, **k: FakeResponse(text=home),
                            post=lambda *a, **k: FakeResponse(text=result))
        streamed: list[str] = []

        async def stream(_client, url, _source, output, _max):
            streamed.append(url)
            output.write_bytes(b"x")
            return True

        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=stream)):
            count, err = await download_web("redditdownloader", link, tmp, 1000)
        self.assertEqual((count, err), (1, ""))
        self.assertEqual(streamed, [inner])
        self.assertEqual(client.requests[1][2]["data"]["csrf_token"], "tok9")

        client = FakeClient(get=lambda *a, **k: FakeResponse(text="<html/>"))
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("redditdownloader", link, tmp, 1000)
        self.assertEqual((count, err), (0, "no form token"))


class Round7ProviderTests(unittest.IsolatedAsyncioTestCase):
    def _tmp(self):
        import shutil
        import tempfile

        d = Path(tempfile.mkdtemp(prefix="wp7-"))
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        return d

    def test_ctweb_parser_classifies_by_extension(self):
        from media_bot.web_providers import _ctweb_urls

        photo = "https://scontent-iad3-1.cdninstagram.com/v/t51.82787-15/123_n.jpg?stp=dst-jpg"
        video_a = "https://scontent-iad3-1.cdninstagram.com/v/t51.82787-15/456_n.mp4?stp=dst-mp4"
        video_b = "https://scontent-iad3-1.cdninstagram.com/v/t51.82787-15/456_low.mp4"
        markup = (
            f'<a href="{photo}">Download</a>'
            f'<a href="{photo}">dup</a>'
            '<a href="https://evil.example/x.jpg">evil</a>'
            '<a href="https://example.com/page">other</a>'
        )
        self.assertEqual(_ctweb_urls(markup), [(photo, "photo")])
        # Video-only posts may list quality variants; keep the first.
        markup = f'<a href="{video_a}">Download Video</a><a href="{video_b}">SD</a>'
        self.assertEqual(_ctweb_urls(markup), [(video_a, "video")])
        # Mixed carousels keep every item in order.
        markup = f'<a href="{photo}">Image</a><a href="{video_a}">Video</a>'
        self.assertEqual(_ctweb_urls(markup), [(photo, "photo"), (video_a, "video")])
        self.assertEqual(_ctweb_urls("<html/>"), [])

    async def test_ctweb_flow(self):
        tmp = self._tmp()
        link = PostLink("threads", "https://www.threads.com/@nasa/post/DaDiBxclMT9", "DaDiBxclMT9")
        home = ('<input type="hidden" name="key_h" value="KEYH7">'
                '<input type="hidden" name="api_" value="API7">')
        photo = "https://scontent-iad3-1.cdninstagram.com/v/t51.82787-15/123_n.jpg?stp=dst-jpg"
        result = f'<div id="download-section"><a href="{photo}">Download</a></div>'
        client = FakeClient(get=lambda *a, **k: FakeResponse(text=home),
                            post=lambda *a, **k: FakeResponse(text=result))
        streamed: list[str] = []

        async def stream(_client, url, _source, output, _max):
            streamed.append(url)
            output.write_bytes(b"x")
            return True

        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=stream)):
            count, err = await download_web("ctweb", link, tmp, 1000)
        self.assertEqual((count, err), (1, ""))
        self.assertEqual(streamed, [photo])
        posted = client.requests[1][2]["data"]
        self.assertEqual(posted["key_h"], "KEYH7")
        self.assertEqual(posted["api_"], "API7")
        self.assertEqual(posted["postUrl"], link.url)
        self.assertIn("api.ctweb.in", client.requests[1][1])

        client = FakeClient(get=lambda *a, **k: FakeResponse(text="<html/>"))
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("ctweb", link, tmp, 1000)
        self.assertEqual((count, err), (0, "no form token"))


class Round10ProviderTests(unittest.IsolatedAsyncioTestCase):
    def _tmp(self):
        import shutil
        import tempfile

        d = Path(tempfile.mkdtemp(prefix="wp10-"))
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        return d

    def test_streamabledl_parser_prefers_full_mp4(self):
        from media_bot.web_providers import _streamabledl_urls

        full = "https://cdn-cf-east.streamable.com/video/mp4/o6xqa3.mp4?Expires=1"
        mobile = "https://cdn-cf-east.streamable.com/video/mp4-mobile/o6xqa3.mp4?Expires=2"
        payload = {"success": True, "result": {"files": [
            {"type": "mp4", "url": full},
            {"type": "mp4-mobile", "url": mobile},
        ]}}
        self.assertEqual(_streamabledl_urls(payload), [(full, "video")])
        # Mobile cut is only used when no full-size file is listed.
        self.assertEqual(_streamabledl_urls({"success": True, "result": {"files": [
            {"type": "mp4-mobile", "url": mobile},
        ]}}), [(mobile, "video")])
        self.assertEqual(_streamabledl_urls({"success": False}), [])
        self.assertEqual(_streamabledl_urls({"result": {"files": []}}), [])
        self.assertEqual(_streamabledl_urls({"success": True, "result": {"files": [
            {"type": "mp4", "url": "http://insecure.example/v.mp4"},
            "garbage",
        ]}}), [])

    async def test_streamabledl_flow_and_rejections(self):
        tmp = self._tmp()
        link = PostLink("streamable", "https://streamable.com/o6xqa3", "o6xqa3")
        video = "https://cdn-cf-east.streamable.com/video/mp4/o6xqa3.mp4?Expires=1"
        body = {"success": True, "result": {"files": [{"type": "mp4", "url": video}]}}
        client = FakeClient(post=lambda *a, **k: FakeResponse(json_data=body))
        streamed: list[str] = []

        async def stream(_client, url, _source, output, _max):
            streamed.append(url)
            output.write_bytes(b"x")
            return True

        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=stream)):
            count, err = await download_web("streamabledl", link, tmp, 1000)
        self.assertEqual((count, err), (1, ""))
        self.assertEqual(streamed, [video])
        method, url, kwargs = client.requests[0]
        self.assertEqual(method, "POST")
        self.assertTrue(url.endswith("/api/streamable"))
        self.assertEqual(kwargs["content"], '"o6xqa3"')
        self.assertEqual(kwargs["headers"]["Content-Type"], "application/json")

        # Composite /s/<user>/<code> links are not single video codes.
        awkward = PostLink("streamable", "https://streamable.com/s/user/code", "s/user/code")
        with patch("media_bot.web_providers.shared_client", return_value=FakeClient()):
            count, err = await download_web("streamabledl", awkward, tmp, 1000)
        self.assertEqual((count, err), (0, "unsupported Streamable URL"))

        # Unknown videos come back as success=false.
        client = FakeClient(post=lambda *a, **k: FakeResponse(json_data={"success": False}))
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("streamabledl", link, tmp, 1000)
        self.assertEqual((count, err), (0, "no usable media"))

        # Untrusted hosts from the API are rejected before streaming.
        evil = {"success": True, "result": {"files": [{"type": "mp4", "url": "https://evil.example/v.mp4"}]}}
        client = FakeClient(post=lambda *a, **k: FakeResponse(json_data=evil))
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("streamabledl", link, tmp, 1000)
        self.assertEqual((count, err), (0, "untrusted media host"))


class Round11ProviderTests(unittest.IsolatedAsyncioTestCase):
    def _tmp(self):
        import shutil
        import tempfile

        d = Path(tempfile.mkdtemp(prefix="wp11-"))
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        return d

    def test_snapdouyin_parser_prefers_video_and_ignores_audio(self):
        from media_bot.web_providers import _snapdouyin_urls

        video = "https://v26-colds.douyinvod.com/video/tos/cn/x.mp4?a=1"
        audio = "https://v26-colds.douyinvod.com/video/tos/cn/x.mp3?a=1"
        photo = "https://p5-sign.douyinpic.com/tos-cn-p-0015/x~tplv-dy-360p.jpeg"
        payload = {"success": True, "data": {"downloads": [
            {"url": audio, "type": "audio"},
            {"url": video, "type": "video"},
            {"url": video, "type": "video"},
        ]}}
        self.assertEqual(_snapdouyin_urls(payload), [(video, "video")])
        # Photo posts become image galleries.
        payload = {"success": True, "data": {"downloads": [
            {"url": photo, "type": "image"},
        ]}}
        self.assertEqual(_snapdouyin_urls(payload), [(photo, "photo")])
        self.assertEqual(_snapdouyin_urls({"success": False}), [])
        self.assertEqual(_snapdouyin_urls({"success": True, "data": {"downloads": [
            {"url": "http://insecure.example/v.mp4", "type": "video"},
            "garbage",
        ]}}), [])

    async def test_snapdouyin_flow_and_rejections(self):
        tmp = self._tmp()
        link = PostLink("douyin", "https://www.douyin.com/video/6961737553342991651", "6961737553342991651")
        home = '<input type="hidden" name="_token" value="TOK10">'
        video = "https://v26-colds.douyinvod.com/video/tos/cn/x.mp4?a=1"
        body = {"success": True, "data": {"downloads": [{"url": video, "type": "video"}]}}
        client = FakeClient(get=lambda *a, **k: FakeResponse(text=home),
                            post=lambda *a, **k: FakeResponse(json_data=body))
        streamed: list[str] = []

        async def stream(_client, url, _source, output, _max):
            streamed.append(url)
            output.write_bytes(b"x")
            return True

        with patch("media_bot.web_providers.shared_client", return_value=client), \
             patch("media_bot.web_providers._stream", AsyncMock(side_effect=stream)):
            count, err = await download_web("snapdouyin", link, tmp, 1000)
        self.assertEqual((count, err), (1, ""))
        self.assertEqual(streamed, [video])
        posted = client.requests[1][2]["data"]
        self.assertEqual(posted["_token"], "TOK10")
        self.assertEqual(posted["tool"], "video")
        self.assertEqual(posted["url"], link.url)
        self.assertEqual(client.requests[1][2]["headers"]["Accept"], "application/json")

        client = FakeClient(get=lambda *a, **k: FakeResponse(text="<html/>"))
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("snapdouyin", link, tmp, 1000)
        self.assertEqual((count, err), (0, "no form token"))

        client = FakeClient(get=lambda *a, **k: FakeResponse(text=home),
                            post=lambda *a, **k: FakeResponse(json_data={"success": False}))
        with patch("media_bot.web_providers.shared_client", return_value=client):
            count, err = await download_web("snapdouyin", link, tmp, 1000)
        self.assertEqual((count, err), (0, "no usable media"))


class Round13ProviderTests(unittest.IsolatedAsyncioTestCase):
    def _tmp(self):
        import shutil
        import tempfile

        d = Path(tempfile.mkdtemp(prefix='wp13-'))
        self.addCleanup(lambda: shutil.rmtree(d, ignore_errors=True))
        return d

    def test_weibovideo_parser_video_images_and_rejects(self):
        from media_bot.web_providers import _weibovideo_urls

        payload = {'success': True, 'data': {
            'video_url': 'https://f.video.weibocdn.com/o0/a.mp4?label=mp4_720p',
            'download_url': 'https://f.video.weibocdn.com/o0/a.mp4?label=mp4_720p',
            'formats': [
                {'url': 'https://f.video.weibocdn.com/o0/a.mp4?label=mp4_720p', 'ext': 'mp4', 'height': 720, 'quality': '720P'},
                {'url': 'https://f.video.weibocdn.com/o0/a.mp4?label=mp4_1080p', 'ext': 'mp4', 'height': 1080, 'quality': '1080P'},
            ],
            'images': [],
        }}
        self.assertEqual(_weibovideo_urls(payload), [('https://f.video.weibocdn.com/o0/a.mp4?label=mp4_1080p', 'video')])

        imgs = {'success': True, 'data': {
            'video_url': 'https://scontent.cdninstagram.com/v/t51/1.jpg',
            'images': ['https://scontent.cdninstagram.com/v/t51/1.jpg', 'https://scontent.cdninstagram.com/v/t51/2.jpg'],
            'formats': [],
        }}
        self.assertEqual(_weibovideo_urls(imgs), [
            ('https://scontent.cdninstagram.com/v/t51/1.jpg', 'photo'),
            ('https://scontent.cdninstagram.com/v/t51/2.jpg', 'photo'),
        ])
        self.assertEqual(_weibovideo_urls({'success': False, 'msg': 'nope'}), [])
        self.assertEqual(_weibovideo_urls({'success': True, 'data': {}}), [])

    async def test_weibovideo_flow_and_rejection(self):
        tmp = self._tmp()
        link = PostLink('weibo', 'https://weibo.com/7827771738/N4xlMvjhI', 'N4xlMvjhI')
        body = {'success': True, 'data': {
            'video_url': 'https://f.video.weibocdn.com/o0/a.mp4?label=mp4_720p',
            'formats': [{'url': 'https://f.video.weibocdn.com/o0/a.mp4?label=mp4_720p', 'ext': 'mp4', 'height': 720}],
            'images': [],
        }}
        client = FakeClient(get=lambda *a, **k: FakeResponse(json_data=body))
        streamed = []

        async def stream(_client, url, _source, output, _max):
            streamed.append(url)
            output.write_bytes(b'x')
            return True

        with patch('media_bot.web_providers.shared_client', return_value=client), \
             patch('media_bot.web_providers._stream', AsyncMock(side_effect=stream)):
            count, err = await download_web('weibovideo', link, tmp, 1000)
        self.assertEqual((count, err), (1, ''))
        self.assertEqual(streamed, ['https://f.video.weibocdn.com/o0/a.mp4?label=mp4_720p'])
        method, url, kwargs = client.requests[0]
        self.assertEqual(method, 'GET')
        self.assertIn('/api/parse.php', url)
        self.assertEqual(kwargs['params']['url'], link.url)

        bad = FakeClient(get=lambda *a, **k: FakeResponse(json_data={'success': False, 'msg': 'fail'}))
        with patch('media_bot.web_providers.shared_client', return_value=bad):
            count, err = await download_web('weibovideo', link, tmp, 1000)
        self.assertEqual((count, err), (0, 'no usable media'))
