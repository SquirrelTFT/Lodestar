"""The optional custom window: Lodestar's own title bar instead of the Edge or Chrome one.

Lodestar normally opens in an Edge or Chrome "app" window. That window always carries the browser's own title bar,
which cannot be restyled. When the optional package pywebview is installed (``requirements-shell.txt``), Lodestar
opens its page in a frameless window instead and draws the title bar and the minimize, maximize and close buttons
itself (``static/titlebar.js`` and ``titlebar.css``).

Everything here is built to fail safe, because it cannot be tried without Windows:

* If pywebview, or the Microsoft Edge WebView2 runtime it needs, is missing, ``decide`` says no and the launcher
  uses the usual window.
* If the window cannot be created, raises while running, or closes at once (a crash), ``run_shell`` answers
  ``FAILED`` and the launcher falls back to the usual window once. It never loops.
* ``LODESTAR_SHELL=0`` forces the usual window and ``LODESTAR_SHELL=1`` forces the custom one (when pywebview is
  installed).

What the page may ask the window to do is deliberately small (``Api``): minimize, maximize or restore, close, read
and set its size and position, and open an ``https`` link in the default browser. The window only ever shows this
computer's own address; a link to any other site is sent to the default browser instead of loading where that
small set of controls exists.
"""

from __future__ import annotations

import importlib
import importlib.util
import ipaddress
import logging
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlsplit

log = logging.getLogger("lodestar")

# The same words the launcher uses for how a window ended.
CLOSED, FAILED = "closed", "failed"

START_SIZE = (1360, 900)
MIN_SIZE = (960, 640)
MAX_SIZE = (16_000, 16_000)
BACKGROUND = "#060a17"  # the page's ink colour, so a resize never flashes white
# A window that closes this soon after it opened never showed the app (a crash).
MIN_OPEN_SECONDS = 2.0
# If the page reported that it loaded, a shorter stay is still a real visit.
LOADED_OPEN_SECONDS = 1.0
# If we never heard the page load, only a long stay counts as a visit.
BLIND_OPEN_SECONDS = 10.0

_WEBVIEW2_CLIENT = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
_LOOPBACK_NAMES = frozenset({"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"})


# --- should the custom window be used? -------------------------------------------------------------------------


def mode(env: Optional[Mapping[str, str]] = None) -> str:
    """``off``, ``on`` or ``auto`` from ``LODESTAR_SHELL`` (0 / 1 / not set)."""
    value = (os.environ if env is None else env).get("LODESTAR_SHELL", "").strip().lower()
    if value in ("0", "off", "no", "false"):
        return "off"
    if value in ("1", "on", "yes", "true"):
        return "on"
    return "auto"


def webview_installed() -> bool:
    """Is pywebview importable? Looked up without importing it (importing it starts nothing but is slow)."""
    try:
        return importlib.util.find_spec("webview") is not None
    except (ImportError, ValueError):
        return False


def _read_registry(hive: str, path: str, name: str) -> Optional[str]:
    if sys.platform != "win32":
        return None
    import winreg

    root = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}[hive]
    try:
        with winreg.OpenKey(root, path) as key:
            value, _kind = winreg.QueryValueEx(key, name)
    except OSError:
        return None
    return value if isinstance(value, str) else None


def webview2_version(read: Callable[[str, str, str], Optional[str]] = _read_registry) -> Optional[str]:
    """The installed Microsoft Edge WebView2 runtime's version (where Microsoft documents it), or None."""
    for hive, base in (
        ("HKLM", "SOFTWARE\\WOW6432Node"),
        ("HKLM", "SOFTWARE"),
        ("HKCU", "Software"),
    ):
        version = read(hive, base + "\\" + _WEBVIEW2_CLIENT, "pv")
        if version and version != "0.0.0.0":
            return version
    return None


