import pytest

from app import deps, main, ratelimit
from app.store import Store


@pytest.fixture(autouse=True)
def test_client_host(monkeypatch):
    """TestClient talks to a host called "testserver"; the app otherwise only answers local names.

    The secret and public address are what public mode needs to run at all; they do nothing in local mode, and the
    tests that check what happens without them remove them again.
    """
    monkeypatch.setenv("LODESTAR_ALLOWED_HOSTS", "testserver")
    monkeypatch.setenv("LODESTAR_SECRET", "t" * 48)
    monkeypatch.setenv("LODESTAR_PUBLIC_URL", "https://testserver")


@pytest.fixture(autouse=True)
def isolated_store(tmp_path):
    """Every test gets its own empty database, never the real one in the home folder."""
    deps._store = Store(tmp_path / "coach.db")
    main._overlay_cache.clear()
    yield deps._store
    deps._store = None
    main._overlay_cache.clear()


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    """The limiter keeps its buckets in the process; a test that runs in public mode must not inherit another's."""
    ratelimit.limiter.clear()
    yield
    ratelimit.limiter.clear()
