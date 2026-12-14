"""Item timing and build habits: the arithmetic, the cut-offs, the two routes, and the page wiring."""

import asyncio
import re
from pathlib import Path

import pytest
from deadlock_sdk import DeadlockError
from fastapi.testclient import TestClient

from app import deps
from app import habits as h
from app.main import app, get_source
from tests.fixtures import FakeSource, game, make_match

ME = 22202
STATIC = Path(__file__).resolve().parent.parent / "app" / "static"

ITEMS_RAW = [
    {"id": 101, "name": "Extra Charge", "class_name": "upgrade_extra_charge", "item_tier": 2, "item_slot_type": "spirit", "cost": 1250},
    {"id": 102, "name": "Fleetfoot", "class_name": "upgrade_fleetfoot", "item_tier": 3, "item_slot_type": "vitality", "cost": 800},
    {"id": 103, "name": "Basic Magazine", "class_name": "upgrade_basic_mag", "item_tier": 1, "item_slot_type": "weapon", "cost": 500},
    {"id": 104, "name": "Mystery", "class_name": "upgrade_mystery", "item_tier": 1, "item_slot_type": "weapon"},  # no cost listed
    {"id": 105, "name": "No Category", "class_name": "upgrade_nocat", "item_tier": 1, "cost": 300},  # no item_slot_type
]
FACTS = h.item_facts(ITEMS_RAW)


def buy(item_id, t, sold=None):
    f = FACTS[item_id]
    return {"item_id": item_id, "name": f["name"], "icon": None, "tier": f["tier"], "slot": f["slot"], "t": t, "sold_t": sold}


def reading(*points):
    """Your souls readings as the match page gives them: (second, net worth) pairs."""
    return {"times": [p[0] for p in points], "you": [p[1] for p in points]}


# --------------------------------------------------------------------------- souls held at a death


def test_unspent_souls_are_net_worth_less_what_you_owned():
    souls = reading((540, 3000))
    assert h.unspent_souls_at(600, souls, [buy(103, 100), buy(101, 300)], FACTS) == (3000 - 500 - 1250, None)


def test_an_item_you_sold_before_the_death_is_not_counted_as_owned():
    souls = reading((540, 3000))
    assert h.unspent_souls_at(600, souls, [buy(101, 100, sold=300)], FACTS) == (3000, None)
    assert h.unspent_souls_at(600, souls, [buy(101, 100, sold=700)], FACTS) == (3000 - 1250, None)  # sold after: still owned
    assert h.unspent_souls_at(600, souls, [buy(101, 100, sold=600)], FACTS) == (3000, None)  # sold in the death second


def test_a_purchase_in_the_very_second_of_the_death_counts_as_bought():
    souls = reading((600, 3000))
    assert h.unspent_souls_at(600, souls, [buy(101, 600)], FACTS) == (3000 - 1250, None)
    assert h.unspent_souls_at(600, souls, [buy(101, 601)], FACTS) == (3000, None)  # one second later: not yet


def test_a_purchase_between_the_reading_and_the_death_is_taken_off_so_the_answer_is_a_floor():
    assert h.unspent_souls_at(600, reading((540, 3000)), [buy(103, 580)], FACTS) == (2500, None)


def test_the_latest_reading_at_or_before_the_death_is_used_and_later_ones_are_ignored():
    souls = reading((0, 0), (500, 1000), (600, 2000), (660, 9999))
    assert h.unspent_souls_at(600, souls, [], FACTS)[0] == 2000
    assert h.unspent_souls_at(599, souls, [], FACTS)[0] == 1000


def test_the_answer_is_never_negative():
    assert h.unspent_souls_at(600, reading((600, 100)), [buy(101, 10)], FACTS) == (0, None)


@pytest.mark.parametrize(
    "death, souls, bought, why",
    [
        (50, reading((60, 500)), [], "no_reading"),  # the first reading is after the death
        (600, None, [], "no_reading"),
        (600, {"times": "x", "you": 3}, [], "no_reading"),
        (600 + h.MAX_SNAPSHOT_AGE_S + 1, reading((600, 3000)), [], "stale_reading"),
        (600, reading((600, 3000)), [buy(104, 10)], "unknown_cost"),
    ],
)
def test_a_death_that_cannot_be_measured_says_why_instead_of_guessing(death, souls, bought, why):
    assert h.unspent_souls_at(death, souls, bought, FACTS) == (None, why)


