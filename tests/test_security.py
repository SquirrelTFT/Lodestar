"""The web-layer lockdown: cross-site requests, browser rules, public-mode startup, read-only switch, pinned installs."""

import hashlib
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import deps, security, startup
from app.main import app, get_source
from tests.fixtures import FakeSource

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "static"
ME = 22202

CROSS_SITE_IMAGE = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "image", "Sec-Fetch-Mode": "no-cors"}
GOOD_PUBLIC = {
    "LODESTAR_PUBLIC_URL": "https://lodestar.example.com",
    "LODESTAR_SECRET": "s" * 48,
    "LODESTAR_ALLOWED_HOSTS": "",
}


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def use(source):
    app.dependency_overrides[get_source] = lambda: source
    return source


def policy(response) -> dict[str, str]:
    """The Content-Security-Policy as {directive: value}."""
    text = response.headers["content-security-policy"]
    return {part.strip().split(" ", 1)[0]: (part.strip().split(" ", 1) + [""])[1] for part in text.split(";") if part.strip()}


# ---------------------------------------------------------------- another website using the app


def test_an_image_tag_on_another_site_can_no_longer_start_an_analysis(client):
    """The attack from the audit: <img src="http://127.0.0.1:8000/api/analyze?player=N"> did real work and wrote rows."""
    src = use(FakeSource())
    r = client.get("/api/analyze", params={"player": str(ME)}, headers=CROSS_SITE_IMAGE)
    assert r.status_code == 403 and "another website" in r.json()["detail"]
    assert src.baseline_calls == []  # nothing was asked of the Deadlock API
    assert deps.get_store().load_games(ME) == []  # and nothing was saved


@pytest.mark.parametrize("site", ["cross-site", "same-site", "Cross-Site"])
def test_any_api_request_from_another_site_is_refused_including_reads(client, site):
    for path in ("/api/health", "/api/heroes", "/api/me", "/api/favorites", "/api/overlay?player=1"):
        assert client.get(path, headers={"Sec-Fetch-Site": site}).status_code == 403, path


