"""What one visitor can cost: cached windows, rate limits, the upstream budget, bounded work, and bounded inputs."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any

import httpx
import pytest
from deadlock_sdk import DeadlockError
from fastapi.testclient import TestClient

from app import budget, deps, main, ratelimit
from app.main import app, get_source
from app.source import MAX_SEARCH_LIMIT, SdkSource, SplitCache
from tests.fixtures import HERO_A, FakeSource, game, make_match
from tests.test_heatmap import death_match

ME = 22202
T0 = 1_800_000_000 - 1_800_000_000 % 3600 + 1234  # some moment 20 minutes into an hour


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def fresh_limits(monkeypatch):
    """No leftovers between tests: the rate limiter's table is global, and every test starts in local mode."""
    ratelimit.limiter.clear()
    for name in ("LODESTAR_MODE", "LODESTAR_RATE_HEAVY", "LODESTAR_RATE_SEARCH", "LODESTAR_RATE_LIGHT",
                 "LODESTAR_TRUSTED_PROXIES", "LODESTAR_UPSTREAM_PER_MIN"):
        monkeypatch.delenv(name, raising=False)
    yield
    ratelimit.limiter.clear()


def use(source: Any) -> Any:
    app.dependency_overrides[get_source] = lambda: source
    return source


def clock(monkeypatch, now: float) -> None:
    monkeypatch.setattr(budget.time, "time", lambda: now)


# ---------------------------------------------------------------------- the one-hour window


def test_the_window_starts_on_the_hour_and_is_the_same_for_a_whole_hour():
    assert budget.since_unix(30, now=T0) == T0 - 1234 - 30 * 86400
    assert budget.since_unix(30, now=T0 + 1) == budget.since_unix(30, now=T0)
    assert budget.since_unix(30, now=T0 + 3600 - 1235) == budget.since_unix(30, now=T0)  # the last second of the hour
    assert budget.since_unix(30, now=T0 + 3600 - 1234) == budget.since_unix(30, now=T0) + 3600  # the next hour
    assert budget.since_unix(7, now=T0) - budget.since_unix(30, now=T0) == 23 * 86400


def test_two_analyses_a_second_apart_ask_the_api_the_same_questions(client, monkeypatch):
    src = use(FakeSource())
    clock(monkeypatch, T0)
    assert client.get("/api/analyze", params={"player": "22202"}).status_code == 200
    clock(monkeypatch, T0 + 1)
    assert client.get("/api/analyze", params={"player": "22202"}).status_code == 200
    first, second = src.baseline_calls
    assert first == second


def test_the_other_windowed_pages_use_the_same_rounding(client, monkeypatch):
    src = use(FakeSource(kd_rows=[{"position_x": 1, "position_y": 1, "deaths": 1, "kills": 0, "killer_team": 0}]))
    clock(monkeypatch, T0)
    assert client.get("/api/deathmap/rank", params={"tier": 8}).status_code == 200
    assert client.get(f"/api/heroes/{HERO_A}").status_code == 200
    clock(monkeypatch, T0 + 5)
    assert client.get("/api/deathmap/rank", params={"tier": 8}).status_code == 200
    assert client.get(f"/api/heroes/{HERO_A}").status_code == 200
    assert src.kd_calls[0] == src.kd_calls[1]
    assert src.baseline_calls[0] == src.baseline_calls[1] and src.counter_calls[0] == src.counter_calls[1]


def _json_transport(requests: list[httpx.Request], body: Any = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[] if body is None else body)

    return httpx.MockTransport(handler)


def test_the_real_source_answers_the_second_look_from_its_cache(monkeypatch):
    """The point of the rounding: with the window moving every second, this was one request per look."""

    async def run() -> int:
        seen: list[httpx.Request] = []
        source = SdkSource(http_client=httpx.AsyncClient(transport=_json_transport(seen)))
        for now in (T0, T0 + 1, T0 + 2):
            await source.baseline(min_badge=80, max_badge=89, since_unix=budget.since_unix(30, now=now),
                                  min_duration_s=1500, max_duration_s=2700)
        await source.aclose()
        return len(seen)

    assert asyncio.run(run()) == 1


# ---------------------------------------------------------------------- the SDK cache