def test_a_reading_exactly_at_the_age_limit_is_still_used():
    assert h.unspent_souls_at(600 + h.MAX_SNAPSHOT_AGE_S, reading((600, 3000)), [], FACTS)[0] == 3000


def test_junk_in_the_souls_readings_is_skipped():
    souls = {"times": [500, "x", None, 600], "you": [1000, 5, 7, True]}  # a bool is not a net worth
    assert h.unspent_souls_at(600, souls, [], FACTS)[0] == 1000


# --------------------------------------------------------------------------- the items list


def test_item_facts_carry_the_cost_and_the_category():
    assert FACTS[101]["cost"] == 1250 and FACTS[101]["slot"] == "spirit" and FACTS[102]["slot"] == "vitality"
    assert FACTS[104]["cost"] is None and FACTS[105]["slot"] is None


def test_item_facts_skip_rows_that_are_not_items_and_bad_costs():
    facts = h.item_facts([None, "x", {"name": "no id"}, {"id": 7, "name": "A", "cost": "100"}, {"id": 8, "name": "B", "cost": -5}, {"id": True}])
    assert set(facts) == {7, 8} and facts[7]["cost"] is None and facts[8]["cost"] is None


# --------------------------------------------------------------------------- one match, boiled down


def detail(**over):
    d = {
        "match_id": 7, "won": True, "duration_s": 2100, "left_early_at": None,
        "souls": reading((0, 0), (600, 3000), (1200, 9000)), "deaths": [610, 1210],
        "items": [buy(103, 100), buy(101, 300)], "items_unnamed": 0,
    }
    d.update(over)
    return d


def test_match_facts_measure_each_death_and_note_the_vitality_item():
    f = h.match_facts(detail(items=[buy(103, 100), buy(102, 400), buy(101, 500, sold=900)]), FACTS)
    assert f["deaths"] == [{"t": 610, "unspent": 3000 - 500 - 800 - 1250, "why": None}, {"t": 1210, "unspent": 9000 - 500 - 800, "why": None}]
    assert f["first_vitality_s"] == 400 and f["kept_vitality"] == 1 and f["kept_items"] == 2
    assert f["purchases_known"] and f["slots_known"] and f["deaths_known"]


def test_unreadable_purchases_leave_the_deaths_unmeasured():
    f = h.match_facts(detail(items_unnamed=2), FACTS)
    assert [d["why"] for d in f["deaths"]] == ["purchases_unreadable"] * 2 and not f["purchases_known"]
    f = h.match_facts(detail(items=[]), FACTS)
    assert not f["purchases_known"] and not f["has_items"]


def test_a_full_item_list_may_have_been_cut_short_so_it_is_not_trusted():
    from app.matchdetail import MAX_ITEMS

    f = h.match_facts(detail(items=[buy(103, t) for t in range(MAX_ITEMS)]), FACTS)
    assert not f["purchases_known"]


def test_deaths_the_api_did_not_report_are_not_the_same_as_no_deaths():
    assert h.match_facts(detail(deaths=None), FACTS)["deaths_known"] is False
    f = h.match_facts(detail(deaths=[]), FACTS)
    assert f["deaths_known"] is True and f["deaths"] == []


# --------------------------------------------------------------------------- the cut-offs


@pytest.mark.parametrize(
    "measured, hits, status, needed",
    [
        (0, 0, "unavailable", 3),
        (4, 4, "not_enough", 3),  # four games is not enough however often it happened
        (5, 2, "clear", 3),  # one short of three
        (5, 3, "found", 3),
        (12, 3, "found", 3),  # 25% of 12 is exactly 3
        (13, 3, "clear", 4),  # 25% of 13 rounds up to 4, so three is not enough
        (13, 4, "found", 4),
        (20, 5, "found", 5),
    ],
)
def test_a_habit_needs_enough_games_checked_and_enough_of_them(measured, hits, status, needed):
    assert h._verdict(measured, hits) == (status, needed)


def hoard_fact(worst, match_id=1):
    return {"match_id": match_id, "deaths_known": True, "deaths": [{"t": 600, "unspent": worst, "why": None}]}


