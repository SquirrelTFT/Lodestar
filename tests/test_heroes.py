import pytest

from app.heroes import (
    bracket_stats,
    builds,
    hero_catalog,
    hero_detail,
    hero_icon,
    item_index,
    matchups,
    popular_candidates,
    popular_items,
    proven_candidates,
    proven_gaps,
    wilson_lower_bound,
)
from tests.fixtures import (
    BUILD_CONTENT,
    BUILD_STATS_RAW,
    COUNTERS_RAW,
    HERO_A,
    HERO_ASSETS,
    HERO_B,
    HERO_NO_BASELINE,
    ITEMS_RAW,
    baseline_row,
    build_stat,
    raw_hero,
)

ITEMS = item_index(ITEMS_RAW)
HERO_INDEX = {h["id"]: {"name": h["name"], "icon": hero_icon(h)} for h in HERO_ASSETS}


# ---- list

def test_catalog_is_alphabetical_and_skips_disabled_heroes():
    cat = hero_catalog(HERO_ASSETS)
    assert [h["name"] for h in cat] == ["Abrams", "Haze", "Newcomer"]


def test_catalog_entries_carry_what_the_grid_needs():
    abrams = hero_catalog(HERO_ASSETS)[0]
    assert abrams["id"] == HERO_A
    assert abrams["type"] == "brawler"
    assert abrams["role"] == "Frontline bruiser"
    assert abrams["complexity"] == 2
    assert abrams["icon"] == "https://assets.example/abrams-small.png"  # face portrait beats the tall card


def test_unknown_hero_type_and_missing_art_become_none():
    newcomer = hero_catalog(HERO_ASSETS)[2]
    assert newcomer["type"] is None
    assert newcomer["icon"] == "https://assets.example/newcomer-small.png"
    bare = hero_catalog([raw_hero(9, "Bare", images={}, hero_type=None)])[0]
    assert bare["icon"] is None and bare["type"] is None


def test_webp_portrait_preferred_when_offered():
    hero = raw_hero(9, "Webp", images={"icon_image_small": "a.png", "icon_image_small_webp": "a.webp"})
    assert hero_icon(hero) == "a.webp"


# ---- wilson

def test_wilson_prefers_bigger_samples_at_the_same_rate():
    assert wilson_lower_bound(60, 100) > wilson_lower_bound(6, 10)
    assert wilson_lower_bound(4, 4) < wilson_lower_bound(600, 1000)
    assert wilson_lower_bound(0, 0) == 0.0


# ---- items

def test_item_index_picks_best_art_and_keeps_tier():
    assert ITEMS[102]["icon"] == "https://assets.example/i102.webp"
    assert ITEMS[101]["icon"] == "https://assets.example/i101.png"
    assert ITEMS[103]["icon"] is None
    assert ITEMS[102]["tier"] == 3


def test_popular_items_resolve_names_and_fall_back_to_class_names():
    stages = popular_items(HERO_ASSETS[0], ITEMS)
    assert stages["early"][0]["name"] == "Basic Magazine"  # sorted by pick rate
    assert stages["early"][1]["id"] == 101
    assert stages["mid"][0]["icon"] == "https://assets.example/i102.webp"
    late = stages["late"][0]
    assert late["name"] == "Mystery Relic" and late["icon"] is None
    assert late["pick_pct"] == 12.0 and late["win_pct"] == 61.0


def test_popular_item_percentages_accept_fractions():
    hero = raw_hero(9, "Frac", popular_items={"early_game": [{"item_id": 101, "class_name": "x", "pick_pct": 0.4, "winrate_pct": 0.55}], "mid_game": [], "late_game": []})
    early = popular_items(hero, ITEMS)["early"][0]
    assert (early["pick_pct"], early["win_pct"]) == (40.0, 55.0)


def test_no_popular_items_means_no_section():
    assert popular_items(raw_hero(9, "None"), ITEMS) is None
    assert popular_items(raw_hero(9, "Empty", popular_items={"early_game": [], "mid_game": [], "late_game": []}), ITEMS) is None


