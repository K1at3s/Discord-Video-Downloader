"""Live provider latency probe, shared by ``scripts/provider_speed.py`` and the bot.

Every provider of a platform is run alone against public sample URLs. The bot
runs this periodically and reports routes that produced nothing on any sample,
so a dead provider shows up before users notice it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

LOG = logging.getLogger(__name__)

SAMPLES = (
    "https://streamable.com/o6xqa3",
    "https://www.douyin.com/video/6961737553342991651",
    "https://weibo.com/7827771738/N4xlMvjhI",
    "https://x.com/BAKKOOONN/status/1696256659889565950",
    "https://www.tiktok.com/@cookierun_dev/video/7039716639834656002",
    "https://www.instagram.com/p/Dfk9rkrD33b/",
    "https://www.facebook.com/cnn/videos/10155529876156509/",
    "https://www.threads.com/@nasa/post/DaDiBxclMT9",
)
DEFAULT_TIMEOUT = 8.0
# Weibo/Douyin routes are slow but working (weibovideo ~7.9 s); a flat 7-8 s
# limit reported them as dead.
PLATFORM_TIMEOUTS = {"weibo": 18.0, "douyin": 14.0}


@dataclass
class ProbeResult:
    platform: str
    url: str
    provider: str
    elapsed_ms: int
    size: int
    status: str

    @property
    def ok(self) -> bool:
        return self.status == "OK"


def timeout_for(platform: str, default: float = DEFAULT_TIMEOUT) -> float:
    return max(default, PLATFORM_TIMEOUTS.get(platform, 0.0))


async def probe(name: str, link, timeout: float) -> ProbeResult:
    from .download import _execute_provider

    with tempfile.TemporaryDirectory(prefix="speed-") as tmp:
        target = Path(tmp)
        started = time.perf_counter()
        try:
            code, error = await asyncio.wait_for(
                _execute_provider(name, link, target, 200 * 1024 * 1024, None, None, None, None),
                timeout=timeout,
            )
        except TimeoutError:
            return ProbeResult(link.platform, link.url, name, int(timeout * 1000), 0, "timeout")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - report any provider failure
            elapsed = int((time.perf_counter() - started) * 1000)
            return ProbeResult(link.platform, link.url, name, elapsed, 0, type(exc).__name__)
        elapsed = int((time.perf_counter() - started) * 1000)
        size = sum(p.stat().st_size for p in target.rglob("*") if p.is_file())
        status = "OK" if code == 0 and size else (error or "empty")[:60]
        return ProbeResult(link.platform, link.url, name, elapsed, size, status)


async def run_probe(urls: Iterable[str] = SAMPLES, *, platform: str = "",
                    default_timeout: float = DEFAULT_TIMEOUT,
                    on_result: Callable[[ProbeResult], None] | None = None) -> list[ProbeResult]:
    from .download import provider_order
    from .links import parse_link

    results: list[ProbeResult] = []
    for url in urls:
        link = parse_link(url)
        if link is None or (platform and link.platform != platform):
            continue
        timeout = timeout_for(link.platform, default_timeout)
        for name in provider_order(link.platform):
            result = await probe(name, link, timeout)
            results.append(result)
            if on_result is not None:
                on_result(result)
    return results


def summarize(results: list[ProbeResult]) -> dict:
    """Per-provider success counts, average latency, and providers that never worked."""
    per: dict[str, dict] = {}
    for result in results:
        entry = per.setdefault(result.provider, {"ok": 0, "tries": 0, "ok_ms": 0, "platforms": set()})
        entry["tries"] += 1
        entry["platforms"].add(result.platform)
        if result.ok:
            entry["ok"] += 1
            entry["ok_ms"] += result.elapsed_ms
    providers = {
        name: {
            "ok": entry["ok"],
            "tries": entry["tries"],
            "avg_ms": int(entry["ok_ms"] / entry["ok"]) if entry["ok"] else None,
            "platforms": sorted(entry["platforms"]),
        }
        for name, entry in sorted(per.items())
    }
    dead = sorted(name for name, entry in providers.items() if entry["tries"] >= 2 and entry["ok"] == 0)
    return {"ran_at": int(time.time()), "providers": providers, "dead": dead}


def write_report(results: list[ProbeResult], directory: Path) -> dict:
    summary = summarize(results)
    directory.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    current = None
    for result in results:
        if result.url != current:
            current = result.url
            lines.append(f"\n== {result.platform} {result.url}")
        lines.append(f"{result.provider:16} {result.elapsed_ms:6} ms  {result.size:10} B  {result.status}")
    (directory / "provider_speed.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    payload = {**summary, "results": [asdict(result) for result in results]}
    tmp = directory / "provider_speed.json.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(directory / "provider_speed.json")
    return summary


def load_summary(directory: Path) -> dict | None:
    try:
        data = json.loads((directory / "provider_speed.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return {key: data.get(key) for key in ("ran_at", "providers", "dead")}