def test_the_hoarding_line_sits_exactly_at_the_threshold():
    assert h._hoarding(hoard_fact(h.HOARD_SOULS - 1)) == (False, h.HOARD_SOULS - 1)
    assert h._hoarding(hoard_fact(h.HOARD_SOULS)) == (True, h.HOARD_SOULS)


def test_a_game_with_no_measurable_death_says_nothing_about_hoarding():
    assert h._hoarding({"deaths_known": True, "deaths": []}) is None
    assert h._hoarding({"deaths_known": True, "deaths": [{"t": 1, "unspent": None, "why": "unknown_cost"}]}) is None
    assert h._hoarding({"deaths_known": False, "deaths": []}) is None


def test_the_worst_death_of_the_game_is_the_one_that_counts():
    f = {"deaths_known": True, "deaths": [{"t": 1, "unspent": 200, "why": None}, {"t": 2, "unspent": 2600, "why": None}, {"t": 3, "unspent": None, "why": "stale_reading"}]}
    assert h._hoarding(f) == (True, 2600)


def defence_fact(**over):
    f = {"duration_s": 2100, "left_early_at": None, "first_vitality_s": None, "purchases_known": True, "slots_known": True}
    f.update(over)
    return f


def test_a_vitality_item_exactly_at_the_minute_counts_and_one_second_later_does_not():
    limit = h.DEFENCE_BY_MINUTE * 60
    assert h._late_defence(defence_fact(first_vitality_s=limit)) == (False, limit)
    assert h._late_defence(defence_fact(first_vitality_s=limit + 1))[0] is True
    assert h._late_defence(defence_fact(first_vitality_s=None))[0] is True


def test_short_games_and_early_leavers_are_not_judged_on_defence():
    limit = h.DEFENCE_BY_MINUTE * 60
    assert h._late_defence(defence_fact(duration_s=limit - 1)) is None
    assert h._late_defence(defence_fact(left_early_at=limit - 1)) is None
    assert h._late_defence(defence_fact(duration_s=None)) is None
    assert h._late_defence(defence_fact(duration_s=limit))[0] is True


def test_missing_categories_mean_defence_cannot_be_judged_rather_than_guessed():
    assert h._late_defence(defence_fact(slots_known=False)) is None
    assert h._late_defence(defence_fact(purchases_known=False)) is None
    assert h._late_defence(defence_fact(slots_known=False, first_vitality_s=300)) == (False, 300)  # but proof of one is proof


def test_an_item_with_no_category_blocks_the_defence_checks_end_to_end():
    f = h.match_facts(detail(items=[buy(103, 100), buy(105, 200)]), FACTS)  # 105 has no item_slot_type
    assert f["slots_known"] is False
    assert h._late_defence(f) is None and h._all_damage(f) is None
    assert h._hoarding(f) is not None  # souls do not need categories


def test_all_damage_needs_a_real_build_with_nothing_vitality_kept():
    base = {"has_items": True, "purchases_known": True, "slots_known": True, "kept_items": h.MIN_KEPT_ITEMS, "kept_vitality": 0}
    assert h._all_damage(base)[0] is True
    assert h._all_damage({**base, "kept_items": h.MIN_KEPT_ITEMS - 1}) is None
    assert h._all_damage({**base, "kept_vitality": 1})[0] is False
    assert h._all_damage({**base, "kept_items": 2, "kept_vitality": 1})[0] is False
    assert h._all_damage({**base, "purchases_known": False}) is None


def test_a_vitality_item_you_sold_does_not_count_towards_the_final_build():
    f = h.match_facts(detail(items=[buy(102, 100, sold=900)] + [buy(103, 200 + i) for i in range(h.MIN_KEPT_ITEMS)]), FACTS)
    assert f["kept_vitality"] == 0 and f["first_vitality_s"] == 100
    assert h._all_damage(f)[0] is True and h._late_defence(f) == (False, 100)


# --------------------------------------------------------------------------- the audit as a whole


def facts_set(n, hoarders, **over):
    out = []
    for i in range(n):
        f = h.match_facts(detail(match_id=100 + i, deaths=[610], items=[buy(102, 200), buy(103, 300)],
                                 souls=reading((600, 3000 if i < hoarders else 900))), FACTS)
        f.update(over)
        out.append(f)
    return out