# ---- bracket stats

def rows(a=None, b=None):
    return [baseline_row(HERO_A, **(a or {})), baseline_row(HERO_B, **(b or {}))]


def test_bracket_stats_win_pick_and_kda():
    stats = bracket_stats(HERO_A, rows(a={"win_rate": 0.56, "kills": 9.0, "deaths": 5.0}, b={"win_rate": 0.44}))
    assert stats["win_rate"] == pytest.approx(0.56)
    assert stats["pick_rate"] == pytest.approx(0.5)
    assert stats["typical_pick_rate"] == pytest.approx(0.5)
    assert stats["kda"] == pytest.approx((9 + 10) / 5)
    assert stats["typical_kda"] == pytest.approx(((9 + 7) / 2 + 10) / ((5 + 6) / 2))
    assert stats["evidence"] == "strong"


def test_bracket_metrics_compare_with_the_average_hero_and_say_which_way():
    stats = bracket_stats(HERO_A, rows(a={"deaths": 8.0}, b={"deaths": 4.0}))
    deaths = next(m for m in stats["metrics"] if m["key"] == "deaths")
    assert deaths["diff_pct"] == pytest.approx(8 / 6 - 1, abs=1e-3)  # more deaths than the average hero
    assert deaths["delta_pct"] < 0  # which is "worse" in coach terms
    assert "tip" not in deaths
    assert {m["key"] for m in stats["metrics"]} == {"deaths", "net_worth", "last_hits", "accuracy", "kills", "assists", "denies"}


def test_too_few_matches_gives_no_stats():
    assert bracket_stats(HERO_A, [baseline_row(HERO_A, matches=10), baseline_row(HERO_B)]) is None
    assert bracket_stats(HERO_NO_BASELINE, rows()) is None
    assert bracket_stats(HERO_A, []) is None


def test_pick_rate_reflects_share_of_matches():
    stats = bracket_stats(HERO_A, [baseline_row(HERO_A, matches=3000), baseline_row(HERO_B, matches=1000)])
    assert stats["pick_rate"] == pytest.approx(0.75)


# ---- matchups

def test_matchups_split_into_strong_and_weak_and_ignore_tiny_samples():
    m = matchups(HERO_A, COUNTERS_RAW, HERO_INDEX)
    assert [e["hero_id"] for e in m["strong"]] == [HERO_B]
    assert m["strong"][0]["win_rate"] == pytest.approx(0.64)
    assert [e["hero_id"] for e in m["weak"]] == [HERO_NO_BASELINE]
    assert m["strong"][0]["icon"] == "https://assets.example/haze-small.png"
    assert all(e["hero_id"] != 7 for e in m["strong"] + m["weak"])


def test_matchups_none_without_rows():
    assert matchups(HERO_A, [], HERO_INDEX) is None
    assert matchups(404, COUNTERS_RAW, HERO_INDEX) is None


def test_matchups_rank_by_confidence_not_raw_rate():
    rows_ = [
        {"hero_id": 1, "enemy_hero_id": 2, "wins": 50, "matches_played": 60},   # 83% over a small sample
        {"hero_id": 1, "enemy_hero_id": 3, "wins": 1900, "matches_played": 2500},  # 76% over a big one
    ]
    strong = matchups(1, rows_, {})["strong"]
    assert [e["hero_id"] for e in strong] == [3, 2]


# ---- builds

def test_only_builds_with_a_real_record_qualify():
    ids = [c["build_id"] for c in proven_candidates(BUILD_STATS_RAW)]
    assert set(ids) == {5, 6}
    # 49% is under the floor, 800 games is too few, 3 players is one person grinding, 250 games is too few
    assert not {7, 9, 10, 11} & set(ids)


def test_a_build_sitting_exactly_on_the_floor_and_the_game_minimum_qualifies():
    assert [c["build_id"] for c in proven_candidates([build_stat(1, 500, 500, 20)])] == [1]
    assert proven_candidates([build_stat(1, 499, 501, 20)]) == []
    assert proven_candidates([build_stat(1, 500, 499, 20)]) == []  # 999 games


