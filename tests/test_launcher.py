"""The desktop launcher: finding a browser and a port, watching the window, and a real start and stop.

None of this talks to the Deadlock API. The last tests start the launcher as a separate process, with a small
script standing in for the browser window.
"""

import http.server
import json
import re
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from app import launcher

ROOT = Path(__file__).resolve().parent.parent


# --- helpers ------------------------------------------------------------------------------------------------------


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class _Page(http.server.BaseHTTPRequestHandler):
    title = "Lodestar"
    version = launcher.__version__  # None: an older build whose /api/health doesn't say
    data_id = None  # None: a build from before the data-folder check

    def do_GET(self):  # noqa: N802 - http.server API
        kind = "text/html"
        if self.path.startswith("/api/health") and self.version:
            fields = {"status": "ok", "version": self.version}
            if self.data_id:
                fields["data_id"] = self.data_id
            body = json.dumps(fields).encode()
            kind = "application/json"
        else:
            body = f"<html><head><title>{self.title}</title></head></html>".encode()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class page_on_port:
    """A throwaway local web server whose page has the given title, and which reports the given version and data folder.

    ``data_id`` is this computer user's own fingerprint unless given; ``None`` makes it a build that does not report one."""

    def __init__(self, title: str, port: int | None = None, version: str | None = launcher.__version__, data_id: str | None = "mine"):
        self.port = port or free_port()
        data_id = launcher.data_folder_id() if data_id == "mine" else data_id
        handler = type("Handler", (_Page,), {"title": title, "version": version, "data_id": data_id})
        self.httpd = http.server.HTTPServer(("127.0.0.1", self.port), handler)

    def __enter__(self):
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


# --- finding the browser ------------------------------------------------------------------------------------------


def _fake_programs(tmp_path, *relative):
    made = []
    for rel in relative:
        path = tmp_path.joinpath(*rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
        made.append(path)
    return made


def test_edge_is_preferred_over_chrome(tmp_path):
    edge, _chrome = _fake_programs(
        tmp_path,
        ("pf86", "Microsoft", "Edge", "Application", "msedge.exe"),
        ("pf", "Google", "Chrome", "Application", "chrome.exe"),
    )
    env = {"ProgramFiles(x86)": str(tmp_path / "pf86"), "ProgramFiles": str(tmp_path / "pf")}
    assert launcher.find_app_browser(env, which=lambda name: None) == edge


def test_chrome_is_used_when_edge_is_missing(tmp_path):
    (chrome,) = _fake_programs(tmp_path, ("local", "Google", "Chrome", "Application", "chrome.exe"))
    env = {"LOCALAPPDATA": str(tmp_path / "local")}
    assert launcher.find_app_browser(env, which=lambda name: None) == chrome


def test_browser_override_wins(tmp_path):
    (edge, mine) = _fake_programs(
        tmp_path, ("pf", "Microsoft", "Edge", "Application", "msedge.exe"), ("mine", "browser.exe")
    )
    env = {"ProgramFiles": str(tmp_path / "pf"), "LODESTAR_BROWSER": str(mine)}
    assert launcher.find_app_browser(env, which=lambda name: None) == mine


def test_browser_override_that_does_not_exist_is_ignored(tmp_path):
    env = {"LODESTAR_BROWSER": str(tmp_path / "nope.exe")}
    assert launcher.find_app_browser(env, which=lambda name: None) is None


def test_browser_found_on_path_when_not_in_program_folders():
    found = launcher.find_app_browser({}, which=lambda name: "/usr/bin/chromium" if name == "chromium" else None)
    assert found == Path("/usr/bin/chromium")


def test_no_browser_gives_none():
    assert launcher.find_app_browser({}, which=lambda name: None) is None


def test_window_command_is_an_app_window_with_its_own_profile():
    cmd = launcher.window_command(Path("C:/Edge/msedge.exe"), "http://127.0.0.1:8000/", Path("C:/data/app-window"))
    assert cmd[0].endswith("msedge.exe")
    assert "--app=http://127.0.0.1:8000/" in cmd
    assert any(part.startswith("--user-data-dir=") and part.endswith("app-window") for part in cmd)
    assert "--no-first-run" in cmd


def test_the_window_always_opens_with_the_intro_switched_on():
    assert launcher.window_url("http://127.0.0.1:8000/") == "http://127.0.0.1:8000/?splash=1"
    assert launcher.window_url("http://x/?player=5") == "http://x/?player=5&splash=1"


def test_the_app_window_is_opened_on_the_intro_address(monkeypatch):
    seen = []
    monkeypatch.setattr(launcher, "run_window", lambda cmd: seen.append(list(cmd)) or launcher.CLOSED)
    launcher.supervise(_Server(), "http://127.0.0.1:8000/", Path("/b"), Path("/p"))
    assert "--app=http://127.0.0.1:8000/?splash=1" in seen[0]


def test_a_second_window_on_a_running_copy_also_plays_the_intro(monkeypatch):
    seen = []
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda cmd: seen.append(list(cmd)))
    launcher.open_existing("http://127.0.0.1:8000/", Path("/b"), Path("/p"))
    assert "--app=http://127.0.0.1:8000/?splash=1" in seen[0]