def test_match_records_have_a_small_cache_of_their_own():
    cache = SplitCache(entries=100, match_entries=8)
    for i in range(50):
        cache.set(f"json https://api.example/v1/matches/{i}/metadata?[]", {"big": i}, 60)
    for i in range(100):
        cache.set(f"json https://api.example/v1/analytics/hero-stats?{i}", [i], 60)
    assert len(cache) == 108  # 8 records and 100 answers: no number of records can push out an answer
    assert cache.get("json https://api.example/v1/analytics/hero-stats?0") == [0]
    assert cache.get("json https://api.example/v1/matches/0/metadata?[]") is None
    assert cache.get("json https://api.example/v1/matches/49/metadata?[]") == {"big": 49}
    cache.clear()
    assert len(cache) == 0


def test_the_cache_sizes_come_from_the_environment_within_bounds(monkeypatch):
    monkeypatch.setenv("LODESTAR_SDK_CACHE_ENTRIES", "1")
    monkeypatch.setenv("LODESTAR_SDK_CACHE_MATCHES", "99999")
    cache = SplitCache()
    assert cache._main.max_entries == 100 and cache._matches.max_entries == 400


# ---------------------------------------------------------------------- the upstream budget


def test_the_budget_refills_steadily_and_tells_you_when_to_come_back():
    now = [0.0]
    spend = budget.UpstreamBudget(60, clock=lambda: now[0])  # one a second, 60 at once
    for _ in range(60):
        spend.take()
    with pytest.raises(DeadlockError) as refused:
        spend.take()
    assert refused.value.code == "RATE_LIMITED" and refused.value.retry_after == 1.0
    now[0] += 5
    assert spend.remaining() == 5
    for _ in range(5):
        spend.take()
    with pytest.raises(DeadlockError):
        spend.take()
    assert (spend.spent, spend.refused) == (65, 2)


def test_the_budget_never_banks_more_than_a_minute():
    now = [0.0]
    spend = budget.UpstreamBudget(10, clock=lambda: now[0])
    now[0] += 3600
    assert spend.remaining() == 10


def test_only_real_requests_are_charged_not_answers_from_the_cache():
    async def run() -> tuple[int, int, str]:
        seen: list[httpx.Request] = []
        source = SdkSource(http_client=httpx.AsyncClient(transport=_json_transport(seen)))
        spend = budget.UpstreamBudget(2)
        assert source.attach_budget(spend)
        query = dict(min_badge=80, max_badge=89, since_unix=1, min_duration_s=None, max_duration_s=None)
        await source.baseline(**query)
        await source.baseline(**query)  # from the cache
        await source.baseline(**{**query, "min_badge": 70})
        try:
            await source.baseline(**{**query, "min_badge": 60})
            code = "none"
        except DeadlockError as err:
            code = err.code
        await source.aclose()
        return len(seen), spend.spent, code

    assert asyncio.run(run()) == (2, 2, "RATE_LIMITED")


def test_an_empty_budget_reaches_the_visitor_as_the_usual_rate_limit_answer(client):
    spend = budget.UpstreamBudget(1)
    use(budget.BudgetedSource(FakeSource(), spend, per_call=True))
    reply = client.get("/api/analyze", params={"player": "22202"})
    assert reply.status_code == 429 and "rate limiting" in reply.json()["detail"]
    assert int(reply.headers["Retry-After"]) >= 1


def test_a_real_upstream_rate_limit_passes_its_wait_on(client):
    use(FakeSource(rank_error=None, history_error=DeadlockError("slow", code="RATE_LIMITED", status=429, retry_after=7.2)))
    reply = client.get("/api/analyze", params={"player": "22202"})
    assert reply.status_code == 429 and reply.headers["Retry-After"] == "8"


def test_the_budget_is_off_in_local_mode_and_on_in_public_mode(monkeypatch):
    async def build() -> Any:
        source = budget.build_source(None)
        await source.aclose()
        return source

    assert isinstance(asyncio.run(build()), SdkSource)  # one person on their own computer: nothing to protect
    monkeypatch.setenv("LODESTAR_MODE", "public")
    wrapped = asyncio.run(build())
    assert isinstance(wrapped, budget.BudgetedSource) and wrapped.budget.per_minute == 300
    assert wrapped._inner._dl._transport._execute.__name__ == "counted"  # charged where the request leaves
    monkeypatch.setenv("LODESTAR_UPSTREAM_PER_MIN", "0")
    assert isinstance(asyncio.run(build()), SdkSource)
    monkeypatch.delenv("LODESTAR_MODE")
    monkeypatch.setenv("LODESTAR_UPSTREAM_PER_MIN", "40")
    assert asyncio.run(build()).budget.per_minute == 40