def test_candidates_rank_by_confidence_not_raw_win_rate():
    rows = [build_stat(1, 580, 420, 200), build_stat(2, 11200, 8800, 900)]  # 58% over 1,000 vs 56% over 20,000
    assert [c["build_id"] for c in proven_candidates(rows)] == [2, 1]


def test_candidates_survive_junk_rows():
    junk = [{"hero_build_id": "x"}, {"wins": 1}, None, {"hero_build_id": 1, "wins": 0, "losses": 0}, {"hero_build_id": 2, "wins": -5, "losses": 9}]
    assert proven_candidates(junk) == []
    assert proven_candidates(None) == []


def test_builds_show_only_what_can_be_drawn_and_say_what_was_left_out():
    out = builds(BUILD_STATS_RAW, BUILD_CONTENT, ITEMS)
    assert [b["name"] for b in out["proven"]] == ["Frontline"]
    b = out["proven"][0]
    assert b["win_rate"] == pytest.approx(0.54) and b["matches"] == 2400 and b["players"] == 310
    assert b["description"] == "Soak damage, then pop."
    assert b["favorites"] == 120
    assert [c["name"] for c in b["categories"]] == ["Early", "Late"]
    assert [i["id"] for i in b["categories"][0]["items"]] == [101, 103]
    assert out["hidden"] == 1  # build 6 passes on record but none of its items are known
    assert out["checked"] == 6  # every build with 100+ games, qualifying or not
    assert out["rule"] == {"min_matches": 1000, "min_win_rate": 0.5, "min_players": 20}


def test_builds_with_no_contents_are_hidden_not_invented():
    out = builds(BUILD_STATS_RAW, {}, ITEMS)
    assert out["proven"] == [] and out["hidden"] == 2


def test_no_qualifying_build_is_an_answer_not_an_error():
    out = builds([build_stat(7, 2450, 2550, 400)], BUILD_CONTENT, ITEMS)
    assert out["proven"] == [] and out["hidden"] == 0 and out["checked"] == 1
    assert builds([], {}, ITEMS)["checked"] == 0


# ---- the whole page

def detail(**over):
    kwargs = dict(
        hero_index=HERO_INDEX, items=ITEMS, bracket_rows=rows(), counter_rows=COUNTERS_RAW, build_rows=BUILD_STATS_RAW, build_content=BUILD_CONTENT,
    )
    kwargs.update(over)
    return hero_detail(HERO_ASSETS[0], **kwargs)


def test_full_page_has_every_section():
    d = detail()
    assert d["unavailable"] == []
    assert d["hero"]["name"] == "Abrams"
    assert d["hero"]["playstyle"].startswith("Wades into")
    assert d["hero"]["lore"] == "A long story. With odd spacing."
    assert d["stats"] and d["items"] and d["builds"] and d["matchups"]


def test_missing_inputs_only_remove_their_own_section():
    d = detail(items=None, counter_rows=None)
    assert set(d["unavailable"]) == {"items", "builds", "matchups"}
    assert d["stats"] is not None


def test_odd_data_shapes_do_not_raise():
    d = detail(bracket_rows=[{"hero_id": "x"}], counter_rows=[{"hero_id": HERO_A, "matches_played": 100}], build_rows=[{"hero_build_id": None, "wins": "a"}])
    assert "matchups" in d["unavailable"]


def test_page_is_json_serialisable():
    import json

    json.dumps(detail())


# ---- most popular builds

def _content(build_id: int, name: str, *item_ids: int) -> dict:
    mods = [{"ability_id": i} for i in item_ids]
    return {"hero_build": {"hero_build_id": build_id, "hero_id": HERO_A, "name": name, "details": {"mod_categories": [{"name": "Core", "mods": mods}]}}}


POPULAR_CONTENT = {**BUILD_CONTENT, 7: _content(7, "Everyone's pick", 101, 102), 9: _content(9, "Niche", 103)}