# --- watching the window ------------------------------------------------------------------------------------------


class _Clock:
    def __init__(self, *ticks):
        self.ticks = list(ticks)

    def __call__(self):
        return self.ticks.pop(0)


class _Process:
    def __init__(self, error=None):
        self.error = error

    def wait(self):
        if self.error:
            raise self.error


def test_window_that_stays_open_then_closes_counts_as_closed():
    outcome = launcher.run_window(["x"], popen=lambda cmd: _Process(), clock=_Clock(0.0, 60.0))
    assert outcome == launcher.CLOSED


def test_window_that_returns_at_once_is_a_hand_off_not_a_close():
    outcome = launcher.run_window(["x"], popen=lambda cmd: _Process(), clock=_Clock(0.0, 0.4))
    assert outcome == launcher.HANDED_OFF


def test_window_that_cannot_start_is_reported():
    def boom(cmd):
        raise FileNotFoundError("no browser")

    assert launcher.run_window(["x"], popen=boom, clock=_Clock(0.0, 0.1)) == launcher.FAILED


class _Server:
    started = True
    should_exit = False


def test_closing_the_window_stops_the_server(monkeypatch):
    monkeypatch.setattr(launcher, "run_window", lambda cmd: launcher.CLOSED)
    held = []
    monkeypatch.setattr(launcher, "hold_until_stopped", lambda url: held.append(url))
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url))
    server = _Server()
    launcher.supervise(server, "http://x/", Path("/b"), Path("/p"))
    assert server.should_exit is True
    assert held == [] and opened == []


def test_a_hand_off_keeps_the_server_up_until_the_person_stops_it(monkeypatch):
    monkeypatch.setattr(launcher, "run_window", lambda cmd: launcher.HANDED_OFF)
    held = []
    monkeypatch.setattr(launcher, "hold_until_stopped", lambda url: held.append(url))
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url))
    server = _Server()
    launcher.supervise(server, "http://x/", Path("/b"), Path("/p"))
    assert held == ["http://x/"]
    assert opened == []  # the window may already be open, so no second one
    assert server.should_exit is True


@pytest.mark.parametrize("browser", [None, Path("/b")])
def test_without_a_working_window_the_default_browser_is_used(monkeypatch, browser):
    monkeypatch.setattr(launcher, "run_window", lambda cmd: launcher.FAILED)
    monkeypatch.setattr(launcher, "hold_until_stopped", lambda url: None)
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url))
    launcher.supervise(_Server(), "http://x/", browser, Path("/p"))
    assert opened == ["http://x/"]


def test_supervise_gives_up_if_the_server_never_starts(monkeypatch):
    monkeypatch.setattr(launcher, "STARTUP_SECONDS", 0.2)
    called = []
    monkeypatch.setattr(launcher, "run_window", lambda cmd: called.append(cmd))
    server = _Server()
    server.started = False
    launcher.supervise(server, "http://x/", Path("/b"), Path("/p"))
    assert called == []


# --- ports and spotting a running copy -----------------------------------------------------------------------------


def test_is_lodestar_recognises_its_own_page():
    with page_on_port("Lodestar") as page:
        assert launcher.is_lodestar(page.port)


def test_is_lodestar_ignores_other_pages_and_closed_ports():
    with page_on_port("Something else") as page:
        assert not launcher.is_lodestar(page.port)
    assert not launcher.is_lodestar(free_port())


def test_is_lodestar_skips_any_configured_proxy(monkeypatch):
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")  # nothing listens there
    with page_on_port("Lodestar") as page:
        assert launcher.is_lodestar(page.port)


