"""The optional custom window: when it is used, what the page may ask of it, and that every failure falls back.

pywebview and Windows are not available here, so a small stand-in for the ``webview`` module is used. These tests
prove Lodestar's own logic (the decision, the fallbacks, the allow-list, the clamping, the page wiring); they cannot
prove that pywebview 6.1 itself behaves as the stand-in does on Windows.
"""

import re
import sys
import threading
import types
from pathlib import Path

import pytest

from app import launcher, shell

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "static"
URL = "http://127.0.0.1:8765/"


# --- a stand-in for pywebview -----------------------------------------------------------------------------------


class _Event:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def fire(self, *args):
        for handler in list(self.handlers):
            handler(*args)


class FakeWindow:
    def __init__(self, url, **options):
        self.url = url
        self.options = options
        self.calls = []
        self.x, self.y, self.width, self.height = 100, 80, options.get("width"), options.get("height")
        self.current = url
        self.events = types.SimpleNamespace(
            loaded=_Event(), maximized=_Event(), restored=_Event(), closed=_Event()
        )

    def minimize(self):
        self.calls.append(("minimize",))

    def maximize(self):
        self.calls.append(("maximize",))

    def restore(self):
        self.calls.append(("restore",))

    def destroy(self):
        self.calls.append(("destroy",))

    def resize(self, width, height):
        self.calls.append(("resize", width, height))
        self.width, self.height = width, height

    def move(self, x, y):
        self.calls.append(("move", x, y))
        self.x, self.y = x, y

    def get_current_url(self):
        return self.current

    def load_url(self, url):
        self.calls.append(("load_url", url))
        self.current = url


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def fake_webview(*, on_start=None, create_error=None, start_error=None):
    """A module that looks like ``webview``. ``on_start(window)`` runs while "the window is open"."""
    module = types.ModuleType("webview")
    module.settings = {}
    module.windows = []
    module.start_kwargs = None

    def create_window(title, url, **options):
        if create_error:
            raise create_error
        window = FakeWindow(url, title=title, **options)
        module.windows.append(window)
        return window

    def start(**kwargs):
        module.start_kwargs = kwargs
        if start_error:
            raise start_error
        if on_start:
            on_start(module.windows[0])

    module.create_window = create_window
    module.start = start
    return module


# --- deciding ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value,expected",
    [("", "auto"), ("auto", "auto"), ("0", "off"), ("off", "off"), (" No ", "off"), ("1", "on"), ("TRUE", "on"), ("on", "on")],
)
def test_mode_reads_the_switch(value, expected):
    assert shell.mode({"LODESTAR_SHELL": value}) == expected


def test_mode_defaults_to_auto_when_not_set():
    assert shell.mode({}) == "auto"


def test_decide_says_yes_on_windows_with_pywebview_and_webview2():
    ok, why = shell.decide({}, platform="win32", installed=lambda: True, runtime=lambda: "120.0.1")
    assert ok and "installed" in why


def test_decide_says_no_without_pywebview():
    ok, why = shell.decide({}, platform="win32", installed=lambda: False, runtime=lambda: "120.0.1")
    assert not ok and "pywebview" in why


def test_decide_says_no_without_the_webview2_runtime():
    ok, why = shell.decide({}, platform="win32", installed=lambda: True, runtime=lambda: None)
    assert not ok and "WebView2" in why


def test_decide_says_no_off_windows_unless_forced():
    assert shell.decide({}, platform="linux", installed=lambda: True, runtime=lambda: "1")[0] is False
    assert shell.decide({"LODESTAR_SHELL": "1"}, platform="linux", installed=lambda: True)[0] is True


def test_switch_off_wins_over_everything():
    ok, why = shell.decide({"LODESTAR_SHELL": "0"}, platform="win32", installed=lambda: True, runtime=lambda: "1")
    assert not ok and "LODESTAR_SHELL=0" in why


def test_switch_on_still_needs_pywebview():
    ok, _why = shell.decide({"LODESTAR_SHELL": "1"}, platform="win32", installed=lambda: False)
    assert ok is False


