"""Run ruff and the whole test suite, the tests in parallel parts.

Usage:
    python scripts/check.py

Exits non-zero when anything fails; the pre-push hook relies on that.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PARTS = 4


def _python() -> str:
    # Git runs hooks with the system Python, which lacks the bot's packages.
    for candidate in (ROOT / ".venv/Scripts/python.exe", ROOT / ".venv/bin/python"):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def main() -> int:
    started = time.monotonic()
    python = _python()
    modules = sorted(f"tests.{path.stem}" for path in (ROOT / "tests").glob("test_*.py"))
    commands = {"ruff": [python, "-m", "ruff", "check", "media_bot", "tests", "scripts"]}
    for index in range(PARTS):
        if part := modules[index::PARTS]:
            commands[f"tests {index + 1}"] = [python, "-W", "ignore", "-m", "unittest", *part]
    # Git sets GIT_DIR and friends for hooks; tests must not inherit them.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env["PYTHONIOENCODING"] = "utf-8"
    running = {name: subprocess.Popen(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      text=True, encoding="utf-8", errors="replace")
               for name, command in commands.items()}
    failed = False
    for name, process in running.items():
        output = process.communicate()[0]
        if process.returncode:
            failed = True
            print(f"--- {name} FAILED\n{output[-6000:]}")
        else:
            summary = next((line for line in output.splitlines() if line.startswith("Ran ")), "ok")
            print(f"{name}: {summary}")
    print(f"{'FAILED' if failed else 'OK'} in {time.monotonic() - started:.0f}s")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