def decide(
    env: Optional[Mapping[str, str]] = None,
    *,
    platform: Optional[str] = None,
    installed: Optional[Callable[[], bool]] = None,
    runtime: Optional[Callable[[], Optional[str]]] = None,
) -> "tuple[bool, str]":
    """Whether to open the custom window, and a short reason for the log."""
    chosen = mode(env)
    if chosen == "off":
        return False, "switched off (LODESTAR_SHELL=0)"
    if not (installed or webview_installed)():
        return False, "pywebview is not installed"
    if chosen == "on":
        return True, "switched on (LODESTAR_SHELL=1)"
    if (platform or sys.platform) != "win32":
        return False, "the custom window is only used on Windows unless LODESTAR_SHELL=1"
    if not (runtime or webview2_version)():
        return False, "the Microsoft Edge WebView2 runtime was not found"
    return True, "pywebview and WebView2 are installed"


# --- addresses --------------------------------------------------------------------------------------------------


def shell_address(url: str) -> str:
    """The address the custom window opens. ``shell=1`` tells the page to draw its own title bar before it paints."""
    return url + ("&" if "?" in url else "?") + "shell=1"


def _is_loopback(host: str) -> bool:
    host = host.strip("[]").lower().rstrip(".")
    if not host:
        return True
    if host in _LOOPBACK_NAMES or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified or address.is_private or address.is_link_local


def allowed_external(url: Any) -> bool:
    """May the page ask for this address to be opened in the default browser?

    Only ``http`` and ``https`` addresses of other sites. Never this computer or another one on its network,
    never ``file:`` / ``javascript:`` / ``data:``, never an address with a name and password in it.
    """
    if not isinstance(url, str) or not url or len(url) > 2048:
        return False
    if any(ord(ch) < 33 or ord(ch) == 127 for ch in url):  # spaces, newlines and other control characters
        return False
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        parts.port  # noqa: B018 - raises for a nonsense port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not host:
        return False
    if parts.username is not None or parts.password is not None:
        return False
    return not _is_loopback(host)


def is_home(url: str, home: str) -> bool:
    """Is ``url`` a page of the app itself (same scheme, host and port as ``home``)?"""
    try:
        a, b = urlsplit(url), urlsplit(home)
        return (a.scheme, a.hostname, a.port) == (b.scheme, b.hostname, b.port)
    except ValueError:
        return False


# --- what the page may ask of the window -------------------------------------------------------------------------