def test_decide_with_the_real_checks_is_false_here():
    # No pywebview is installed in the test environment, and this is not Windows.
    ok, _why = shell.decide({})
    assert ok is False


def test_webview2_version_reads_the_first_real_value():
    seen = []

    def read(hive, path, name):
        seen.append((hive, name))
        assert path.endswith(r"{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}")
        return {"HKLM": "0.0.0.0", "HKCU": "119.0.2151.58"}[hive] if len(seen) > 1 else None

    assert shell.webview2_version(read) == "119.0.2151.58"
    assert all(name == "pv" for _hive, name in seen)


def test_webview2_version_ignores_the_placeholder_and_missing_keys():
    assert shell.webview2_version(lambda *_a: "0.0.0.0") is None
    assert shell.webview2_version(lambda *_a: None) is None
    assert shell.webview2_version(lambda *_a: "") is None


def test_webview2_registry_is_not_read_off_windows():
    if sys.platform != "win32":
        assert shell._read_registry("HKLM", "SOFTWARE", "pv") is None


def test_webview_installed_is_false_without_the_package(monkeypatch):
    monkeypatch.setitem(sys.modules, "webview", None)  # None in sys.modules means "not importable"
    assert shell.webview_installed() is False


def test_webview_installed_is_true_when_a_package_of_that_name_is_found(monkeypatch):
    monkeypatch.setattr(shell.importlib.util, "find_spec", lambda name: object())
    assert shell.webview_installed() is True
    monkeypatch.setattr(shell.importlib.util, "find_spec", lambda name: (_ for _ in ()).throw(ValueError("odd")))
    assert shell.webview_installed() is False


# --- addresses --------------------------------------------------------------------------------------------------


def test_shell_address_marks_the_window():
    assert shell.shell_address("http://127.0.0.1:8765/") == "http://127.0.0.1:8765/?shell=1"
    assert shell.shell_address("http://127.0.0.1:8765/?a=1") == "http://127.0.0.1:8765/?a=1&shell=1"


@pytest.mark.parametrize(
    "url",
    [
        "https://steamcommunity.com/openid/login?x=1",
        "https://deadlock.wiki/Dynamo",
        "http://example.com/page",
        "https://sub.example.co.uk:8443/a?b=c#d",
    ],
)
def test_external_links_to_other_sites_are_allowed(url):
    assert shell.allowed_external(url)


@pytest.mark.parametrize(
    "url",
    [
        "",
        None,
        42,
        "javascript:alert(1)",
        "JavaScript:alert(1)",
        "file:///C:/Windows/System32/cmd.exe",
        "data:text/html,<script>alert(1)</script>",
        "blob:http://127.0.0.1:8765/abc",
        "ftp://example.com/x",
        "//example.com/x",
        "https://",
        "http://127.0.0.1:8765/",
        "http://localhost:8765/",
        "http://LOCALHOST./",
        "http://app.localhost/",
        "http://[::1]:8765/",
        "http://0.0.0.0/",
        "http://192.168.1.10/admin",
        "http://10.0.0.1/",
        "http://169.254.169.254/latest/meta-data",
        "https://user:pass@example.com/",
        "https://user@example.com/",
        "https://example.com/a b",
        "https://example.com/\nX: y",
        "https://example.com:notaport/",
        "https://example.com/" + "a" * 2100,
    ],
)
def test_everything_else_is_refused(url):
    assert not shell.allowed_external(url)


def test_is_home_compares_scheme_host_and_port():
    assert shell.is_home("http://127.0.0.1:8765/#/heroes", URL)
    assert shell.is_home("http://127.0.0.1:8765/api/x?y=1", URL)
    assert not shell.is_home("http://127.0.0.1:8766/", URL)
    assert not shell.is_home("https://127.0.0.1:8765/", URL)
    assert not shell.is_home("http://evil.example/", URL)
    assert not shell.is_home("http://127.0.0.1:8765@evil.example/", URL)
    assert not shell.is_home("http://127.0.0.1:bad/", URL)