def test_a_change_with_no_origin_header_from_another_site_is_refused(client):
    r = client.post("/api/auth/signout", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403


@pytest.mark.parametrize("headers", [{}, {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"}])
def test_the_apps_own_pages_typed_addresses_and_old_clients_still_work(client, headers):
    use(FakeSource())
    assert client.get("/api/health", headers=headers).status_code == 200
    assert client.get("/api/heroes", headers=headers).status_code == 200


def test_the_stream_overlay_still_loads_and_polls(client):
    """OBS opens /overlay as a top-level page and the page then polls /api/overlay from its own origin."""
    use(FakeSource())
    assert client.get("/overlay", headers={"Sec-Fetch-Site": "none", "Sec-Fetch-Dest": "document"}).status_code == 200
    assert client.get(f"/api/overlay?player={ME}", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200


def test_the_steam_return_page_is_a_navigation_and_is_not_blocked(client):
    """Steam sends the browser back to /auth/steam/callback, which the guard must not mistake for another website."""
    r = client.get("/auth/steam/callback", headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"})
    assert r.status_code != 403 or "another website" not in r.text


def test_the_old_checks_still_hold(client):
    assert client.get("/api/health", headers={"Host": "evil.example.com"}).status_code == 400
    assert client.get("/api/health", headers={"Host": "127.0.0.1.evil.com"}).status_code == 400
    assert client.post("/api/auth/signout", headers={"Origin": "https://evil.example.com"}).status_code == 403
    assert client.post("/api/auth/signout", headers={"Origin": "null"}).status_code == 403
    assert client.post("/api/auth/signout", headers={"Origin": "http://testserver"}).status_code == 200


def test_the_docs_pages_are_off(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404, path


# ---------------------------------------------------------------- the browser's rules


@pytest.mark.parametrize("path", ["/", "/overlay", "/privacy", "/static/app.js", "/api/health", "/robots.txt"])
def test_every_response_carries_the_browser_rules(client, path):
    r = client.get(path)
    assert r.status_code == 200
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    for name in ("camera", "microphone", "geolocation"):
        assert f"{name}=()" in r.headers["permissions-policy"]
    csp = policy(r)
    assert csp["script-src"] == "'self'"  # no inline script, no other site's script
    assert csp["default-src"] == "'self'" and csp["connect-src"] == "'self'" and csp["font-src"] == "'self'"
    assert csp["frame-ancestors"] == "'self'"  # the Share tab frames the overlay; no other site may frame the app
    assert csp["base-uri"] == "'none'" and csp["object-src"] == "'none'" and csp["form-action"] == "'self'"
    assert "https:" in csp["img-src"] and "'unsafe-inline'" not in csp["script-src"]


def test_a_refused_request_carries_the_rules_too(client):
    r = client.get("/api/heroes", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403 and "content-security-policy" in r.headers


@pytest.mark.parametrize("name", ["index.html", "overlay.html", "privacy.html"])
def test_no_page_has_an_inline_script_or_inline_event_handler(name):
    page = (STATIC / name).read_text(encoding="utf-8")
    assert not re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", page), "an inline script would be blocked by the policy"
    assert not re.findall(r"\son[a-z]+\s*=", page), "an inline event handler would be blocked by the policy"
    assert "javascript:" not in page


def test_the_intro_gate_loads_first_and_without_defer():
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    gate = page.index('<script src="/static/gate.js"></script>')  # synchronous: it must run before the page paints
    assert gate < page.index("</head>") and gate < page.index('<script src="/static/splash.js"')


def test_no_script_loads_from_another_site():
    for name in ("index.html", "overlay.html", "privacy.html"):
        page = (STATIC / name).read_text(encoding="utf-8")
        for src in re.findall(r'<script[^>]*\bsrc="([^"]+)"', page):
            assert src.startswith("/static/"), (name, src)


def test_api_answers_are_never_indexed_and_sign_in_answers_are_never_stored(client):
    assert client.get("/api/health").headers["x-robots-tag"] == "noindex"
    assert client.get("/api/health").headers.get("cache-control") != "no-store"
    assert client.get("/api/me").headers["cache-control"] == "no-store"
    assert client.post("/api/auth/signout").headers["cache-control"] == "no-store"
    assert "x-robots-tag" not in client.get("/").headers


def test_robots_txt_keeps_crawlers_off_the_api_and_the_overlay(client):
    r = client.get("/robots.txt")
    assert r.headers["content-type"].startswith("text/plain")
    assert "Disallow: /api" in r.text and "Disallow: /overlay" in r.text


# ---------------------------------------------------------------- the read-only switch


def test_read_only_refuses_every_change_but_still_answers_reads(client, monkeypatch):
    use(FakeSource())
    monkeypatch.setenv("LODESTAR_READONLY", "1")
    for method, path in (("POST", "/api/auth/signout"), ("PUT", "/api/favorites/5"), ("DELETE", "/api/favorites/5"), ("POST", "/api/focus")):
        r = client.request(method, path, json={})
        assert r.status_code == 503 and r.json()["detail"] == "Lodestar is read-only right now.", (method, path)
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/heroes").status_code == 200
    assert client.get("/").status_code == 200


def test_read_only_is_off_by_default_and_for_zero(client, monkeypatch):
    assert client.post("/api/auth/signout").status_code == 200
    monkeypatch.setenv("LODESTAR_READONLY", "0")
    assert client.post("/api/auth/signout").status_code == 200


# ---------------------------------------------------------------- public mode


@pytest.fixture
def public(monkeypatch):
    monkeypatch.setenv("LODESTAR_MODE", "public")
    for key, value in GOOD_PUBLIC.items():
        monkeypatch.setenv(key, value)


def test_in_public_mode_the_only_host_is_the_public_address(client, public):
    assert security.allowed_hosts() == {"lodestar.example.com"}
    assert client.get("/", headers={"Host": "lodestar.example.com"}).status_code == 200
    assert client.get("/", headers={"Host": "lodestar.example.com:443"}).status_code == 200
    assert client.get("/", headers={"Host": "127.0.0.1"}).status_code == 400
    assert client.get("/", headers={"Host": "localhost:8000"}).status_code == 400
    assert client.get("/", headers={"Host": "evil.example.com"}).status_code == 400


def test_in_public_mode_the_platform_health_check_works_by_any_name(client, public):
    assert client.get("/api/health", headers={"Host": "10.0.3.7:10000"}).status_code == 200
    assert client.get("/api/heroes", headers={"Host": "10.0.3.7:10000"}).status_code == 400


def test_in_public_mode_listed_extra_hosts_are_added_and_a_wildcard_is_ignored(client, public, monkeypatch):
    monkeypatch.setenv("LODESTAR_ALLOWED_HOSTS", "lodestar.onrender.com, *")
    assert security.allowed_hosts() == {"lodestar.example.com", "lodestar.onrender.com"}
    assert client.get("/", headers={"Host": "anything.example.org"}).status_code == 400


def test_in_local_mode_a_wildcard_still_means_any_host(monkeypatch):
    monkeypatch.setenv("LODESTAR_ALLOWED_HOSTS", "*")
    assert security.allowed_hosts() is None
    monkeypatch.setenv("LODESTAR_ALLOWED_HOSTS", "")
    assert security.allowed_hosts() == {"127.0.0.1", "localhost", "[::1]"}


def test_good_public_settings_have_no_problems():
    assert startup.public_problems(GOOD_PUBLIC) == []
    startup.check_public_settings(GOOD_PUBLIC)  # does not raise


@pytest.mark.parametrize(
    ("change", "mentions"),
    [
        ({"LODESTAR_PUBLIC_URL": ""}, "LODESTAR_PUBLIC_URL is not set"),
        ({"LODESTAR_PUBLIC_URL": "http://lodestar.example.com"}, "https"),
        ({"LODESTAR_PUBLIC_URL": "https://"}, "https"),
        ({"LODESTAR_PUBLIC_URL": "lodestar.example.com"}, "https"),
        ({"LODESTAR_SECRET": ""}, "LODESTAR_SECRET"),
        ({"LODESTAR_SECRET": "x" * 31}, "at least 32"),
        ({"LODESTAR_ALLOWED_HOSTS": "*"}, "must not contain *"),
        ({"LODESTAR_ALLOWED_HOSTS": "a.example.com, *"}, "must not contain *"),
    ],
)
def test_public_mode_refuses_to_start_with_unsafe_settings(change, mentions):
    env = {**GOOD_PUBLIC, **change}
    problems = startup.public_problems(env)
    assert len(problems) == 1 and mentions in problems[0]
    with pytest.raises(RuntimeError, match="will not start in public mode"):
        startup.check_public_settings(env)


def test_the_error_lists_every_problem_at_once():
    with pytest.raises(RuntimeError) as caught:
        startup.check_public_settings({"LODESTAR_ALLOWED_HOSTS": "*"})
    text = str(caught.value)
    assert "LODESTAR_PUBLIC_URL" in text and "LODESTAR_SECRET" in text and "must not contain *" in text


def test_the_server_itself_refuses_to_start_in_public_mode_with_bad_settings(monkeypatch):
    monkeypatch.setenv("LODESTAR_MODE", "public")
    monkeypatch.delenv("LODESTAR_PUBLIC_URL", raising=False)
    monkeypatch.delenv("LODESTAR_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="public mode"):
        with TestClient(app):
            pass


def test_the_server_starts_in_public_mode_with_good_settings(public):
    with TestClient(app, base_url="https://lodestar.example.com") as visitor:
        assert visitor.get("/api/health").status_code == 200


def test_local_mode_never_checks_public_settings(monkeypatch):
    monkeypatch.delenv("LODESTAR_MODE", raising=False)
    monkeypatch.delenv("LODESTAR_SECRET", raising=False)
    startup.check_public_settings()  # no environment given and local mode: nothing to check
    with TestClient(app):
        pass


# ---------------------------------------------------------------- telling two copies apart, and where the data lives


def test_the_data_folder_id_is_a_short_hash_that_does_not_give_the_folder_away(tmp_path, monkeypatch):
    monkeypatch.setenv("DEADLOCK_COACH_DB", str(tmp_path / "one" / "coach.db"))
    first = startup.data_folder_id()
    assert re.fullmatch(r"[0-9a-f]{12}", first) and "one" not in first
    assert first == startup.data_folder_id()
    assert first == hashlib.sha256(str((tmp_path / "one").resolve()).encode()).hexdigest()[:12]
    monkeypatch.setenv("DEADLOCK_COACH_DB", str(tmp_path / "two" / "coach.db"))
    assert startup.data_folder_id() != first


def test_health_reports_the_data_folder_id(client):
    assert client.get("/api/health").json()["data_id"] == startup.data_folder_id()


def test_the_data_directory_setting_moves_the_database(tmp_path, monkeypatch):
    from app.store import default_db_path

    monkeypatch.delenv("DEADLOCK_COACH_DB", raising=False)
    monkeypatch.setenv("LODESTAR_DATA_DIR", str(tmp_path / "disk"))
    assert default_db_path() == tmp_path / "disk" / "coach.db"
    monkeypatch.setenv("DEADLOCK_COACH_DB", str(tmp_path / "other.db"))
    assert default_db_path() == tmp_path / "other.db"  # the older, more specific setting wins


# ---------------------------------------------------------------- the privacy page


def test_the_privacy_page_says_what_is_kept_and_how_to_delete_it(client):
    r = client.get("/privacy")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    text = r.text
    for phrase in ("Delete my data", "opted out", "No ads", "Steam ID", "Notes and tags"):
        assert phrase in text, phrase
    assert 'href="/"' in text and "/static/app.css" in text


def test_the_footer_links_to_the_privacy_page_and_keeps_the_version_line(client):
    from app import __version__

    page = client.get("/").text
    assert 'href="/privacy"' in page and f"Lodestar {__version__}." in page


# ---------------------------------------------------------------- installs and deploy files


def _lines(name):
    return [ln.strip() for ln in (ROOT / name).read_text().splitlines() if ln.strip() and not ln.strip().startswith(("#", "-r"))]


def test_every_requirement_is_pinned_to_an_exact_version():
    for name in ("requirements.txt", "requirements-dev.txt", "requirements.lock"):
        for line in _lines(name):
            assert re.fullmatch(r"[A-Za-z0-9_.-]+==\d[\w.]*", line), (name, line)


def test_the_lock_file_covers_every_direct_requirement_at_the_same_version():
    lock = dict(line.split("==") for line in _lines("requirements.lock"))
    for line in _lines("requirements.txt") + _lines("requirements-dev.txt"):
        name, version = line.split("==")
        if name in lock:
            assert lock[name] == version, name
    for name in ("fastapi", "uvicorn", "deadlock-sdk", "pydantic", "starlette", "pydantic-core"):
        assert name in lock, name


def test_the_installer_asks_for_the_python_the_pins_need():
    bat = (ROOT / "Install Lodestar.bat").read_text()
    assert "(3, 11)" in bat and "Python 3.11 or newer" in bat  # fastapi 0.167 needs 3.11


def test_the_dockerfile_runs_one_unprivileged_worker_and_trusts_no_forwarded_address():
    text = (ROOT / "Dockerfile").read_text()
    assert re.search(r"^USER\s+(?!root)\S+", text, re.MULTILINE), "must not run as root"
    assert "HEALTHCHECK" in text and "/api/health" in text
    assert "requirements.lock" in text
    assert "forwarded-allow-ips" not in text.lower()  # the proxy ranges to trust are set by the host, in FORWARDED_ALLOW_IPS
    assert "--workers" not in text or "--workers 1" in text  # sessions and limits live in one process
    assert "LODESTAR_MODE=public" in text


def test_the_render_file_is_valid_and_asks_for_a_generated_secret():
    yaml = pytest.importorskip("yaml")
    spec = yaml.safe_load((ROOT / "render.yaml").read_text())
    service = spec["services"][0]
    assert service["type"] == "web" and service["healthCheckPath"] == "/api/health"
    env = {item["key"]: item for item in service["envVars"]}
    assert env["LODESTAR_MODE"]["value"] == "public"
    assert env["LODESTAR_SECRET"].get("generateValue") is True
    assert "LODESTAR_PUBLIC_URL" in env and "LODESTAR_DATA_DIR" in env


def test_env_example_lists_every_setting_the_code_reads():
    example = (ROOT / ".env.example").read_text()
    used = set()
    for path in (ROOT / "app").rglob("*.py"):
        used |= set(re.findall(r"""["']((?:LODESTAR|DEADLOCK)_[A-Z0-9_]+)["']""", path.read_text(encoding="utf-8")))
    used -= {"LODESTAR_DESKTOP"}  # set by the launcher itself, never by a person
    missing = sorted(name for name in used if name not in example)
    assert not missing, f".env.example does not mention: {missing}"


def test_the_docker_context_leaves_out_local_data_and_secrets():
    ignore = (ROOT / ".dockerignore").read_text()
    for entry in (".git", ".env", "*.db", "__pycache__", ".venv", "tests"):
        assert entry in ignore, entry
