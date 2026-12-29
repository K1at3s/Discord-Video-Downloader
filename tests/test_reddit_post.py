import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from media_bot.links import parse_link
from media_bot.reddit_post import _archive_post, fetch_reddit_post


class RedditPostTests(unittest.TestCase):
    def test_archive_requires_matching_post_and_subreddit(self):
        data = {"data": [{"id": "1xuc834", "subreddit": "opencode", "title": "Title",
                          "selftext": "Complete text", "author": "someone", "score": 47,
                          "num_comments": 42, "created_utc": 1794488618, "is_self": True}]}
        post = _archive_post(data, "opencode", "1xuc834")
        self.assertEqual(post.body, "Complete text")
        self.assertEqual((post.score, post.comments), (47, 42))
        self.assertIs(post.is_self, True)
        self.assertIsNone(_archive_post(data, "other", "1xuc834"))


class RedditArchiveFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_full_text_comes_from_archive_without_contacting_reddit(self):
        seen = []

        def respond(request: httpx.Request) -> httpx.Response:
            seen.append((request.url.host, request.url.path))
            if request.url.path == "/api/posts/ids":
                return httpx.Response(200, json={"data": [{"id": "1xuc834",
                    "subreddit": "opencode", "title": "Archived title", "selftext": "Archived body"}]})
            return httpx.Response(503)

        client_type = httpx.AsyncClient

        def client_factory(**kwargs):
            kwargs.pop("retries", None)
            return client_type(transport=httpx.MockTransport(respond), **kwargs)

        link = parse_link("https://www.reddit.com/r/opencode/comments/1xuc834/post/")
        with patch("media_bot.reddit_post.shared_client", side_effect=client_factory):
            post = await fetch_reddit_post(link)
        self.assertEqual(post.body, "Archived body")
        self.assertIn(("arctic-shift.photon-reddit.com", "/api/posts/ids"), seen)
        self.assertNotIn("www.reddit.com", {host for host, _ in seen})

    async def test_short_link_resolves_through_archive(self):
        def respond(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/short_links":
                return httpx.Response(200, json={"data": [{"resolved_path":
                    "/r/opencode/comments/1xuc834/deepseek_v41_flash/"}]})
            if request.url.path == "/api/posts/ids":
                return httpx.Response(200, json={"data": [{"id": "1xuc834",
                    "subreddit": "opencode", "title": "DeepSeek V4.1 Flash",
                    "selftext": "Complete archived body", "author": "someone"}]})
            return httpx.Response(503)

        client_type = httpx.AsyncClient

        def client_factory(**kwargs):
            kwargs.pop("retries", None)
            return client_type(transport=httpx.MockTransport(respond), **kwargs)

        link = parse_link("https://www.reddit.com/r/opencode/s/ykPZRiQsc9")
        with patch("media_bot.reddit_post.shared_client", side_effect=client_factory):
            post = await fetch_reddit_post(link, "DeepSeek V4.1 Flash")
        self.assertEqual(post.body, "Complete archived body")


class RedditFallbackTests(unittest.IsolatedAsyncioTestCase):
    link = parse_link("https://www.reddit.com/r/hackios/comments/1ys2mcy/post/")

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.seen = []
        self.adult = False
        self.description = ""
        self.share = httpx.Response(403)
        self.search = None
        self.heading = "Posted in r/hackios by u/someone<br>Post title"
        self.microlink = httpx.Response(200, json={"status": "success", "data": {
            "body": "<p>First &amp; second</p>\n\n<p>Issues:<br>\n- one<br>\n- two</p>"}})
        client_type = httpx.AsyncClient

        def respond(request: httpx.Request) -> httpx.Response:
            self.seen.append(request.url.host)
            if request.url.host == "www.reddit.com":
                return self.share
            if request.url.path.endswith("/search"):
                return httpx.Response(200, json={"success": True, "data": {"originalUrl": self.search}})
            if request.url.host == "embedez.com":
                return httpx.Response(200, json={"success": True, "data": {"preview": {
                    "title": self.heading, "adult": self.adult, "description": self.description}}})
            if request.url.host == "api.microlink.io":
                return self.microlink
            return httpx.Response(503)

        def client_factory(**kwargs):
            kwargs.pop("retries", None)
            return client_type(transport=httpx.MockTransport(respond), **kwargs)

        self.ytdlp = OSError("blocked")
        for patcher in (
            patch("media_bot.reddit_post.shared_client", side_effect=client_factory),
            patch("media_bot.reddit_fallback.shared_client", side_effect=client_factory),
            patch("media_bot.reddit_fallback._cache_path", Path(folder.name) / "bot.sqlite3"),
            patch("media_bot.reddit_fallback._ytdlp_info", side_effect=lambda url: self._ytdlp()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _ytdlp(self):
        if isinstance(self.ytdlp, Exception):
            raise self.ytdlp
        return self.ytdlp

    async def test_ytdlp_text_and_maturity_skip_the_other_services(self):
        self.ytdlp = {"channel_id": "hackios", "alt_title": "Full title", "description": "Own text",
                      "age_limit": 18, "uploader": "someone"}
        post = await fetch_reddit_post(self.link)
        self.assertEqual((post.title, post.body, post.over_18), ("Full title", "Own text", True))
        self.assertNotIn("api.microlink.io", self.seen)

    async def test_microlink_text_is_stored_and_not_requested_twice(self):
        post = await fetch_reddit_post(self.link)
        self.assertEqual(post.body, "First & second\n\nIssues:\n- one\n- two")
        self.assertEqual((post.title, post.author, post.over_18), ("Post title", "someone", False))
        self.seen.clear()
        self.assertEqual(await fetch_reddit_post(self.link), post)
        self.assertEqual(self.seen, [])

    async def test_linked_heading_form_is_read_too(self):
        self.heading = ('Posted in <a href="https://reddit.com/r/hackios">r/hackios</a> by '
                        '<a href="https://reddit.com/user/some-one">u/some-one</a><br>A &amp; B')
        post = await fetch_reddit_post(self.link)
        self.assertEqual((post.title, post.author), ("A & B", "some-one"))

    async def test_share_link_uses_the_same_fallbacks(self):
        self.share = httpx.Response(301, headers={"location":
            "https://www.reddit.com/r/hackios/comments/1ys2mcy/post/?share_id=x"})
        post = await fetch_reddit_post(parse_link("https://www.reddit.com/r/hackios/s/AbCdEf1234"))
        self.assertEqual(post.url, "https://www.reddit.com/r/hackios/comments/1ys2mcy/")
        self.assertTrue(post.body.startswith("First & second"))

    async def test_share_link_resolves_when_reddit_blocks_the_redirect(self):
        self.search = "https://www.reddit.com/r/hackios/comments/1ys2mcy"
        post = await fetch_reddit_post(parse_link("https://www.reddit.com/r/hackios/s/AbCdEf1234"))
        self.assertEqual(post.title, "Post title")

    async def test_share_link_to_another_place_is_ignored(self):
        self.share = httpx.Response(301, headers={"location": "https://evil.example/r/hackios/comments/1ys2mcy/"})
        self.search = "https://www.reddit.com/r/other/comments/1ys2mcy"
        self.assertIsNone(await fetch_reddit_post(parse_link("https://www.reddit.com/r/hackios/s/AbCdEf1234")))

    async def test_embedez_text_spends_no_microlink_request(self):
        self.description = 'Hi <a href="/r/hackios/">r/hackios</a> &amp; all<br><br>Edit: fixed'
        post = await fetch_reddit_post(self.link)
        self.assertEqual(post.body, "Hi r/hackios & all\n\nEdit: fixed")
        self.assertNotIn("api.microlink.io", self.seen)

    async def test_linked_site_description_is_not_shown_as_the_post_text(self):
        self.description = ('A plugin. - someone/tool<br><a href="https://github.com/someone/tool">'
                            'github.com/someone/tool</a>')
        post = await fetch_reddit_post(self.link)
        self.assertTrue(post.body.startswith("First & second"))

    async def test_used_up_quota_keeps_title_and_is_retried(self):
        self.microlink = httpx.Response(429)
        post = await fetch_reddit_post(self.link)
        self.assertEqual((post.title, post.body), ("Post title", ""))
        await fetch_reddit_post(self.link)
        self.assertEqual(self.seen.count("api.microlink.io"), 2)

    async def test_unknown_maturity_returns_nothing_and_spends_no_quota(self):
        self.adult = None
        self.assertIsNone(await fetch_reddit_post(self.link))
        self.assertNotIn("api.microlink.io", self.seen)


if __name__ == "__main__":
    unittest.main()
