"""Check installed extractor packages against PyPI (optional upgrade helper).

Usage:
    .\\.venv\\Scripts\\python.exe scripts\\check_updates.py
    .\\.venv\\Scripts\\python.exe scripts\\check_updates.py --upgrade
"""

from __future__ import annotations

import argparse
import importlib.metadata
import subprocess
import sys

import httpx

PACKAGES = ("yt-dlp", "gallery-dl", "instaloader")


def _installed_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _latest_pypi_version(client: httpx.Client, name: str) -> str | None:
    try:
        resp = client.get(f"https://pypi.org/pypi/{name}/json")
        resp.raise_for_status()
        info = resp.json().get("info")
        if isinstance(info, dict) and isinstance(info.get("version"), str):
            return info["version"]
    except (httpx.HTTPError, ValueError, TypeError):
        return None
    return None


def check_packages(timeout: float = 4.0) -> list[tuple[str, str | None, str | None]]:
    """Return ``(package, installed, latest)`` tuples for outdated packages."""
    outdated: list[tuple[str, str | None, str | None]] = []
    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        for pkg in PACKAGES:
            installed = _installed_version(pkg)
            latest = _latest_pypi_version(client, pkg)
            if installed and latest and installed != latest:
                outdated.append((pkg, installed, latest))
    return outdated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check/upgrade media extractor packages.")
    parser.add_argument("--upgrade", action="store_true", help="Upgrade outdated packages via pip.")
    parser.add_argument("--quiet", action="store_true", help="Print nothing if everything is up to date.")
    args = parser.parse_args(argv)

    outdated = check_packages()
    if not outdated:
        if not args.quiet:
            print("Tüm çıkarıcı paketleri güncel.")
        return 0

    for pkg, installed, latest in outdated:
        print(f"Güncelleme var: {pkg} {installed} -> {latest}")

    if args.upgrade:
        targets = [f"{pkg}>={latest}" for pkg, _inst, latest in outdated if latest]
        if targets:
            proc = subprocess.run([sys.executable, "-m", "pip", "install", "-U", *targets], check=False)
            return proc.returncode
    else:
        print("Güncellemek için: python scripts/check_updates.py --upgrade")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