def test_choose_port_takes_the_preferred_one_when_free():
    port = free_port()
    assert launcher.choose_port(port) == (port, False)


def test_choose_port_moves_on_when_another_program_has_it():
    with page_on_port("Something else") as page:
        port, running = launcher.choose_port(page.port, span=20)
    assert port != page.port and not running


def test_choose_port_recognises_a_running_copy():
    with page_on_port("Lodestar") as page:
        assert launcher.choose_port(page.port) == (page.port, True)


def test_choose_port_does_not_reuse_a_copy_from_an_older_download():
    with page_on_port("Lodestar", version="4.2") as old:
        port, running = launcher.choose_port(old.port, span=20)
    assert port != old.port and not running


def test_choose_port_does_not_reuse_a_build_that_reports_no_version():
    with page_on_port("Lodestar", version=None) as old:
        port, running = launcher.choose_port(old.port, span=20)
    assert port != old.port and not running


def test_choose_port_uses_the_new_copy_after_skipping_an_old_one():
    old = page_on_port("Lodestar", version="4.2")
    old.__enter__()
    try:
        # the next port up already runs this version, so that is the one to reuse
        with page_on_port("Lodestar", port=old.port + 1) as current:
            assert launcher.choose_port(old.port, span=5) == (current.port, True)
    except OSError:  # that neighbouring port was taken by something else on this machine
        pytest.skip("the port next door is busy")
    finally:
        old.__exit__(None, None, None)


def test_choose_port_does_not_reuse_a_copy_that_keeps_its_data_somewhere_else():
    """Another Windows user's Lodestar answers on the same local address; opening it would show their players."""
    with page_on_port("Lodestar", data_id="0123456789ab") as theirs:
        port, running = launcher.choose_port(theirs.port, span=20)
    assert port != theirs.port and not running


def test_choose_port_does_not_reuse_a_build_that_reports_no_data_folder():
    with page_on_port("Lodestar", data_id=None) as old:
        port, running = launcher.choose_port(old.port, span=20)
    assert port != old.port and not running


def test_choose_port_reuses_a_copy_with_the_same_data_folder_id():
    with page_on_port("Lodestar", data_id="feedfacecafe") as page:
        assert launcher.choose_port(page.port, data_id="feedfacecafe") == (page.port, True)


def test_running_data_id_reads_what_the_copy_reports():
    with page_on_port("Lodestar", data_id="abc123abc123") as page:
        assert launcher.running_data_id(page.port) == "abc123abc123"
    with page_on_port("Lodestar", data_id=None) as page:
        assert launcher.running_data_id(page.port) is None
    assert launcher.running_data_id(free_port()) is None


def test_running_version_reads_what_the_copy_reports():
    with page_on_port("Lodestar", version="9.9") as page:
        assert launcher.running_version(page.port) == "9.9"
    with page_on_port("Lodestar", version=None) as page:
        assert launcher.running_version(page.port) is None
    assert launcher.running_version(free_port()) is None


def test_choose_port_reports_when_nothing_is_available():
    with page_on_port("Something else") as page:
        with pytest.raises(OSError):
            launcher.choose_port(page.port, span=1)


def test_the_log_sits_beside_the_saved_history(monkeypatch, tmp_path):
    monkeypatch.setenv("DEADLOCK_COACH_DB", str(tmp_path / "history" / "coach.db"))
    assert launcher.log_path() == tmp_path / "history" / "lodestar.log"
    assert launcher.data_dir() == tmp_path / "history"


# --- the real thing, as a separate process ---------------------------------------------------------------------------


def _get(port: int, path: str = "/") -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:{port}{path}", timeout=2) as reply:
        return reply.read().decode()


def _wait_until_up(port: int, process: subprocess.Popen, seconds: float = 20.0) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError(f"launcher exited early with {process.returncode}")
        try:
            if "<title>Lodestar" in _get(port):
                return
        except OSError:
            time.sleep(0.2)
    raise AssertionError("the server did not come up")


def _start(tmp_path, port, *extra, env_extra=None):
    env = dict(os.environ, DEADLOCK_COACH_DB=str(tmp_path / "data" / "coach.db"))
    env.pop("LODESTAR_BROWSER", None)
    env.update(env_extra or {})
    return subprocess.Popen(
        [sys.executable, "-m", "app.launcher", "--port", str(port), *extra],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )


posix_only = pytest.mark.skipif(sys.platform == "win32", reason="uses a shell script as the fake browser")