def test_audit_names_a_habit_only_when_it_clears_the_bar():
    body = h.audit(facts_set(10, hoarders=3), requested=12, unreadable=2)
    hoard = body["habits"][0]
    assert hoard["status"] == "found" and (hoard["games"], hoard["of"], hoard["needed"]) == (3, 10, 3)
    assert "3 of 10" in hoard["summary"] and "1,500" in hoard["summary"] and hoard["reason"]
    assert hoard["match_ids"] == [100, 101, 102]
    assert body["found"] == 1 and body["analysed"] == 10 and body["unreadable"] == 2 and body["requested"] == 12
    assert body["summary"] == "1 habit stands out across your last 10 games."


def test_audit_says_nothing_stands_out_when_it_does_not():
    body = h.audit(facts_set(10, hoarders=2))
    assert body["habits"][0]["status"] == "clear" and body["found"] == 0
    assert body["summary"] == "Nothing stands out across your last 10 games."
    assert "2 of 10" in body["habits"][0]["summary"] and body["habits"][0]["reason"] is None


def test_audit_with_too_few_games_gives_the_count_not_a_guess():
    body = h.audit(facts_set(4, hoarders=4), requested=12, unreadable=8)
    assert body["enough"] is False and body["found"] == 0
    assert body["habits"][0]["status"] == "not_enough" and "4 of your last 12" in body["habits"][0]["summary"]
    assert "Only 4 of your last 12 games could be read" in body["summary"]


def test_audit_reports_unavailable_when_no_game_can_be_checked():
    body = h.audit([{**f, "slots_known": False, "first_vitality_s": None, "kept_vitality": 0} for f in facts_set(8, hoarders=0)])
    by = {x["key"]: x for x in body["habits"]}
    assert by["late_defence"]["status"] == "unavailable" and "does not say which items are Vitality" in by["late_defence"]["summary"]
    assert by["all_damage"]["status"] == "unavailable"


def test_audit_of_nothing_is_well_formed():
    body = h.audit([], requested=0)
    assert body["analysed"] == 0 and body["enough"] is False and [x["status"] for x in body["habits"]] == ["unavailable"] * 3


def test_all_three_habits_can_be_found_together_and_carry_their_working():
    facts = [h.match_facts(detail(match_id=i, deaths=[610], items=[buy(103, 100 + j) for j in range(7)],
                                  souls=reading((600, 6000))), FACTS) for i in range(6)]
    body = h.audit(facts)
    assert [x["status"] for x in body["habits"]] == ["found"] * 3
    for habit in body["habits"]:
        assert habit["how"] and habit["reason"] and habit["icon"] in {"gem", "shield", "crosshair"}
    assert body["thresholds"]["hoard_souls"] == h.HOARD_SOULS and body["thresholds"]["defence_by_minute"] == 12


# --------------------------------------------------------------------------- typical buy times


def test_item_stats_parsing_skips_junk_and_keeps_the_biggest_sample():
    rows = [
        {"item_id": 101, "matches": 500, "players": 400, "wins": 260, "losses": 240, "avg_buy_time_s": 700.5},
        {"item_id": 101, "matches": 900, "avg_buy_time_s": 650},  # the same item again: the larger sample wins
        {"item_id": 101, "matches": 100, "avg_buy_time_s": 1},
        {"item_id": "x", "matches": 5, "avg_buy_time_s": 1},
        {"item_id": 102, "matches": 0, "avg_buy_time_s": 1},
        {"item_id": 103, "matches": 50, "avg_buy_time_s": None},
        {"item_id": 104, "matches": 50, "avg_buy_time_s": "600"},
        {"item_id": 105, "matches": 50, "avg_buy_time_s": float("nan")},
        {"item_id": 106, "matches": 50, "avg_buy_time_s": -3},
        {"item_id": 107, "matches": True, "avg_buy_time_s": 5},
        "junk", None, 7,
    ]
    got = h.parse_item_stats(rows)
    assert set(got) == {101} and got[101]["matches"] == 900 and got[101]["avg_s"] == 650.0
    assert h.parse_item_stats(None) == {} and h.parse_item_stats({"a": 1}) == {}


def test_a_row_with_odd_extra_fields_still_parses():
    got = h.parse_item_stats([{"item_id": 5, "matches": 10, "avg_buy_time_s": 30, "wins": "many", "players": None}])
    assert got[5] == {"matches": 10, "players": None, "wins": None, "losses": None, "avg_s": 30.0}


