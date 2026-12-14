"""Runs Lodestar like a desktop app.

Starting it brings up the local server and opens the page in its own window. With the optional pywebview package
installed that is Lodestar's own frameless window with its own title bar (``app/shell.py``); otherwise, or if that
window cannot be opened, it is Microsoft Edge or Chrome in "app" mode (no address bar or tabs). Closing the window
stops the server again, so nothing is left running in the background. If a Lodestar server is already running,
starting it again just opens another window on it.

Windows start it through the desktop shortcut that "Install Lodestar.bat" makes, which runs ``lodestar.pyw`` with
``pythonw`` so no console window appears. Everything it would have printed goes to ``lodestar.log`` next to the
saved history.

It also works from a terminal: ``python -m app.launcher`` (add ``--no-window`` to only run the server).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from . import __version__, shell
from .startup import data_folder_id
from .store import default_db_path

NAME = "Lodestar"
HOST = "127.0.0.1"
# The address stays the same from run to run: the stream overlay link and the window's own saved settings
# belong to it. A different port is used only when something else is already on this one.
DEFAULT_PORT = 8000
PORT_SPAN = 20
# A window that "closes" sooner than this was probably handed to an already-open browser, so it says nothing
# about whether the person is finished.
MIN_WINDOW_SECONDS = 3.0
STARTUP_SECONDS = 30.0

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("lodestar")

CLOSED, HANDED_OFF, FAILED = "closed", "handed_off", "failed"

_BROWSERS_UNDER_PROGRAM_FOLDERS = (
    ("Microsoft", "Edge", "Application", "msedge.exe"),
    ("Google", "Chrome", "Application", "chrome.exe"),
)
_PROGRAM_FOLDER_VARIABLES = ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")
_BROWSERS_ON_PATH = (
    "microsoft-edge", "msedge", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
)


# --- where things live -----------------------------------------------------------------------------------------


def data_dir() -> Path:
    """The folder that holds the saved history. The log and the window's own profile go beside it."""
    return default_db_path().parent


def log_path() -> Path:
    return data_dir() / "lodestar.log"


# --- finding a running copy and a free port ---------------------------------------------------------------------


def is_lodestar(port: int, timeout: float = 0.6) -> bool:
    """True if what answers on this port is a Lodestar page. Proxies are skipped on purpose: this is local."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://{HOST}:{port}/", timeout=timeout) as reply:
            body = reply.read(8192)
    except Exception:
        return False
    return b"<title>Lodestar" in body


def _health_field(port: int, field: str, timeout: float) -> Optional[str]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://{HOST}:{port}/api/health", timeout=timeout) as reply:
            value = json.loads(reply.read(4096)).get(field)
    except Exception:
        return None
    return value if isinstance(value, str) else None


def running_version(port: int, timeout: float = 0.6) -> Optional[str]:
    """The version the copy on this port reports, or None if it doesn't say (an older build, or not Lodestar)."""
    return _health_field(port, "version", timeout)


def running_data_id(port: int, timeout: float = 0.6) -> Optional[str]:
    """The data-folder fingerprint the copy on this port reports, or None if it doesn't say."""
    return _health_field(port, "data_id", timeout)


def port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if os.name != "nt":
            # Windows lets two programs share a port when this is set, so it is left off there.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((HOST, port))
        except OSError:
            return False
    return True


def choose_port(
    preferred: int = DEFAULT_PORT, span: int = PORT_SPAN, version: str = __version__, data_id: Optional[str] = None
) -> "tuple[int, bool]":
    """The first port from ``preferred`` that is either free or already running this version of Lodestar for this person.

    A copy from an older download that is still running is left alone and skipped: reusing it would open the
    old pages and none of the new features. So is a copy that keeps its data somewhere else, such as another Windows
    user's: every account on a computer shares the same local addresses, and reusing theirs would show their players.

    Returns ``(port, already_running)``.
    """
    mine = data_id if data_id is not None else data_folder_id()
    for port in range(preferred, preferred + span):
        if port_is_free(port):
            return port, False
        if is_lodestar(port):
            found = running_version(port)
            if found == version and running_data_id(port) == mine:
                return port, True
            log.warning(
                "Port %s has another Lodestar on it (version %s), so this one will use a different port.", port, found or "unknown"
            )
    raise OSError(f"No free port between {preferred} and {preferred + span - 1}.")