@posix_only
def test_server_starts_serves_the_app_and_stops_on_interrupt(tmp_path):
    port = free_port()
    process = _start(tmp_path, port, "--no-window")
    try:
        _wait_until_up(port, process)
        health = json.loads(_get(port, "/api/health"))
        assert health["status"] == "ok" and health["version"] == launcher.__version__
        assert re.fullmatch(r"[0-9a-f]{12}", health["data_id"])
        assert (tmp_path / "data" / "lodestar.log").exists()
    finally:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            raise
    # uvicorn shuts down cleanly and then re-raises the interrupt, so the status is either 0 or "interrupted".
    assert process.returncode in (0, -signal.SIGINT)


@posix_only
def test_starting_a_second_time_reuses_the_running_copy(tmp_path):
    port = free_port()
    first = _start(tmp_path, port, "--no-window")
    try:
        _wait_until_up(port, first)
        second = _start(tmp_path, port, "--no-window")
        assert second.wait(timeout=15) == 0
        assert first.poll() is None  # the first copy is untouched
    finally:
        first.send_signal(signal.SIGINT)
        first.wait(timeout=15)


@posix_only
def test_the_server_quits_when_the_window_closes(tmp_path):
    marker = tmp_path / "window.txt"
    fake = tmp_path / "fake-browser.sh"
    fake.write_text('#!/bin/sh\necho "$@" > "$MARKER"\nsleep 4\n')
    fake.chmod(0o755)
    port = free_port()
    process = _start(tmp_path, port, env_extra={"LODESTAR_BROWSER": str(fake), "MARKER": str(marker)})
    try:
        assert process.wait(timeout=40) == 0  # it stopped by itself once the "window" ended
    finally:
        if process.poll() is None:
            process.kill()
    args = marker.read_text()
    assert f"--app=http://127.0.0.1:{port}/" in args
    assert "--user-data-dir=" in args and "app-window" in args
    with pytest.raises(OSError):
        _get(port)


@posix_only
def test_it_runs_without_a_console_like_pythonw(tmp_path):
    """Under pythonw, sys.stdout and sys.stderr are None. Nothing may print to them, and the log gets the story."""
    port = free_port()
    code = (
        "import sys; sys.stdout = None; sys.stderr = None\n"
        "from app.launcher import main\n"
        f"sys.exit(main(['--no-window', '--port', '{port}']))\n"
    )
    env = dict(os.environ, DEADLOCK_COACH_DB=str(tmp_path / "data" / "coach.db"))
    process = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, env=env)
    try:
        _wait_until_up(port, process)
        assert "<title>Lodestar" in _get(port)
    finally:
        process.send_signal(signal.SIGINT)
        process.wait(timeout=15)
    assert "Starting at" in (tmp_path / "data" / "lodestar.log").read_text()


@posix_only
def test_in_the_app_window_steam_sign_in_opens_the_real_browser(tmp_path):
    """The window has no address bar, so the server is told to send Steam to the default browser."""
    marker = tmp_path / "window.txt"
    fake = tmp_path / "fake-browser.sh"
    fake.write_text('#!/bin/sh\necho "$@" > "$MARKER"\nsleep 8\n')
    fake.chmod(0o755)
    port = free_port()
    process = _start(
        tmp_path, port, env_extra={"LODESTAR_BROWSER": str(fake), "MARKER": str(marker), "BROWSER": "true"}
    )
    try:
        _wait_until_up(port, process)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        reply = opener.open(urllib.request.Request(f"http://127.0.0.1:{port}/api/auth/steam/start", data=b"", method="POST"), timeout=5)
        import json

        body = json.loads(reply.read())
        assert body["opened"] is True  # "true" stands in for the default browser
        assert body["url"].startswith("https://steamcommunity.com/openid/login?")
    finally:
        process.kill()
        process.wait(timeout=10)


@posix_only
def test_in_a_plain_browser_tab_steam_opens_in_the_same_tab(tmp_path):
    port = free_port()
    process = _start(tmp_path, port, "--no-window", env_extra={"BROWSER": "true"})
    try:
        _wait_until_up(port, process)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        reply = opener.open(urllib.request.Request(f"http://127.0.0.1:{port}/api/auth/steam/start", data=b"", method="POST"), timeout=5)
        import json

        assert json.loads(reply.read())["opened"] is False  # the page itself goes to Steam
    finally:
        process.send_signal(signal.SIGINT)
        process.wait(timeout=15)
