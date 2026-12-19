"""Measure each provider's latency on live sample URLs.

Run locally: ``.venv\\Scripts\\python.exe scripts\\provider_speed.py [--timeout=8] [--platform=x]``
Results are also written to ``data/provider_speed.txt``.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from media_bot.download import _execute_provider, provider_order  # noqa: E402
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


async def probe(name: str, link, timeout: float) -> tuple[str, int, int, str]:
    with tempfile.TemporaryDirectory(prefix="speed-") as tmp:
        target = Path(tmp)
        started = time.perf_counter()
        try:
            code, error = await asyncio.wait_for(
                _execute_provider(name, link, target, 200 * 1024 * 1024, None, None, None, None),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            return name, 0, int(timeout * 1000), "timeout"
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - report any provider failure
            return name, 0, int((time.perf_counter() - started) * 1000), type(exc).__name__
        elapsed = int((time.perf_counter() - started) * 1000)
        size = sum(p.stat().st_size for p in target.rglob("*") if p.is_file())
        status = "OK" if code == 0 and size else (error or "empty")[:60]
        return name, size, elapsed, status


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument("--platform", default="")
    parser.add_argument("--url", action="append", default=[])
    options = parser.parse_args()
    samples = options.url or SAMPLES
    lines: list[str] = []
    from media_bot.http import close_shared_clients

    try:
        for url in samples:
            link = parse_link(url)
            if link is None:
                continue
            if options.platform and link.platform != options.platform:
                continue
            header = f"\n== {link.platform} {url}"
            print(header)
            lines.append(header)
            for name in provider_order(link.platform):
                provider, size, elapsed, status = await probe(name, link, options.timeout)
                line = f"{provider:16} {elapsed:6} ms  {size:10} B  {status}"
                print(line)
                lines.append(line)
    finally:
        await close_shared_clients()
    out = ROOT / "data" / "provider_speed.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nwritten: {out}")


if __name__ == "__main__":
    asyncio.run(main())
