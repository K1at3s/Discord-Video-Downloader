"""Manual live smoke checks for known public sample URLs.

Run locally (not in CI): ``.venv\\Scripts\\python.exe scripts\\live_smoke.py``
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from media_bot.download import download_media  # noqa: E402
from media_bot.links import parse_link  # noqa: E402

SAMPLES = [
    "https://streamable.com/o6xqa3",
    "https://www.douyin.com/video/6961737553342991651",
    "https://weibo.com/7827771738/N4xlMvjhI",
    "https://x.com/BAKKOOONN/status/1696256659889565950",
    "https://www.tiktok.com/@cookierun_dev/video/7039716639834656002",
    "https://www.instagram.com/p/Dfk9rkrD33b/",
    "https://www.facebook.com/cnn/videos/10155529876156509/",
    "https://www.threads.com/@nasa/post/DaDiBxclMT9",
]


async def main() -> None:
    args = sys.argv[1:]
    only = None
    urls = [a for a in args if a.startswith("http")]
    for arg in args:
        if arg.startswith("--platform="):
            only = arg.split("=", 1)[1].strip().lower()
    samples = urls or SAMPLES
    for url in samples:
        link = parse_link(url)
        if link is None:
            print("SKIP unparsable", url)
            continue
        if only and link.platform != only:
            continue
        folder = Path(tempfile.mkdtemp(prefix="smoke-"))
        try:
            files, provider = await download_media(link, folder, 200 * 1024 * 1024)
            total = sum(f.stat().st_size for f in files)
            print("OK", link.platform, provider, len(files), total, url)
        except Exception as exc:
            print("FAIL", link.platform, type(exc).__name__, str(exc)[:160], url)


if __name__ == "__main__":
    asyncio.run(main())