# ---------------------------------------------------------------------- sharing identical calls


class Counting:
    def __init__(self) -> None:
        self.calls = 0

    async def slow(self, key: Any, *, flavour: str = "plain") -> str:
        self.calls += 1
        await asyncio.sleep(0.01)
        if key == "boom":
            raise DeadlockError("nope", code="NOT_FOUND")
        return f"{key}:{flavour}"

    async def takes_a_list(self, items: list[int]) -> int:
        self.calls += 1
        await asyncio.sleep(0.01)
        return len(items)

    async def aclose(self) -> None:
        self.calls += 100

    def plain(self) -> str:
        return "not a coroutine"


def test_identical_calls_at_the_same_moment_share_one_answer():
    async def run() -> tuple[list[str], int, int]:
        inner = Counting()
        source = budget.BudgetedSource(inner)
        got = await asyncio.gather(*(source.slow("a") for _ in range(5)), source.slow("a", flavour="x"), source.slow("b"))
        return got, inner.calls, source.coalesced

    got, calls, coalesced = asyncio.run(run())
    assert got == ["a:plain"] * 5 + ["a:x", "b:plain"] and calls == 3 and coalesced == 4


def test_a_shared_failure_reaches_everyone_and_is_not_remembered():
    async def run() -> tuple[list[Any], int]:
        inner = Counting()
        source = budget.BudgetedSource(inner)
        first = await asyncio.gather(*(source.slow("boom") for _ in range(3)), return_exceptions=True)
        again = await asyncio.gather(source.slow("boom"), return_exceptions=True)
        return first + again, inner.calls

    results, calls = asyncio.run(run())
    assert all(isinstance(r, DeadlockError) and r.code == "NOT_FOUND" for r in results) and calls == 2


def test_unusual_arguments_and_non_calls_pass_straight_through():
    async def run() -> tuple[int, str, int]:
        inner = Counting()
        source = budget.BudgetedSource(inner)
        lengths = await asyncio.gather(source.takes_a_list([1, 2]), source.takes_a_list([1, 2]))  # a list cannot be a key
        text = source.plain()
        await source.aclose()
        return sum(lengths), text, inner.calls

    assert asyncio.run(run()) == (4, "not a coroutine", 102)


def test_a_cancelled_caller_does_not_cancel_the_shared_call():
    async def run() -> str:
        inner = Counting()
        source = budget.BudgetedSource(inner)
        impatient = asyncio.ensure_future(source.slow("a"))
        patient = asyncio.ensure_future(source.slow("a"))
        await asyncio.sleep(0)
        impatient.cancel()
        return await patient

    assert asyncio.run(run()) == "a:plain"


def test_each_call_is_charged_when_the_source_cannot_count_at_the_wire():
    async def run() -> int:
        spend = budget.UpstreamBudget(100)
        source = budget.BudgetedSource(Counting(), spend, per_call=True)
        await asyncio.gather(source.slow("a"), source.slow("a"), source.slow("b"))  # the two "a" calls are one call
        return spend.spent

    assert asyncio.run(run()) == 2


# ---------------------------------------------------------------------- bounded work


def test_a_gate_lets_only_so_many_through_and_survives_a_new_event_loop():
    gate = budget.Gate(2)

    async def run() -> int:
        running = peak = 0

        async def one() -> None:
            nonlocal running, peak
            async with gate.slot():
                running += 1
                peak = max(peak, running)
                await asyncio.sleep(0.01)
                running -= 1

        await asyncio.gather(*(one() for _ in range(8)))
        return peak

    assert asyncio.run(run()) == 2
    assert asyncio.run(run()) == 2  # a second loop (as when tests make a new client) gets a working gate, not an error


def test_slow_computing_runs_off_the_event_loop_and_only_a_couple_at_once():
    async def run() -> tuple[bool, int]:
        loop_thread = threading.get_ident()
        active = peak = 0
        lock = threading.Lock()

        def work() -> int:
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.03)
            with lock:
                active -= 1
            return threading.get_ident()

        threads = await asyncio.gather(*(budget.offload(work) for _ in range(6)))
        return all(t != loop_thread for t in threads), peak

    elsewhere, peak = asyncio.run(run())
    assert elsewhere and peak <= budget.CPU_GATE.limit


