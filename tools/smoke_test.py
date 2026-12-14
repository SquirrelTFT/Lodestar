"""Starts a packaged Lodestar and checks that it really serves, so a broken package is caught before anyone installs it.

    python tools/smoke_test.py path/to/Lodestar.exe [--version 5.1] [--port 8791]

It runs the program with ``--no-window`` against a throwaway data folder, asks it a series of questions that need no
internet, and then stops it. Nothing here calls the Deadlock API or Steam. Exit code 0 means every check passed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

# Never go through a proxy for these local requests.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# Feature routes that answer without the internet. A bad id is refused with 422 when the route exists; a missing route is 404.
ROUTES_THAT_MUST_EXIST = [
    "/api/pace/abc", "/api/habits/abc", "/api/people/abc", "/api/plan/abc", "/api/pool/abc", "/api/patches/abc",
    "/api/recap/abc", "/api/buildcheck/abc", "/api/compare", "/api/notes", "/api/notes/summary",
]
PAGES_THAT_MUST_LOAD = ["/", "/privacy", "/robots.txt", "/static/app.js", "/static/brand/logo.svg"]


def get(base: str, path: str, headers: "dict[str, str] | None" = None) -> "tuple[int, bytes]":
    request = urllib.request.Request(base + path, headers=headers or {})
    try:
        with OPENER.open(request, timeout=8) as reply:
            return reply.status, reply.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def wait_until_up(base: str, process: "subprocess.Popen[bytes]", seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        try:
            if get(base, "/api/health")[0] == 200:
                return True
        except OSError:
            pass
        time.sleep(0.4)
    return False


def run_checks(base: str, expected_version: "str | None") -> "list[str]":
    problems: list[str] = []

    status, body = get(base, "/api/health")
    health = json.loads(body or b"{}") if status == 200 else {}
    if not health.get("data_id"):
        problems.append("/api/health did not report a data_id")
    if expected_version and health.get("version") != expected_version:
        problems.append(f"version is {health.get('version')!r}, expected {expected_version!r}")

    for path in PAGES_THAT_MUST_LOAD:
        code, _ = get(base, path)
        if code != 200:
            problems.append(f"{path} answered {code}")

    # Every script, style sheet, font and picture the page asks for has to be in the package.
    _, page = get(base, "/")
    wanted = sorted(set(re.findall(r'(?:src|href)="(/static/[^"#?]+)', page.decode("utf-8", "replace"))))
    if len(wanted) < 10:
        problems.append(f"the page lists only {len(wanted)} static files, expected many more")
    for path in wanted:
        code, _ = get(base, path)
        if code != 200:
            problems.append(f"{path} answered {code}")

    for path in ROUTES_THAT_MUST_EXIST:
        code, _ = get(base, path)
        if code == 404 or code >= 500:
            problems.append(f"{path} answered {code} (the route is missing from the package or broke)")

    for path in ("/api/favorites", "/api/me/export"):
        code, _ = get(base, path)
        if code != 200:
            problems.append(f"{path} answered {code}")

    if get(base, "/docs")[0] != 404:
        problems.append("the interactive API docs are on; they should be off")
    if get(base, "/api/favorites", {"Sec-Fetch-Site": "cross-site"})[0] != 403:
        problems.append("a cross-site request to /api/ was not refused")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe")
    parser.add_argument("--version")
    parser.add_argument("--port", type=int, default=8791)
    parser.add_argument("--wait", type=float, default=45.0)
    args = parser.parse_args()

    exe = Path(args.exe).resolve()
    if not exe.exists():
        print(f"not found: {exe}", file=sys.stderr)
        return 2

    base = f"http://127.0.0.1:{args.port}"
    with tempfile.TemporaryDirectory(prefix="lodestar-smoke-", ignore_cleanup_errors=True) as data:
        env = dict(os.environ, LODESTAR_DATA_DIR=data, LODESTAR_SHELL="0")
        env.pop("LODESTAR_MODE", None)
        process = subprocess.Popen([str(exe), "--no-window", "--port", str(args.port)], env=env, cwd=exe.parent)
        try:
            if not wait_until_up(base, process, args.wait):
                print("FAIL: Lodestar did not start serving", file=sys.stderr)
                log = Path(data) / "lodestar.log"
                if log.exists():
                    print("--- lodestar.log (last lines) ---\n" + "\n".join(log.read_text("utf-8", "replace").splitlines()[-25:]))
                return 1
            problems = run_checks(base, args.version)
        finally:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
    if problems:
        print("FAIL:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    print(f"OK: {exe.name} started, served every page and route that needs no internet, and stopped cleanly")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