def test_build_check_puts_the_biggest_late_gap_first_and_no_data_last():
    bought = [buy(103, 100), buy(101, 840), buy(102, 400), buy(104, 50)]
    stats = {103: {"matches": 900, "avg_s": 90.0}, 101: {"matches": 800, "avg_s": 710.0}, 102: {"matches": 800, "avg_s": 700.0}, 104: {"matches": 12, "avg_s": 40.0}}
    out = h.build_check(bought, stats)
    names = [r["name"] for r in out["items"]]
    assert names == ["Extra Charge", "Basic Magazine", "Fleetfoot", "Mystery"]  # +130s, +10s, -300s, then no data
    first = out["items"][0]
    assert (first["bought_s"], first["typical_s"], first["gap_s"], first["verdict"]) == (840, 710, 130, "late")
    assert [r["verdict"] for r in out["items"]] == ["late", "on_pace", "early", "no_data"]
    assert out["items"][3]["matches"] == 12 and out["items"][3]["gap_s"] is None
    assert out["counts"] == {"late": 1, "early": 1, "on_pace": 1, "no_data": 1} and out["compared"] == 3
    assert "1 of 3 items" in out["summary"] and "Extra Charge" in out["summary"] and "2 min 10 s" in out["summary"]


def test_the_late_and_early_lines_sit_exactly_at_the_gap_limit():
    stats = {i: {"matches": 500, "avg_s": 1000.0} for i in (101, 102, 103, 104)}
    L = h.LATE_GAP_S
    out = h.build_check([buy(101, 1000 + L), buy(102, 1000 + L - 1), buy(103, 1000 - L), buy(104, 1000 - L + 1)], stats)
    verdict = {r["item_id"]: r["verdict"] for r in out["items"]}
    assert verdict == {101: "late", 102: "on_pace", 103: "early", 104: "on_pace"}


def test_an_item_needs_enough_matches_at_your_rank_before_its_time_is_shown():
    stats = {101: {"matches": h.MIN_ITEM_MATCHES - 1, "avg_s": 100.0}, 102: {"matches": h.MIN_ITEM_MATCHES, "avg_s": 100.0}}
    out = h.build_check([buy(101, 500), buy(102, 500)], stats)
    by = {r["item_id"]: r for r in out["items"]}
    assert by[101]["verdict"] == "no_data" and by[101]["typical_s"] is None and by[101]["matches"] == h.MIN_ITEM_MATCHES - 1
    assert by[102]["verdict"] == "late"


def test_only_the_first_purchase_of_an_item_is_compared():
    out = h.build_check([buy(101, 900), buy(101, 300)], {101: {"matches": 500, "avg_s": 300.0}})
    assert len(out["items"]) == 1 and out["items"][0]["bought_s"] == 300 and out["items"][0]["verdict"] == "on_pace"


def test_build_check_with_nothing_to_compare_says_so():
    assert h.build_check([], {})["summary"] == "No purchases to compare."
    assert "enough matches" in h.build_check([buy(101, 5)], {})["summary"]
    ok = h.build_check([buy(101, 300)], {101: {"matches": 500, "avg_s": 300.0}})
    assert ok["summary"].startswith("None of your 1 compared items")


def test_build_check_ignores_rows_that_are_not_purchases():
    out = h.build_check([{"item_id": "x", "t": 5}, {"item_id": 101}, None, "z", buy(101, 10)], {})
    assert [r["item_id"] for r in out["items"]] == [101]


# --------------------------------------------------------------------------- routes


def match(match_id, *, deaths=(610,), items=((103, 100, 0),), worth=3000, my_team=0, winner=0):
    """A match record where you hold ``worth`` net worth from minute 9 on (so deaths after that find a reading)."""
    raw = make_match(match_id, ME, my_team=my_team, winner=winner, my_deaths=deaths, my_items=items, snapshot_every=60)
    me = next(p for p in raw["match_info"]["players"] if p["account_id"] == ME)
    me["stats"] = [{"time_stamp_s": t, "net_worth": min(25 * t, worth)} for t in range(0, 2101, 60)]
    return raw