def test_the_big_analysis_does_not_run_on_the_event_loop_thread(client, monkeypatch):
    seen: dict[str, int] = {}

    class Spy(FakeSource):
        async def rank(self, account_id):
            seen["loop"] = threading.get_ident()
            return await super().rank(account_id)

    real = main.build_report

    def spy_report(**kwargs):
        seen["report"] = threading.get_ident()
        return real(**kwargs)

    monkeypatch.setattr(main, "build_report", spy_report)
    use(Spy())
    assert client.get("/api/analyze", params={"player": "22202"}).status_code == 200
    assert seen["report"] != seen["loop"]


def test_a_failure_is_remembered_so_a_retry_loop_does_not_hammer_the_api():
    now = [0.0]
    failed = budget.NegativeCache(ttl=60, max_entries=3, clock=lambda: now[0])
    failed.add(1)
    assert failed.hit(1) and not failed.hit(2)
    now[0] = 59
    assert failed.hit(1)
    now[0] = 61
    assert not failed.hit(1)
    for key in range(10):  # never more than max_entries
        failed.add(key)
        now[0] += 1
    assert len(failed._until) <= 3 and failed.hit(9)


def save(games: list[dict[str, Any]]) -> None:
    deps.get_store().save_games(ME, games)


def yours(client, **params):
    return client.get("/api/deathmap/yours", params={"account_id": ME, **params})


def test_one_death_map_fetches_at_most_a_dozen_new_matches_and_the_next_look_reads_more(client):
    save([game(i) for i in range(30)])
    src = use(FakeSource(matches={1000 + i: death_match(1000 + i) for i in range(30)}))
    first = yours(client, games=30).json()
    assert len(src.match_calls) == main.DEATHMAP_FETCH_CAP == 12
    assert (first["matches_read"], first["matches_unreadable"], first["reasons"]) == (12, 18, ["deferred"])
    yours(client, games=30)
    yours(client, games=30)
    body = yours(client, games=30).json()
    assert len(src.match_calls) == 30 and len(set(src.match_calls)) == 30  # nothing was fetched twice
    assert (body["matches_read"], body["matches_unreadable"]) == (30, 0)


def test_the_death_map_shares_one_gate_across_all_requests():
    assert isinstance(main._deathmap_gate, budget.Gate) and main._deathmap_gate.limit == main.DEATHMAP_CONCURRENCY


def test_the_overlay_cache_never_holds_more_than_its_limit(client):
    use(FakeSource())
    for i in range(1, main._OVERLAY_CACHE_MAX + 10):
        assert client.get("/api/overlay", params={"player": str(i)}).status_code == 200
    assert len(main._overlay_cache) <= main._OVERLAY_CACHE_MAX


# ---------------------------------------------------------------------- the rate limiter


@pytest.mark.parametrize("path,kind", [
    ("/api/analyze", "heavy"),
    ("/api/heroes/12", "heavy"),
    ("/api/heroes/12/", "heavy"),
    ("/api/heroes", "light"),
    ("/api/match/55", "heavy"),
    ("/api/deathmap/yours", "heavy"),
    ("/api/deathmap/rank", "heavy"),
    ("/api/compare/22202", "heavy"),
    ("/api/search/players", "search"),
    ("/api/auth/steam/start", "search"),
    ("/api/pool/22202", "heavy"),
    ("/api/favorites", "light"),
    ("/api/overlay", "light"),
    ("/api/health", None),
    ("/", None),
    ("/overlay", None),
    ("/static/app.js", None),
    ("/auth/steam/callback", None),
])
def test_every_path_draws_from_the_right_bucket(path, kind):
    assert ratelimit.classify(path) == kind


def test_the_limits_default_to_off_locally_and_on_in_public_mode(monkeypatch):
    assert ratelimit.limits() == {"heavy": 0, "search": 0, "light": 0}
    monkeypatch.setenv("LODESTAR_MODE", "public")
    assert ratelimit.limits() == {"heavy": 20, "search": 20, "light": 120}
    assert ratelimit.burst_of(20) == 8
    monkeypatch.setenv("LODESTAR_RATE_HEAVY", "0")
    monkeypatch.setenv("LODESTAR_RATE_LIGHT", "junk")
    assert ratelimit.limits() == {"heavy": 0, "search": 20, "light": 120}


