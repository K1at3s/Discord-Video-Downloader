import unittest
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
            return client_type(transport=httpx.MockTransport(respond), **kwargs)

        link = parse_link("https://www.reddit.com/r/opencode/s/ykPZRiQsc9")
        with patch("media_bot.reddit_post.shared_client", side_effect=client_factory):
            post = await fetch_reddit_post(link, "DeepSeek V4.1 Flash")
        self.assertEqual(post.body, "Complete archived body")


if __name__ == "__main__":
    unittest.main()