class Source(FakeSource):
    """FakeSource with item-stats, counting calls and how many match reads overlapped."""

    def __init__(self, *, stats=None, stats_error=None, delay=0.0, fail=(), **kw):
        kw.setdefault("items_raw", ITEMS_RAW)
        super().__init__(**kw)
        self._stats = stats if stats is not None else []
        self._stats_error = stats_error
        self._delay = delay
        self._fail = set(fail)
        self.stat_calls: list[dict] = []
        self.active = 0
        self.peak = 0

    async def item_stats(self, **kwargs):
        self.stat_calls.append(kwargs)
        if self._stats_error:
            raise self._stats_error
        return self._stats

    async def match_metadata(self, match_id):
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            if self._delay:
                await asyncio.sleep(self._delay)
            if match_id in self._fail:
                self.match_calls.append(match_id)
                raise DeadlockError("boom", code="QUERY_TIMEOUT", status=504)
            return await super().match_metadata(match_id)
        finally:
            self.active -= 1


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def use(source):
    app.dependency_overrides[get_source] = lambda: source
    return source


def save(n, **over):
    deps.get_store().save_games(ME, [game(i, **over) for i in range(n)])


def matches_for(n, **kw):
    return {1000 + i: match(1000 + i, **kw) for i in range(n)}


# ---- the build check route


STATS = [
    {"item_id": 103, "matches": 900, "players": 800, "wins": 480, "losses": 420, "avg_buy_time_s": 60.0},
    {"item_id": 101, "matches": 700, "players": 600, "wins": 350, "losses": 350, "avg_buy_time_s": 200.0},
]


def test_build_check_route_compares_your_buys_with_the_typical_time_at_your_rank(client):
    src = use(Source(stats=STATS, matches={5000: match(5000, items=((103, 100, 0), (101, 320, 0), (102, 700, 0)))}))
    body = client.get("/api/buildcheck/5000", params={"account_id": ME}).json()
    assert body["available"] is True and body["bracket"] == "Oracle"
    by = {r["item_id"]: r for r in body["items"]}
    assert (by[103]["gap_s"], by[103]["verdict"]) == (40, "on_pace")
    assert (by[101]["typical_s"], by[101]["gap_s"], by[101]["verdict"]) == (200, 120, "late")
    assert by[102]["verdict"] == "no_data"
    assert [r["item_id"] for r in body["items"]] == [101, 103, 102]
    assert "wins and losses together" in body["compared_with"] and any("mixes winners and losers" in n for n in body["notes"])
    assert body["late_s"] == 90 and body["min_matches"] == 200
    assert src.match_calls == [5000]


def test_build_check_only_passes_on_web_image_links(client):
    items = [{**r, "image": "javascript:alert(1)"} if r["id"] == 101 else {**r, "image": "https://assets.example/x.png"} for r in ITEMS_RAW]
    use(Source(stats=STATS, matches={5000: match(5000, items=((101, 100, 0), (103, 200, 0)))}, items_raw=items))
    got = {r["item_id"]: r["icon"] for r in client.get("/api/buildcheck/5000", params={"account_id": ME}).json()["items"]}
    assert got[101] is None and got[103] == "https://assets.example/x.png"


def test_build_check_asks_for_your_rank_and_matches_of_a_similar_length(client):
    src = use(Source(stats=STATS, matches={5000: match(5000)}))
    client.get("/api/buildcheck/5000", params={"account_id": ME})
    (call,) = src.stat_calls
    assert (call["min_badge"], call["max_badge"]) == (80, 89)  # the fake player is badge 83: tier 8
    assert call["min_duration_s"] <= 2100 <= call["max_duration_s"] and call["max_duration_s"] - call["min_duration_s"] == 900
    assert call["min_matches"] == h.MIN_ITEM_MATCHES and call["since_unix"] % 3600 == 0  # the same question all hour


def test_build_check_uses_the_saved_match_page_copy_without_another_record_read(client):
    src = use(Source(stats=STATS))
    saved = {"match_id": 5000, "duration_s": 2100, "souls": None, "deaths": [], "items": [buy(103, 100), buy(101, 320)], "items_unnamed": 0}
    deps.get_store().cache_put("match", 5000, saved, ME)
    body = client.get("/api/buildcheck/5000", params={"account_id": ME}).json()
    assert body["available"] and len(body["items"]) == 2 and src.match_calls == []