# --- what the page may ask --------------------------------------------------------------------------------------


def make_api():
    opened = []
    api = shell.Api(open_url=lambda u: opened.append(u) or True)
    window = FakeWindow(URL, width=1360, height=900)
    api._attach(window)
    return api, window, opened


def test_the_page_can_reach_only_the_window_controls():
    public = {name for name in dir(shell.Api) if not name.startswith("_")}
    assert public == {
        "ping", "minimize", "is_maximized", "toggle_maximize", "close", "bounds", "set_bounds", "open_external",
    }


def test_ping_and_minimize_and_close():
    api, window, _ = make_api()
    assert api.ping() == "lodestar-shell"
    assert api.minimize() is True
    assert api.close() is True
    assert window.calls == [("minimize",), ("destroy",)]


def test_toggle_maximize_alternates_and_reports_the_state():
    api, window, _ = make_api()
    assert api.is_maximized() is False
    assert api.toggle_maximize() is True
    assert api.is_maximized() is True
    assert api.toggle_maximize() is False
    assert window.calls == [("maximize",), ("restore",)]


def test_a_failing_window_call_leaves_the_state_alone():
    api, window, _ = make_api()

    def boom():
        raise RuntimeError("no")

    window.maximize = boom
    assert api.toggle_maximize() is False
    assert api.is_maximized() is False


def test_a_missing_window_method_is_not_a_crash():
    api = shell.Api()
    assert api.minimize() is False  # nothing attached yet
    assert api.bounds() == {"x": 0, "y": 0, "width": 0, "height": 0}


def test_window_events_keep_the_maximized_flag_in_step():
    api, _window, _ = make_api()
    api._note_maximized(True)
    assert api.is_maximized() is True
    assert api.toggle_maximize() is False  # asks the window to restore


def test_bounds_reports_whole_numbers():
    api, window, _ = make_api()
    window.x, window.y = 12.7, -5
    assert api.bounds() == {"x": 12, "y": -5, "width": 1360, "height": 900}


def test_set_bounds_resizes_and_moves():
    api, window, _ = make_api()
    assert api.set_bounds(10, 20, 1200, 800) is True
    assert window.calls == [("resize", 1200, 800), ("move", 10, 20)]


def test_set_bounds_keeps_the_window_a_sensible_size():
    api, window, _ = make_api()
    api.set_bounds(0, 0, 10, 10)
    api.set_bounds(0, 0, 10**9, 10**9)
    assert window.calls[0] == ("resize", *shell.MIN_SIZE)
    assert window.calls[2] == ("resize", *shell.MAX_SIZE)


def test_set_bounds_ignores_nonsense_and_maximized_windows():
    api, window, _ = make_api()
    for args in [("a", 0, 1000, 700), (0, None, 1000, 700), (0, 0, float("nan"), 700), (0, 0, True, 700), (0, 0, float("inf"), 700)]:
        assert api.set_bounds(*args) is False
    assert window.calls == []
    api._note_maximized(True)
    assert api.set_bounds(0, 0, 1000, 700) is False
    assert window.calls == []


def test_open_external_uses_the_allow_list():
    api, _window, opened = make_api()
    assert api.open_external("https://steamcommunity.com/openid/login") is True
    assert api.open_external("javascript:alert(1)") is False
    assert api.open_external("http://127.0.0.1:8765/") is False
    assert api.open_external(None) is False
    assert opened == ["https://steamcommunity.com/openid/login"]


def test_open_external_survives_a_browser_that_will_not_open():
    def boom(_url):
        raise OSError("no browser")

    api = shell.Api(open_url=boom)
    assert api.open_external("https://example.com/") is False


# --- running the window -----------------------------------------------------------------------------------------