# --- the window -------------------------------------------------------------------------------------------------


def find_app_browser(
    env: Optional[Mapping[str, str]] = None,
    exists: Callable[[Any], bool] = os.path.exists,
    which: Callable[[str], Optional[str]] = shutil.which,
) -> Optional[Path]:
    """Edge (always on Windows 10 and 11), then Chrome. ``LODESTAR_BROWSER`` can point at another Chromium."""
    env = os.environ if env is None else env
    override = env.get("LODESTAR_BROWSER")
    if override and exists(override):
        return Path(override)
    for parts in _BROWSERS_UNDER_PROGRAM_FOLDERS:
        for variable in _PROGRAM_FOLDER_VARIABLES:
            base = env.get(variable)
            if not base:
                continue
            candidate = Path(base).joinpath(*parts)
            if exists(candidate):
                return candidate
    for name in _BROWSERS_ON_PATH:
        found = which(name)
        if found:
            return Path(found)
    return None


def window_url(url: str) -> str:
    """The address the app window opens. ``splash=1`` plays the intro even if Windows has animations switched off:
    the person asked for it, and it is skipped by any click or key press. The page drops it from the address again."""
    return url + ("&" if "?" in url else "?") + "splash=1"


def window_command(browser: Path, url: str, profile: Path) -> "list[str]":
    """An app-mode window with a profile of its own, so closing it ends that browser process cleanly."""
    return [
        str(browser),
        f"--app={url}",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-mode",
        "--window-size=1360,900",
    ]


def run_window(
    command: Sequence[str],
    *,
    popen: Callable[..., Any] = subprocess.Popen,
    clock: Callable[[], float] = time.monotonic,
    min_seconds: float = MIN_WINDOW_SECONDS,
) -> str:
    """Open the window and wait for it to close.

    ``CLOSED`` means it stayed open and then closed, ``HANDED_OFF`` means the browser returned at once (another
    process took over), ``FAILED`` means it could not be started.
    """
    started = clock()
    try:
        process = popen(list(command))
        process.wait()
    except OSError:
        log.exception("Could not open the app window")
        return FAILED
    return CLOSED if clock() - started >= min_seconds else HANDED_OFF


def _message_box(text: str, flags: int) -> None:
    import ctypes

    ctypes.windll.user32.MessageBoxW(None, text, NAME, flags | 0x40000)  # 0x40000 keeps it on top


def hold_until_stopped(url: str) -> None:
    """For when there is no window to watch: on Windows a box stays up until OK, elsewhere wait for Ctrl+C."""
    if sys.platform == "win32":
        _message_box(f"{NAME} is running at {url}\n\nKeep this open while you use it. Click OK to stop {NAME}.", 0x40)
    else:
        threading.Event().wait()


def show_error(message: str) -> None:
    if sys.platform == "win32":
        try:
            _message_box(message, 0x10)
            return
        except Exception:
            pass
    print(message, file=sys.stderr)


def _wait_for_start(server: Any) -> bool:
    deadline = time.monotonic() + STARTUP_SECONDS
    while not server.started:
        if server.should_exit or time.monotonic() > deadline:
            return False
        time.sleep(0.1)
    return True


def _open_and_wait(server: Any, url: str, browser: Optional[Path], profile: Path) -> None:
    """Open the usual (Edge or Chrome) window, and stop the server when it closes."""
    outcome = FAILED
    if browser is not None:
        outcome = run_window(window_command(browser, window_url(url), profile))
        if outcome == CLOSED:
            server.should_exit = True
            return
    if outcome == FAILED:
        webbrowser.open(url)
    hold_until_stopped(url)
    server.should_exit = True