@pytest.mark.parametrize(
    "kwargs, reason",
    [
        ({"rank": {"badge": 0}}, "no_rank"),
        ({"rank_error": DeadlockError("x", code="NOT_FOUND", status=404)}, "no_rank"),
        ({"stats_error": DeadlockError("x", code="RATE_LIMITED", status=429)}, "api_error"),
    ],
)
def test_build_check_explains_why_it_cannot_compare(client, kwargs, reason):
    use(Source(stats=STATS, matches={5000: match(5000)}, **kwargs))
    r = client.get("/api/buildcheck/5000", params={"account_id": ME})
    assert r.status_code == 200 and r.json()["available"] is False and r.json()["reason"] == reason and r.json()["message"]


def test_build_check_with_no_purchases_in_the_record(client):
    raw = make_match(5000, ME, items=False)
    use(Source(stats=STATS, matches={5000: raw}))
    body = client.get("/api/buildcheck/5000", params={"account_id": ME}).json()
    assert body["available"] is False and body["reason"] == "no_items" and "did not include" in body["message"]


def test_build_check_when_item_names_are_unknown(client):
    use(Source(stats=STATS, matches={5000: match(5000)}, items_raw=[]))
    body = client.get("/api/buildcheck/5000", params={"account_id": ME}).json()
    assert body["available"] is False and "could not be matched" in body["message"]


def test_build_check_unknown_match_player_and_bounds(client):
    use(Source(stats=STATS, matches={5000: match(5000)}))
    assert client.get("/api/buildcheck/777", params={"account_id": ME}).status_code == 404
    assert client.get("/api/buildcheck/5000", params={"account_id": 31337}).status_code == 404  # not in that match
    assert client.get("/api/buildcheck/5000").status_code == 422
    assert client.get("/api/buildcheck/0", params={"account_id": ME}).status_code == 422
    assert client.get("/api/buildcheck/5000", params={"account_id": 0}).status_code == 422
    assert client.get("/api/buildcheck/5000", params={"account_id": 2**40}).status_code == 422
    assert client.get(f"/api/buildcheck/{2**60}", params={"account_id": ME}).status_code == 422


def test_build_check_maps_a_failing_record_read_to_a_plain_error(client):
    use(Source(stats=STATS, match_error=DeadlockError("x", code="RATE_LIMITED", status=429)))
    assert client.get("/api/buildcheck/5000", params={"account_id": ME}).status_code == 429


# ---- the habits route


def test_audit_route_reads_saved_games_and_finds_a_habit(client):
    save(8)
    src = use(Source(matches=matches_for(8, worth=3000)))
    body = client.get(f"/api/habits/{ME}").json()
    assert body["requested"] == 8 and body["analysed"] == 8 and body["unreadable"] == 0 and body["enough"]
    hoard = body["habits"][0]
    assert hoard["status"] == "found" and (hoard["games"], hoard["of"]) == (8, 8)
    assert sorted(src.match_calls) == [1000 + i for i in range(8)]


def test_audit_route_looks_at_no_more_than_twelve_games(client):
    save(20)
    src = use(Source(matches=matches_for(20)))
    body = client.get(f"/api/habits/{ME}").json()
    assert body["requested"] == h.MAX_MATCHES == 12 and len(src.match_calls) == 12
    assert sorted(src.match_calls) == [1000 + i for i in range(12)]  # the newest twelve (game i is i hours ago)


def test_audit_route_never_reads_more_than_four_match_records_at_once(client):
    save(12)
    src = use(Source(matches=matches_for(12), delay=0.02))
    client.get(f"/api/habits/{ME}")
    assert len(src.match_calls) == 12 and 1 < src.peak <= h.FETCH_CONCURRENCY == 4


def test_audit_route_counts_matches_it_could_not_read_and_carries_on(client):
    save(8)
    use(Source(matches=matches_for(8), fail=(1002, 1003)))
    body = client.get(f"/api/habits/{ME}").json()
    assert (body["requested"], body["analysed"], body["unreadable"]) == (8, 6, 2)


def test_audit_route_skips_a_match_the_api_does_not_have(client):
    save(6)
    use(Source(matches={k: v for k, v in matches_for(6).items() if k != 1001}))
    body = client.get(f"/api/habits/{ME}").json()
    assert (body["analysed"], body["unreadable"]) == (5, 1)