def test_popular_builds_are_ranked_by_games_played_whatever_the_win_rate():
    ids = [c["build_id"] for c in popular_candidates(BUILD_STATS_RAW)]
    # 49% over 5,000 games comes first: popular, though not proven. 3 players and 250 games are left out.
    assert ids == [7, 5, 6, 9]


def test_a_popular_build_needs_300_games_and_20_players():
    assert [c["build_id"] for c in popular_candidates([build_stat(1, 150, 150, 20)])] == [1]
    assert popular_candidates([build_stat(1, 150, 149, 20)]) == []  # 299 games
    assert popular_candidates([build_stat(1, 150, 150, 19)]) == []  # one person grinding is not a following


def test_popular_candidates_survive_junk_rows_and_ties_are_stable():
    junk = [{"hero_build_id": "x"}, None, {"hero_build_id": 1, "wins": 0, "losses": 0}]
    assert popular_candidates(junk) == [] and popular_candidates(None) == []
    tied = [build_stat(3, 200, 200, 50), build_stat(2, 200, 200, 50), build_stat(1, 200, 200, 60)]
    assert [c["build_id"] for c in popular_candidates(tied)] == [1, 2, 3]  # more players first, then lowest id


@pytest.mark.parametrize(
    ("row", "gaps"),
    [
        (build_stat(1, 600, 600, 50), []),
        (build_stat(1, 480, 520, 50), ["win_rate"]),
        (build_stat(1, 300, 200, 50), ["games"]),
        (build_stat(1, 300, 400, 5), ["games", "win_rate", "players"]),
        (build_stat(1, 600, 600, 5), ["players"]),
    ],
)
def test_proven_gaps_name_exactly_what_a_build_misses(row, gaps):
    from app.heroes import build_records

    assert proven_gaps(build_records([row])[0]) == gaps


def test_popular_builds_say_whether_they_are_also_proven_and_what_they_miss():
    out = builds(BUILD_STATS_RAW, POPULAR_CONTENT, ITEMS)
    by_name = {b["name"]: b for b in out["popular"]}
    assert [b["name"] for b in out["popular"]] == ["Everyone's pick", "Frontline", "Niche"]  # 6 can't be drawn
    assert by_name["Everyone's pick"]["proven"] is False and by_name["Everyone's pick"]["gaps"] == ["win_rate"]
    assert by_name["Niche"]["gaps"] == ["games"]  # 60% but only 800 games
    assert by_name["Frontline"]["proven"] is True and by_name["Frontline"]["gaps"] == []
    assert out["popular_hidden"] == 1
    assert out["popular_rule"] == {"min_matches": 300, "min_players": 20}


def test_the_proven_list_is_unchanged_by_the_popular_one():
    plain = builds(BUILD_STATS_RAW, BUILD_CONTENT, ITEMS)
    both = builds(BUILD_STATS_RAW, POPULAR_CONTENT, ITEMS)
    assert plain["proven"] == both["proven"] and plain["hidden"] == both["hidden"] == 1
    assert [b["name"] for b in both["proven"]] == ["Frontline"]
    assert all("proven" in b and b["gaps"] == [] for b in both["proven"])


def test_popular_builds_are_capped_and_the_cap_skips_ones_that_cannot_be_drawn():
    rows = [build_stat(i, 200 + i, 200, 50) for i in range(1, 13)]  # all popular: 12 builds
    content = {i: _content(i, f"B{i}", 101) for i in range(1, 13) if i != 12}  # the most played has no content
    out = builds(rows, content, ITEMS)
    assert [b["name"] for b in out["popular"]] == [f"B{i}" for i in range(11, 5, -1)]
    assert out["popular_hidden"] == 1  # only the first 8 candidates are tried


def test_no_popular_build_is_an_answer_not_an_error():
    out = builds([build_stat(11, 130, 120, 40)], BUILD_CONTENT, ITEMS)
    assert out["popular"] == [] and out["popular_hidden"] == 0
    assert builds([], {}, ITEMS)["popular"] == []