def test_run_shell_opens_a_frameless_window_and_reports_a_real_visit():
    clock = FakeClock()

    def during(window):
        window.events.loaded.fire(window)
        clock.now += 30

    module = fake_webview(on_start=during)
    outcome = shell.run_shell(URL, title="Lodestar", storage_path=None, module=module, clock=clock)
    assert outcome == shell.CLOSED
    (window,) = module.windows
    assert window.url == URL + "?shell=1"
    assert window.options["frameless"] is True
    assert window.options["easy_drag"] is False  # the page draws its own drag area
    assert window.options["min_size"] == shell.MIN_SIZE
    assert window.options["resizable"] is True
    assert isinstance(window.options["js_api"], shell.Api)
    assert module.start_kwargs["gui"] == "edgechromium"
    assert module.start_kwargs["debug"] is False
    assert module.settings["ALLOW_DOWNLOADS"] is True


def test_run_shell_gives_the_window_a_folder_for_its_settings(tmp_path):
    module = fake_webview()
    folder = tmp_path / "shell-window"
    clock = FakeClock()
    module.start = lambda **kw: (setattr(module, "start_kwargs", kw), setattr(clock, "now", clock.now + 30))[0]
    shell.run_shell(URL, storage_path=folder, module=module, clock=clock)
    assert folder.is_dir()
    assert module.start_kwargs["storage_path"] == str(folder)


def test_run_shell_without_the_package_fails_safe(monkeypatch):
    monkeypatch.setitem(sys.modules, "webview", None)
    assert shell.run_shell(URL) == shell.FAILED


def test_run_shell_fails_safe_when_the_window_cannot_be_created():
    module = fake_webview(create_error=RuntimeError("WebView2 would not start"))
    assert shell.run_shell(URL, module=module) == shell.FAILED


@pytest.mark.parametrize("error", [RuntimeError("boom"), OSError("gui"), SystemExit(1), ImportError("pythonnet")])
def test_run_shell_fails_safe_when_the_loop_raises(error):
    module = fake_webview(start_error=error)
    assert shell.run_shell(URL, module=module) == shell.FAILED