def test_audit_route_remembers_what_it_read_so_asking_again_costs_nothing(client):
    save(6)
    src = use(Source(matches=matches_for(6)))
    first = client.get(f"/api/habits/{ME}").json()
    reads = len(src.match_calls)
    second = client.get(f"/api/habits/{ME}").json()
    assert reads == 6 and len(src.match_calls) == 6 and second == first


def test_audit_route_does_not_remember_a_record_that_has_no_souls_yet(client):
    save(5)
    raw = {k: match(k) for k in (1000 + i for i in range(5))}
    for rec in raw.values():
        for p in rec["match_info"]["players"]:
            p.pop("stats", None)
    src = use(Source(matches=raw))
    client.get(f"/api/habits/{ME}")
    client.get(f"/api/habits/{ME}")
    assert len(src.match_calls) == 10  # nothing was kept, so a record that fills in later is read again


def test_audit_route_reuses_the_match_page_copy(client):
    save(5)
    saved = {"match_id": 1000, "duration_s": 2100, "souls": reading((0, 0), (600, 3000)), "deaths": [610], "items": [buy(103, 100)], "items_unnamed": 0}
    deps.get_store().cache_put("match", 1000, saved, ME)
    src = use(Source(matches=matches_for(5)))
    client.get(f"/api/habits/{ME}")
    assert 1000 not in src.match_calls and len(src.match_calls) == 4


def test_audit_route_uses_the_api_history_when_nothing_is_saved_and_filters_it(client):
    hist = [game(i) for i in range(4)] + [game(10, match_mode=3), game(11, game_mode=4), game(12, abandoned_time_s=300)]
    src = use(Source(hist=hist, matches=matches_for(4)))
    body = client.get(f"/api/habits/{ME}").json()
    assert body["requested"] == 4 and sorted(src.match_calls) == [1000, 1001, 1002, 1003]
    assert deps.get_store().load_games(ME) == []  # reading the audit saves nothing


def test_audit_route_with_no_games_says_so(client):
    use(Source(hist=[]))
    body = client.get(f"/api/habits/{ME}").json()
    assert body["requested"] == 0 and body["message"] and body["enough"] is False


def test_audit_route_errors_and_bounds(client):
    use(Source(history_error=DeadlockError("x", code="FORBIDDEN", status=403)))
    assert client.get(f"/api/habits/{ME}").status_code == 403
    use(Source(items_error=DeadlockError("x", code="RATE_LIMITED", status=429)))
    save(3)
    assert client.get(f"/api/habits/{ME}").status_code == 429
    for bad in ("0", "abc", str(2**40), "-5"):
        assert client.get(f"/api/habits/{bad}").status_code == 422


def test_audit_survives_a_broken_database(client):
    class Broken:
        def __getattr__(self, name):
            def fail(*a, **k):
                import sqlite3

                raise sqlite3.OperationalError("disk I/O error")

            return fail

    deps._store = Broken()
    use(Source(hist=[game(i) for i in range(5)], matches=matches_for(5)))
    r = client.get(f"/api/habits/{ME}")
    assert r.status_code == 200 and r.json()["analysed"] == 5


# --------------------------------------------------------------------------- the page


def test_the_source_has_the_item_stats_method_in_both_places():
    src = (Path(__file__).resolve().parent.parent / "app" / "source.py").read_text()
    assert src.count("async def item_stats(") == 2 and "/v1/analytics/item-stats" in src and '"bucket": "no_bucket"' in src


def test_the_page_files_follow_the_rules():
    js = (STATIC / "features" / "habits.js").read_text()
    css = (STATIC / "features" / "habits.css").read_text()
    assert "innerHTML" not in js and "eval(" not in js and "document.write" not in js
    assert 'DLC.register("habits"' in js and 'DLC.hook("match"' in js
    assert "/api/habits/" in js and "/api/buildcheck/" in js and 'ctx.accountId' in js
    page = (STATIC / "index.html").read_text()
    assert 'id="coach-habits"' in page and "/static/features/habits.js" in page and "/static/features/habits.css" in page
    for needed in re.findall(r'\$\("#([\w-]+)"\)', js):
        assert f'id="{needed}"' in page
    assert re.search(r"@media[^{]*max-width", css) and css.index(".hb-") < css.index("@media")
    assert not re.search(r"text-transform:\s*uppercase", css)