def supervise(server: Any, url: str, browser: Optional[Path], profile: Path) -> None:
    """Open the window once the server is up, and stop the server when the window closes."""
    if not _wait_for_start(server):
        return
    _open_and_wait(server, url, browser, profile)


def run_shell_window(url: str) -> str:
    """Try Lodestar's own window. ``FAILED`` means the usual window should be used. Needs the main thread."""
    try:
        return shell.run_shell(window_url(url), title=NAME, storage_path=data_dir() / "shell-window")
    except Exception:
        log.exception("The custom window failed")
        return FAILED


def open_existing(url: str, browser: Optional[Path], profile: Path, use_shell: bool = False) -> None:
    """A copy is already running: open a window on it and leave it running."""
    if use_shell and run_shell_window(url) == shell.CLOSED:
        return
    if browser is not None:
        try:
            subprocess.Popen(window_command(browser, window_url(url), profile))
            return
        except OSError:
            log.exception("Could not open the app window")
    webbrowser.open(url)


def serve_with_shell(server: Any, url: str, browser: Optional[Path], profile: Path, port: int) -> int:
    """Run the server in a thread and Lodestar's own window on the main thread (pywebview insists on that).

    When the window closes the server stops. If the window cannot be used, the usual window takes over, once.
    """
    thread = threading.Thread(target=server.run, name="lodestar-server", daemon=True)
    thread.start()
    deadline = time.monotonic() + STARTUP_SECONDS
    while not server.started:
        if not thread.is_alive() or server.should_exit or time.monotonic() > deadline:
            raise RuntimeError(f"The server could not start on port {port}.")
        time.sleep(0.1)
    log.info("Starting at %s (custom window)", url)
    if run_shell_window(url) == shell.CLOSED:
        server.should_exit = True
    else:
        log.warning("Using the standard window instead of the custom one")
        _open_and_wait(server, url, browser, profile)
    thread.join(timeout=10)
    log.info("Stopped")
    return 0


# --- start-up ---------------------------------------------------------------------------------------------------


def setup_logging() -> None:
    """Under pythonw there is no console (stdout is None), so log to a file and give print() somewhere to go."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    try:
        data_dir().mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = RotatingFileHandler(log_path(), maxBytes=200_000, backupCount=1, encoding="utf-8")
    except OSError:
        handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root.addHandler(handler)


def _parse(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="lodestar", description=f"Run {NAME} as a desktop app.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"first port to try (default {DEFAULT_PORT})")
    parser.add_argument("--no-window", action="store_true", help="only run the server; do not open a window")
    return parser.parse_args(argv)


def _run(args: argparse.Namespace) -> int:
    port, already_running = choose_port(args.port)
    url = f"http://{HOST}:{port}/"
    browser = None if args.no_window else find_app_browser()
    profile = data_dir() / "app-window"
    use_shell, why = (False, "no window") if args.no_window else shell.decide()
    log.info("Custom window: %s (%s)", "yes" if use_shell else "no", why)

    if already_running:
        log.info("Already running at %s", url)
        if not args.no_window:
            open_existing(url, browser, profile, use_shell)
        return 0

    import uvicorn

    from .main import app

    if browser is not None or use_shell:
        # In an app window there is no address bar, so Steam's sign-in page is opened in the default browser instead.
        os.environ["LODESTAR_DESKTOP"] = "1"

    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, log_config=None, access_log=False))
    if use_shell:
        return serve_with_shell(server, url, browser, profile, port)
    if not args.no_window:
        threading.Thread(target=supervise, args=(server, url, browser, profile), daemon=True).start()
    log.info("Starting at %s (window: %s)", url, browser if browser else "default browser")
    try:
        server.run()
    except SystemExit:
        if not server.started:
            raise RuntimeError(f"The server could not start on port {port}.") from None
        raise
    log.info("Stopped")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse(argv)
    os.chdir(ROOT)
    setup_logging()
    try:
        return _run(args)
    except Exception as exc:
        log.exception("%s stopped on an error", NAME)
        show_error(f"{NAME} could not start.\n\n{exc}\n\nMore detail is in:\n{log_path()}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