def test_a_visitor_gets_a_burst_then_a_steady_trickle():
    now = [100.0]
    rate = ratelimit.RateLimiter(clock=lambda: now[0])
    allowed = sum(rate.check("heavy", "1.2.3.4", 20) is None for _ in range(20))
    assert allowed == 8  # the burst
    wait = rate.check("heavy", "1.2.3.4", 20)
    assert wait == 3  # one token every three seconds
    now[0] += 3
    assert rate.check("heavy", "1.2.3.4", 20) is None
    assert rate.check("heavy", "1.2.3.4", 20) is not None
    assert rate.check("heavy", "5.6.7.8", 20) is None  # somebody else is unaffected
    assert rate.check("search", "1.2.3.4", 20) is None  # and so is another kind of request
    assert rate.check("heavy", "1.2.3.4", 0) is None  # 0 switches it off


def test_the_table_of_visitors_cannot_grow_without_limit():
    now = [0.0]
    rate = ratelimit.RateLimiter(max_buckets=100, clock=lambda: now[0])
    for i in range(1000):
        rate.check("light", f"10.0.{i // 250}.{i % 250}", 120)
        now[0] += 0.001
    assert len(rate) <= 100
    now[0] += 3600  # everyone has gone quiet: idle visitors are forgotten too
    rate.check("light", "9.9.9.9", 120)
    assert len(rate) == 1


def test_the_forwarded_header_counts_only_from_a_listed_proxy():
    spoof = "6.6.6.6, 1.2.3.4"
    assert ratelimit.client_ip("203.0.113.9", spoof, "") == "203.0.113.9"  # no proxies listed: ignored
    assert ratelimit.client_ip("203.0.113.9", spoof, "10.0.0.0/8") == "203.0.113.9"  # not from the proxy: ignored
    assert ratelimit.client_ip("10.0.0.2", "1.2.3.4", "10.0.0.0/8") == "1.2.3.4"
    assert ratelimit.client_ip("10.0.0.2", spoof, "10.0.0.0/8") == "1.2.3.4"  # the visitor's own "6.6.6.6" is not believed
    assert ratelimit.client_ip("10.0.0.2", "1.2.3.4, 10.0.0.3", "10.0.0.0/8") == "1.2.3.4"  # a second proxy hop
    assert ratelimit.client_ip("10.0.0.2", "not an address", "10.0.0.0/8") == "10.0.0.2"
    assert ratelimit.client_ip("10.0.0.2", None, "10.0.0.0/8") == "10.0.0.2"
    assert ratelimit.client_ip("10.0.0.2", "::1", "bad, 10.0.0.0/8") == "::1"
    assert ratelimit.client_ip(None, None, "") == "unknown"


def test_the_middleware_turns_a_greedy_visitor_away_with_a_wait_time(client, monkeypatch):
    monkeypatch.setenv("LODESTAR_MODE", "public")
    monkeypatch.setenv("LODESTAR_RATE_HEAVY", "5")  # a burst of 2
    use(FakeSource())
    codes = [client.get("/api/analyze", params={"player": "22202"}).status_code for _ in range(4)]
    assert codes == [200, 200, 429, 429]
    refused = client.get("/api/analyze", params={"player": "22202"})
    assert int(refused.headers["Retry-After"]) >= 1
    assert "Wait" in refused.json()["detail"] and "seconds" in refused.json()["detail"]
    assert client.get("/api/health").status_code == 200  # never limited
    assert client.get("/").status_code == 200
    assert client.get("/api/favorites").status_code == 200  # a different bucket


def test_nothing_is_limited_on_a_personal_computer(client):
    use(FakeSource())
    assert all(client.get("/api/analyze", params={"player": "22202"}).status_code == 200 for _ in range(15))


def test_a_forged_forwarded_header_does_not_buy_a_fresh_allowance(client, monkeypatch):
    monkeypatch.setenv("LODESTAR_MODE", "public")
    monkeypatch.setenv("LODESTAR_RATE_HEAVY", "5")
    use(FakeSource())
    codes = [client.get("/api/analyze", params={"player": "22202"}, headers={"X-Forwarded-For": f"9.9.9.{i}"}).status_code
             for i in range(4)]
    assert codes == [200, 200, 429, 429]


def test_a_listed_proxy_lets_two_visitors_have_their_own_allowance(monkeypatch):
    monkeypatch.setenv("LODESTAR_MODE", "public")
    monkeypatch.setenv("LODESTAR_RATE_HEAVY", "5")
    monkeypatch.setenv("LODESTAR_TRUSTED_PROXIES", "10.0.0.0/8")
    behind_proxy = TestClient(app, client=("10.0.0.2", 5000))
    use(FakeSource())
    try:
        def go(visitor: str) -> list[int]:
            return [behind_proxy.get("/api/analyze", params={"player": "22202"}, headers={"X-Forwarded-For": visitor}).status_code
                    for _ in range(3)]

        assert go("1.1.1.1") == [200, 200, 429]
        assert go("2.2.2.2") == [200, 200, 429]
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------- inputs that used to be able to break things


