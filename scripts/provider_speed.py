"""Measure each provider's latency on live sample URLs.

Run locally: ``.venv\\Scripts\\python.exe scripts\\provider_speed.py [--timeout=8] [--platform=x]``
Results are also written to ``data/provider_speed.txt`` and ``data/provider_speed.json``.
Slow platforms (Weibo, Douyin) get a longer limit automatically.
The bot runs the same probe periodically (``PROVIDER_PROBE_DAYS``).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from media_bot.provider_probe import SAMPLES, run_probe, write_report  # noqa: E402


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout", type=float, default=8.0)
    parser.add_argument("--platform", default="")
    parser.add_argument("--url", action="append", default=[])
    options = parser.parse_args()
    from media_bot.http import close_shared_clients

    current: list[str] = []

    def show(result) -> None:
        if result.url not in current:
            current.append(result.url)
            print(f"\n== {result.platform} {result.url}")
        print(f"{result.provider:16} {result.elapsed_ms:6} ms  {result.size:10} B  {result.status}")

    try:
        results = await run_probe(options.url or SAMPLES, platform=options.platform,
                                  default_timeout=options.timeout, on_result=show)
    finally:
        await close_shared_clients()
    summary = write_report(results, ROOT / "data")
    if summary["dead"]:
        print("\nno success on any sample:", ", ".join(summary["dead"]))
    print(f"\nwritten: {ROOT / 'data' / 'provider_speed.txt'}")


if __name__ == "__main__":
    asyncio.run(main())