def test_run_shell_lets_ctrl_c_through():
    module = fake_webview(start_error=KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        shell.run_shell(URL, module=module)


def test_a_window_that_closes_at_once_is_a_failure():
    clock = FakeClock()

    def during(window):
        window.events.loaded.fire(window)
        clock.now += 0.2

    assert shell.run_shell(URL, module=fake_webview(on_start=during), clock=clock) == shell.FAILED


def test_a_window_that_never_loaded_the_page_is_a_failure_unless_open_a_long_time():
    clock = FakeClock()

    def short(_window):
        clock.now += 5

    def long(_window):
        clock.now += 60

    assert shell.run_shell(URL, module=fake_webview(on_start=short), clock=clock) == shell.FAILED
    assert shell.run_shell(URL, module=fake_webview(on_start=long), clock=clock) == shell.CLOSED


def test_without_load_events_a_short_stay_still_counts_as_a_visit():
    clock = FakeClock()
    module = fake_webview()
    original = module.create_window

    def create(title, url, **options):
        window = original(title, url, **options)
        window.events = types.SimpleNamespace()  # an older pywebview with none of the events
        return window

    module.create_window = create
    module.start = lambda **kw: setattr(clock, "now", clock.now + 5)
    assert shell.run_shell(URL, module=module, clock=clock) == shell.CLOSED
    module.start = lambda **kw: setattr(clock, "now", clock.now + 0.5)
    assert shell.run_shell(URL, module=module, clock=clock) == shell.FAILED


def test_leaving_the_app_is_undone_and_sent_to_the_browser():
    clock = FakeClock()
    opened = []

    def during(window):
        window.current = "https://example.com/phish"
        window.events.loaded.fire(window)
        clock.now += 30

    module = fake_webview(on_start=during)
    outcome = shell.run_shell(URL, module=module, clock=clock, open_url=lambda u: opened.append(u))
    assert outcome == shell.CLOSED
    assert opened == ["https://example.com/phish"]
    assert ("load_url", URL) in module.windows[0].calls


def test_leaving_the_app_to_a_local_address_is_undone_without_opening_it():
    clock = FakeClock()
    opened = []

    def during(window):
        window.current = "http://127.0.0.1:9999/"
        window.events.loaded.fire(window)
        clock.now += 30

    module = fake_webview(on_start=during)
    shell.run_shell(URL, module=module, clock=clock, open_url=lambda u: opened.append(u))
    assert opened == []
    assert ("load_url", URL) in module.windows[0].calls


def test_the_apps_own_pages_are_left_alone():
    clock = FakeClock()

    def during(window):
        window.current = URL + "?shell=1#/heroes"
        window.events.loaded.fire(window)
        clock.now += 30

    module = fake_webview(on_start=during)
    shell.run_shell(URL, module=module, clock=clock)
    assert not any(call[0] == "load_url" for call in module.windows[0].calls)


def test_maximize_events_update_the_api_state():
    clock = FakeClock()
    seen = []

    def during(window):
        api = window.options["js_api"]
        window.events.maximized.fire()
        seen.append(api.is_maximized())
        window.events.restored.fire()
        seen.append(api.is_maximized())
        window.events.loaded.fire(window)
        clock.now += 30

    shell.run_shell(URL, module=fake_webview(on_start=during), clock=clock)
    assert seen == [True, False]


# --- the launcher's use of it -----------------------------------------------------------------------------------


class FakeServer:
    """Enough of uvicorn.Server for the launcher: ``run`` marks it started and waits to be told to stop."""

    def __init__(self, fail_start=False):
        self.started = False
        self.should_exit = False
        self.fail_start = fail_start
        self.ran = threading.Event()

    def run(self):
        if self.fail_start:
            return
        self.started = True
        self.ran.set()
        while not self.should_exit:
            threading.Event().wait(0.01)


def test_serve_with_shell_stops_the_server_when_the_window_closes(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "run_shell_window", lambda url: shell.CLOSED)
    monkeypatch.setattr(launcher, "_open_and_wait", lambda *a: pytest.fail("should not fall back"))
    server = FakeServer()
    assert launcher.serve_with_shell(server, URL, None, tmp_path, 8765) == 0
    assert server.should_exit is True


def test_serve_with_shell_falls_back_once_to_the_usual_window(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(launcher, "run_shell_window", lambda url: shell.FAILED)

    def usual(server, url, browser, profile):
        calls.append((url, browser))
        server.should_exit = True

    monkeypatch.setattr(launcher, "_open_and_wait", usual)
    server = FakeServer()
    assert launcher.serve_with_shell(server, URL, tmp_path / "edge.exe", tmp_path, 8765) == 0
    assert calls == [(URL, tmp_path / "edge.exe")]  # exactly once, never a loop


def test_serve_with_shell_reports_a_server_that_cannot_start(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "run_shell_window", lambda url: pytest.fail("no window without a server"))
    with pytest.raises(RuntimeError):
        launcher.serve_with_shell(FakeServer(fail_start=True), URL, None, tmp_path, 8765)


def test_run_shell_window_turns_any_exception_into_a_fallback(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("anything")

    monkeypatch.setattr(shell, "run_shell", boom)
    assert launcher.run_shell_window(URL) == shell.FAILED


def test_run_shell_window_passes_the_app_window_address_and_a_settings_folder(monkeypatch, tmp_path):
    seen = {}

    def fake(url, **kwargs):
        seen["url"] = url
        seen.update(kwargs)
        return shell.CLOSED

    monkeypatch.setattr(shell, "run_shell", fake)
    monkeypatch.setattr(launcher, "data_dir", lambda: tmp_path)
    assert launcher.run_shell_window(URL) == shell.CLOSED
    assert seen["url"] == launcher.window_url(URL)
    assert seen["title"] == launcher.NAME
    assert seen["storage_path"] == tmp_path / "shell-window"


def test_open_existing_uses_the_custom_window_when_asked(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "run_shell_window", lambda url: shell.CLOSED)
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **k: pytest.fail("no second window"))
    monkeypatch.setattr(launcher.webbrowser, "open", lambda *a: pytest.fail("no browser tab"))
    launcher.open_existing(URL, tmp_path / "edge.exe", tmp_path, use_shell=True)


def test_open_existing_falls_back_to_the_usual_window_when_the_custom_one_fails(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(launcher, "run_shell_window", lambda url: shell.FAILED)
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda cmd, *a, **k: started.append(cmd))
    launcher.open_existing(URL, tmp_path / "edge.exe", tmp_path, use_shell=True)
    assert len(started) == 1


def test_open_existing_never_tries_the_custom_window_unless_asked(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "run_shell_window", lambda url: pytest.fail("not asked for"))
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **k: None)
    launcher.open_existing(URL, tmp_path / "edge.exe", tmp_path)


def test_without_pywebview_the_launcher_chooses_the_usual_window(monkeypatch):
    monkeypatch.setattr(shell, "webview_installed", lambda: False)
    assert shell.decide({}, platform="win32", runtime=lambda: "1")[0] is False


# --- the page ---------------------------------------------------------------------------------------------------


def test_the_page_loads_the_title_bar_script_before_anything_else():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    body = html[html.index("<body") :]
    first_script = re.search(r"<script[^>]*src=\"([^\"]+)\"", body).group(1)
    assert first_script == "/static/titlebar.js"
    assert "/static/titlebar.css" in html


def test_the_title_bar_has_the_three_buttons_and_a_drag_area():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for needle in ('id="titlebar"', 'id="tb-min"', 'id="tb-max"', 'id="tb-close"', "pywebview-drag-region", 'id="tb-name"'):
        assert needle in html, needle
    for needle in ("tb-min", "tb-max", "tb-close"):
        assert re.search(rf'<button[^>]*id="{needle}"[^>]*aria-label=', html), needle  # labelled for screen readers


def test_the_title_bar_script_only_acts_inside_the_custom_window():
    js = (STATIC / "titlebar.js").read_text(encoding="utf-8")
    assert "shell=1" in js or "shell" in js
    assert "has-titlebar" in js
    assert "innerHTML" not in js
    assert "eval(" not in js and "document.write" not in js
    # The class it puts on <html> must not be the app's own grid class.
    assert not re.search(r"classList\.add\(\s*[\"']shell[\"']\s*\)", js)


def test_the_title_bar_styles_are_hidden_by_default_and_use_the_safe_class():
    css = (STATIC / "titlebar.css").read_text(encoding="utf-8")
    assert "html.has-titlebar" in css
    assert not re.search(r"html\.shell\b", css)
    assert re.search(r"^\.titlebar,\s*\.tb-grip\s*\{\s*display:\s*none;\s*\}", css, flags=re.MULTILINE)
    assert re.search(r"html\.has-titlebar\s+\.titlebar\s*\{[^}]*display:\s*flex", css)  # shown only with the class


def test_the_title_bar_does_not_need_inline_script_or_style_for_a_strict_csp():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    bar = html[html.index('id="titlebar"') : html.index('<script src="/static/splash.js"')]
    assert "<script" not in bar
    assert " style=" not in bar
    assert "onclick" not in bar


def test_the_installer_tries_the_optional_window_package_and_carries_on_without_it():
    bat = (ROOT / "Install Lodestar.bat").read_text()
    assert "requirements-shell.txt" in bat
    line = next(l for l in bat.splitlines() if "requirements-shell.txt" in l and "pip" in l)
    assert "nul" in line  # its output stays out of the way
    after = bat[bat.index(line) :]
    assert "errorlevel" in after.splitlines()[1] + after.splitlines()[2]
    assert "exit /b" not in after.splitlines()[2]  # a failure here must not stop the install


def test_the_optional_requirements_are_pinned_and_separate_from_the_main_ones():
    shell_reqs = (ROOT / "requirements-shell.txt").read_text()
    main_reqs = (ROOT / "requirements.txt").read_text()
    assert re.search(r"^pywebview==\d", shell_reqs, flags=re.MULTILINE)
    assert "pywebview" not in main_reqs
    assert "pythonnet" not in main_reqs