def _whole(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return int(value)


class Api:
    """The only object the page can reach through pywebview's bridge. Names with a leading underscore stay hidden."""

    def __init__(self, open_url: Callable[[str], Any] = webbrowser.open) -> None:
        self._window: Any = None
        self._open = open_url
        self._maximized = False
        self._lock = threading.Lock()

    def _attach(self, window: Any) -> None:
        self._window = window

    def _note_maximized(self, value: bool) -> None:
        self._maximized = bool(value)

    def _call(self, name: str, *args: Any) -> bool:
        window = self._window
        method = getattr(window, name, None)
        if method is None:
            return False
        try:
            method(*args)
            return True
        except Exception:
            log.exception("The window could not %s", name)
            return False

    def ping(self) -> str:
        return "lodestar-shell"

    def minimize(self) -> bool:
        return self._call("minimize")

    def is_maximized(self) -> bool:
        return self._maximized

    def toggle_maximize(self) -> bool:
        """Maximize, or restore if it already is. Answers whether the window is maximized afterwards."""
        with self._lock:
            if self._call("restore" if self._maximized else "maximize"):
                self._maximized = not self._maximized
            return self._maximized

    def close(self) -> bool:
        return self._call("destroy")

    def bounds(self) -> "dict[str, int]":
        window = self._window
        out: "dict[str, int]" = {}
        for key in ("x", "y", "width", "height"):
            value = _whole(getattr(window, key, None))
            out[key] = 0 if value is None else value
        return out

    def set_bounds(self, x: Any, y: Any, width: Any, height: Any) -> bool:
        """Move and resize (used by the page's edge handles). Ignored while maximized; sizes are kept sensible."""
        if self._maximized:
            return False
        left, top, wide, high = _whole(x), _whole(y), _whole(width), _whole(height)
        if None in (left, top, wide, high):
            return False
        wide = max(MIN_SIZE[0], min(MAX_SIZE[0], wide))  # type: ignore[type-var]
        high = max(MIN_SIZE[1], min(MAX_SIZE[1], high))  # type: ignore[type-var]
        left = max(-MAX_SIZE[0], min(MAX_SIZE[0], left))  # type: ignore[type-var]
        top = max(-MAX_SIZE[1], min(MAX_SIZE[1], top))  # type: ignore[type-var]
        resized = self._call("resize", wide, high)
        moved = self._call("move", left, top)
        return resized and moved

    def open_external(self, url: Any) -> bool:
        if not allowed_external(url):
            log.warning("Refused to open an address from the page")
            return False
        try:
            return bool(self._open(url))
        except Exception:
            log.exception("Could not open a link in the default browser")
            return False


# --- the window ---------------------------------------------------------------------------------------------------


def _subscribe(window: Any, event: str, handler: Callable[..., Any]) -> bool:
    try:
        getattr(window.events, event).__iadd__(handler)
        return True
    except Exception:
        log.info("The window has no %s event on this pywebview version", event)
        return False


def run_shell(
    url: str,
    *,
    title: str = "Lodestar",
    storage_path: Optional[Path] = None,
    module: Any = None,
    clock: Callable[[], float] = time.monotonic,
    open_url: Callable[[str], Any] = webbrowser.open,
) -> str:
    """Open the custom window on ``url`` and wait for it to close. Must run on the main thread (pywebview needs it).

    Returns ``CLOSED`` when the person used it and closed it, ``FAILED`` for anything that means the usual window
    should be used instead.
    """
    try:
        webview = module if module is not None else importlib.import_module("webview")
    except Exception as exc:  # not installed, or its Windows parts did not load
        log.warning("The custom window is not available: %s", exc)
        return FAILED

    api = Api(open_url)
    loaded = threading.Event()
    watching_load = False
    started = clock()
    try:
        settings = getattr(webview, "settings", None)
        if isinstance(settings, dict):
            settings["ALLOW_DOWNLOADS"] = True  # the Share tab saves a card as a picture
            settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        window = webview.create_window(
            title,
            shell_address(url),
            js_api=api,
            width=START_SIZE[0],
            height=START_SIZE[1],
            min_size=MIN_SIZE,
            resizable=True,
            frameless=True,
            easy_drag=False,
            background_color=BACKGROUND,
            text_select=True,
        )
        api._attach(window)

        def on_loaded(*_args: Any) -> None:
            loaded.set()
            try:  # the bridge exists on whatever page is showing, so keep the window on this app's own pages
                current = window.get_current_url()
            except Exception:
                return
            if current and not is_home(current, url):
                log.warning("The window left the app; bringing it back")
                if allowed_external(current):
                    try:
                        open_url(current)
                    except Exception:
                        log.exception("Could not open that address in the default browser")
                try:
                    window.load_url(url)
                except Exception:
                    log.exception("Could not return to the app")

        watching_load = _subscribe(window, "loaded", on_loaded)
        _subscribe(window, "maximized", lambda *_a: api._note_maximized(True))
        _subscribe(window, "restored", lambda *_a: api._note_maximized(False))

        kwargs: "dict[str, Any]" = {"gui": "edgechromium", "debug": False, "private_mode": False}
        if storage_path is not None:
            try:
                Path(storage_path).mkdir(parents=True, exist_ok=True)
                kwargs["storage_path"] = str(storage_path)
            except OSError:
                log.info("No folder for the window's saved settings; it will not keep any")
        webview.start(**kwargs)
    except BaseException as exc:  # a failing GUI library may raise anything, including SystemExit
        if isinstance(exc, KeyboardInterrupt):
            raise
        log.exception("The custom window failed")
        return FAILED

    elapsed = clock() - started
    if watching_load:
        visited = loaded.is_set() and elapsed >= LOADED_OPEN_SECONDS
        if not visited:
            visited = elapsed >= BLIND_OPEN_SECONDS
    else:
        visited = elapsed >= MIN_OPEN_SECONDS
    if not visited:
        log.warning("The custom window closed after %.1f seconds without showing the app", elapsed)
    return CLOSED if visited else FAILED