HUGE = ["99999999999999999999999999", str(2**63), str(2**32), "0", "-5"]


@pytest.mark.parametrize("bad", HUGE)
def test_an_impossible_account_id_is_refused_everywhere_not_a_server_error(client, bad):
    use(FakeSource())
    assert client.get(f"/api/tracking/{bad}").status_code == 422
    assert client.get("/api/match/1", params={"account_id": bad}).status_code == 422
    assert client.get("/api/deathmap/yours", params={"account_id": bad}).status_code == 422
    assert client.post("/api/focus", json={"account_id": int(bad), "metric": "deaths"}).status_code == 422
    assert client.delete(f"/api/focus/{bad}").status_code == 422


def test_the_largest_real_account_id_is_still_fine(client):
    use(FakeSource())
    assert client.get("/api/tracking/4294967295").status_code == 200


@pytest.mark.parametrize("bad", ["99999999999999999999999999", "0", str(2**40)])
def test_an_impossible_hero_id_is_refused(client, bad):
    use(FakeSource())
    assert client.get(f"/api/heroes/{bad}").status_code == 422


def test_search_text_loses_control_characters_before_it_goes_upstream(client):
    src = use(FakeSource(search_rows=[]))
    assert client.get("/api/search/players", params={"q": "Mi\x00r\x07a   Lee"}).status_code == 200
    assert src.search_calls[0]["query"] == "Mira Lee"


def test_a_short_search_is_refused_with_a_clear_message_and_never_reaches_the_api(client):
    src = use(FakeSource())
    reply = client.get("/api/search/players", params={"q": "Mi"})
    assert reply.status_code == 422 and "at least 3 characters" in reply.json()["detail"]
    assert src.search_calls == []
    assert client.get("/api/search/players", params={"q": "123456"}).status_code == 200  # an id is not a name


def test_the_name_search_asks_for_a_sensible_number_of_rows():
    async def run() -> str:
        seen: list[httpx.Request] = []
        source = SdkSource(http_client=httpx.AsyncClient(transport=_json_transport(seen)))
        await source.search_players("Mira", limit=100_000, include_inactive=False)
        await source.aclose()
        return seen[0].url.params["limit"]

    assert asyncio.run(run()) == str(MAX_SEARCH_LIMIT)


# ---------------------------------------------------------------------- how many calls one visit costs


class Recorder:
    """Wraps a source and notes every call. Two calls with the same name and arguments are the same question to the API cache."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.calls: list[tuple[str, str]] = []

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._inner, name)
        if name.startswith("_") or name == "aclose" or not callable(attr):
            return attr

        async def call(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, json.dumps([args, kwargs], sort_keys=True, default=str)))
            return await attr(*args, **kwargs)

        return call

    def new_questions_since(self, mark: int) -> int:
        """How many calls since ``mark`` asked something the API cache had not seen before this point."""
        seen = set(self.calls[:mark])
        return len({c for c in self.calls[mark:] if c not in seen})


def measure(client, monkeypatch) -> dict[str, int]:
    """Calls to the data source for one analysis and one hero page, then the same again a few seconds later."""
    rec = use(Recorder(FakeSource()))
    out: dict[str, int] = {}
    for label, url, params in (("analysis", "/api/analyze", {"player": "22202"}), ("hero page", f"/api/heroes/{HERO_A}", {})):
        clock(monkeypatch, T0)
        mark = len(rec.calls)
        assert client.get(url, params=params).status_code == 200
        out[f"{label}: calls the first time"] = len(rec.calls) - mark
        clock(monkeypatch, T0 + 4)
        mark = len(rec.calls)
        assert client.get(url, params=params).status_code == 200
        out[f"{label}: calls the second time"] = len(rec.calls) - mark
        out[f"{label}: of those, questions the cache had not seen"] = rec.new_questions_since(mark)
    return out


def test_looking_twice_in_a_row_asks_the_api_nothing_new(client, monkeypatch):
    numbers = measure(client, monkeypatch)
    assert numbers["analysis: of those, questions the cache had not seen"] == 0
    assert numbers["hero page: of those, questions the cache had not seen"] == 0
    assert numbers["analysis: calls the first time"] <= 8 and numbers["hero page: calls the first time"] <= 20
