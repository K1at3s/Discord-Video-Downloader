"""Run ruff and the whole test suite in separate processes, four at a time.

Usage:
    python scripts/check.py

Exits non-zero when anything fails; the pre-push hook relies on that.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKERS = 4
# These wait on real timers, so their tests are spread over several processes.
SPLIT = {"test_download_media": 4}


def _python() -> str:
    # Git runs hooks with the system Python, which lacks the bot's packages.
    for candidate in (ROOT / ".venv/Scripts/python.exe", ROOT / ".venv/bin/python"):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def main() -> int:
    started = time.monotonic()
    python = _python()
    # Largest first, so a long module does not start last and hold up the end.
    files = sorted((ROOT / "tests").glob("test_*.py"), key=lambda path: path.stat().st_size, reverse=True)
    commands = {"ruff": [python, "-m", "ruff", "check", "media_bot", "tests", "scripts"]}
    for path in files:
        command = [python, "-W", "ignore", "-m", "unittest", f"tests.{path.stem}"]
        parts = SPLIT.get(path.stem, 1)
        if parts == 1:
            commands[path.stem] = command
            continue
        names = sorted(set(re.findall(r"def (test_\w+)", path.read_text(encoding="utf-8"))))
        for index in range(parts):
            # "*.name" matches exactly that test; a bare name would match prefixes.
            chosen = [arg for name in names[index::parts] for arg in ("-k", f"*.{name}")]
            commands[f"{path.stem} {index + 1}/{parts}"] = [*command, *chosen]
    # Git sets GIT_DIR and friends for hooks; tests must not inherit them.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env["PYTHONIOENCODING"] = "utf-8"

    def run(command: list[str]) -> tuple[int, str]:
        done = subprocess.run(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace")
        return done.returncode, done.stdout

    failed: list[str] = []
    tests = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for name, (code, output) in zip(commands, pool.map(run, commands.values())):
            ran = re.search(r"^Ran (\d+) tests?", output, re.MULTILINE)
            tests += int(ran.group(1)) if ran else 0
            # A module that reports no test count crashed or was not found.
            if code or (name != "ruff" and not ran):
                failed.append(name)
                print(f"--- {name} FAILED\n{output[-6000:]}")
    print(f"ruff and {tests} tests in {len(files)} modules, {time.monotonic() - started:.0f}s: "
          + (f"FAILED ({', '.join(failed)})" if failed else "OK"))
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
