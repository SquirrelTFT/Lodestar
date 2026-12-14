"""Showing the working: what each line of a grade is worth, what weighs it down most, what it takes to move up.

Report cards and match grades both use reportcard.weigh, so the numbers are checked once on the report card and
once on a match.
"""

import pytest

from app import main
from app import matchgrade as mg
from app import reportcard as rc
from tests.fixtures import FakeSource
from tests.test_matchgrade import ME, client, get, hero_baseline, lobby, row, use  # noqa: F401 - the fixtures
from tests.test_matchgrade import make_match
from tests.test_reportcard import card, metric


def by_key(block):
    return {r["key"]: r for r in block["grades"]}


# --------------------------------------------------------------------------- the report card


def mixed_card():
    """Four skills (F, B, C, C) and a win record that grades an A."""
    return card(
        metric("deaths", -0.27, label="Deaths"), metric("last_hits", 0.12, label="Last hits"),
        metric("kills", 0.01, label="Kills"), metric("net_worth", 0.0, label="Souls"),
        games=40, win_rate=0.6, expected_win_rate=0.5,
    )


def test_every_counted_line_has_a_weight_and_an_effect_that_add_up_to_the_overall_grade():
    c = mixed_card()
    rows = by_key(c)
    assert c["overall"]["points"] == 2.31 and c["overall"]["grade"] == "C"
    assert rows["win_rate"]["grade"] == "A" and rows["win_rate"]["weight"] == 0.25
    assert [rows[k]["weight"] for k in ("deaths", "last_hits", "kills", "net_worth")] == [0.1875] * 4  # 75% over four skills
    assert sum(r["weight"] for r in c["grades"]) == pytest.approx(1.0)
    assert sum(r["effect"] for r in c["grades"]) == pytest.approx(c["overall"]["points"] - 2, abs=0.01)
    assert rows["deaths"]["effect"] == -0.375 and rows["last_hits"]["effect"] == 0.188 and rows["win_rate"]["effect"] == 0.5
    assert rows["kills"]["effect"] == 0 and rows["deaths"]["points"] == 0 and rows["win_rate"]["points"] == 4


def test_the_biggest_drag_is_named_with_what_the_grade_would_be_without_it():
    work = mixed_card()["explain"]
    assert work["typical_points"] == 2.0
    assert (work["drag"]["key"], work["drag"]["effect"], work["drag"]["grade"]) == ("deaths", -0.375, "F")
    assert work["drag"]["if_typical"] == "B"  # 2.31 plus 0.375 is 2.69
    assert (work["lift"]["key"], work["lift"]["effect"]) == ("win_rate", 0.5)


def test_it_says_how_far_the_next_letter_is_and_which_lines_would_get_there_in_one_step():
    nxt = mixed_card()["explain"]["next_up"]
    assert nxt["grade"] == "B" and nxt["at"] == 2.5 and nxt["needs"] == pytest.approx(0.1875, abs=0.001)
    # one letter on any single skill is worth 0.1875, exactly enough; the win record is already an A
    assert len(nxt["one_step"]) == 3 and "Deaths" in nxt["one_step"] and "Win record" not in nxt["one_step"]


def test_a_typical_player_has_nothing_dragging_the_grade_and_is_half_a_point_from_a_b():
    c = card(metric("a", 0.0), metric("b", 0.0), metric("c", 0.0), games=60, win_rate=0.5, expected_win_rate=0.5)
    work = c["explain"]
    assert work["drag"] is None and work["lift"] is None
    assert work["next_up"]["grade"] == "B" and work["next_up"]["needs"] == 0.5
    assert all(r["effect"] == 0 for r in c["grades"])


def test_an_a_player_has_no_next_letter():
    c = card(metric("a", 0.3), metric("b", 0.4), metric("c", 0.5), games=60, win_rate=0.7, expected_win_rate=0.5)
    assert c["overall"]["grade"] == "A" and c["explain"]["next_up"] is None


def test_an_effect_too_small_to_matter_is_not_named_as_a_drag_or_lift():
    parts = [
        {"key": "a", "label": "A", "grade": "C", "points": 2, "weight": 0.5},
        {"key": "b", "label": "B", "grade": "C", "points": 2.01, "weight": 0.5},
    ]
    work = rc.weigh(parts, 2.005)
    assert work["drag"] is None and work["lift"] is None


def test_a_win_record_on_too_few_games_is_listed_but_does_not_count():
    c = card(metric("a", -0.3), metric("b", 0.0), metric("c", 0.0), games=12, win_rate=0.9, expected_win_rate=0.5)
    rows = by_key(c)
    assert rows["win_rate"]["note"] == "no_clear_gap"  # graded as typical, because 12 games prove nothing
    assert rows["win_rate"]["weight"] is not None  # still counted, as a C
    c2 = card(metric("a", -0.3), metric("b", 0.0), metric("c", 0.0))  # no record at all
    assert [r["key"] for r in c2["grades"]] == ["a", "b", "c"]
    assert [r["weight"] for r in c2["grades"]] == pytest.approx([1 / 3] * 3)


def test_a_skill_with_no_grade_has_no_weight_and_too_few_graded_skills_means_no_working():
    c = card(metric("a", 0.3, evidence="weak", source="lifetime"), metric("b", 0.1), metric("c", 0.0))
    ungraded = by_key(c)["a"]
    assert ungraded["grade"] is None and ungraded["points"] is None and ungraded["weight"] is None and ungraded["effect"] is None
    assert c["overall"] is None and c["explain"] is None  # two graded skills are not enough for an overall grade
    assert all(r["weight"] is None for r in c["grades"])


def test_hero_cards_carry_the_working_too():
    report = {"hero_metrics": [{
        "hero_id": 1, "name": "Abrams", "games": 30, "wins": 18, "win_rate": 0.6, "expected_win_rate": 0.5,
        "metrics": [metric("deaths", -0.3), metric("kills", 0.0), metric("assists", 0.1)],
    }]}
    hero = rc.build_hero_cards(report)[0]
    assert hero["explain"]["drag"]["key"] == "deaths"
    assert sum(r["weight"] for r in hero["grades"]) == pytest.approx(1.0)


# --------------------------------------------------------------------------- one match


def test_a_won_match_with_typical_numbers_shows_the_result_as_the_only_lift():
    g = mg.grade_player(row(), hero_baseline(), True)
    assert (g["grade"], g["points"]) == ("B", 2.5)
    assert [s["weight"] for s in g["skills"]] == pytest.approx([0.125] * 6)  # a quarter goes to the result
    assert g["result_part"] == {"key": "result", "label": "Result", "grade": "A", "points": 4, "weight": 0.25, "fixed": True, "effect": 0.5}
    work = g["explain"]
    assert work["drag"] is None and work["lift"]["key"] == "result"
    assert work["next_up"]["grade"] == "A" and work["next_up"]["needs"] == 1.0 and work["next_up"]["one_step"] == []


def test_a_loss_is_named_as_the_drag_but_is_not_something_to_practise():
    g = mg.grade_player(row(), hero_baseline(), False)
    drag = g["explain"]["drag"]
    assert (drag["key"], drag["effect"]) == ("result", -0.5)
    assert "if_typical" not in drag  # "if the loss had been a C" would mean nothing
    assert g["result_part"]["grade"] == "F"


def test_the_worst_skill_is_the_drag_in_a_match_and_one_letter_may_be_enough_for_the_next_grade():
    g = mg.grade_player(row(deaths=14), hero_baseline(), True)  # 14 deaths against 6 typical: an F
    deaths = next(s for s in g["skills"] if s["key"] == "deaths")
    assert deaths["grade"] == "F" and deaths["effect"] == -0.25
    assert g["grade"] == "C" and g["points"] == 2.25
    drag = g["explain"]["drag"]
    assert drag["key"] == "deaths" and drag["if_typical"] == "B"  # without the deaths it would be 2.5: a B, exactly on the line


def test_without_a_known_result_the_skills_carry_the_whole_grade():
    g = mg.grade_player(row(), hero_baseline(), None)
    assert g["result_part"] is None
    assert [s["weight"] for s in g["skills"]] == pytest.approx([1 / 6] * 6)
    assert sum(s["effect"] for s in g["skills"]) == pytest.approx(g["points"] - 2, abs=0.01)


def test_the_effects_of_a_match_add_up_to_its_grade():
    g = mg.grade_player(row(deaths=2, kills=14, net_worth=20000, denies=2), hero_baseline(), True)
    parts = g["skills"] + [g["result_part"]]
    assert sum(p["weight"] for p in parts) == pytest.approx(1.0)
    assert sum(p["effect"] for p in parts) == pytest.approx(g["points"] - 2, abs=0.01)


def test_the_match_page_sends_the_working_for_every_graded_player(client):
    use(FakeSource(matches={5000: lobby(make_match(), average_badge=83)}))
    body = get(client)
    assert body["grading"]["version"] == main.GRADING_VERSION
    for r in body["scoreboard"]:
        if r["grade"]["grade"]:
            assert r["grade"]["explain"]["typical_points"] == 2.0 and r["grade"]["skills"][0]["weight"] > 0
    assert body["you"]["grade"]["result_part"]["weight"] == 0.25


def test_a_match_saved_with_the_first_kind_of_grades_is_graded_again_to_show_the_working(client):
    first = main.parse_match(lobby(make_match(), average_badge=83), ME, hero_names={})
    first["grading"] = {"available": True, "reason": None, "message": None, "bracket": "Oracle", "graded": 12}  # no version
    main.get_store().cache_put("match", 5000, first, ME)
    src = use(FakeSource(matches={5000: lobby(make_match(), average_badge=83)}))
    body = get(client)
    assert body["grading"]["version"] == main.GRADING_VERSION and len(src.baseline_calls) == 1


# --------------------------------------------------------------------------- the pages that show it


def _static(name: str) -> str:
    from pathlib import Path

    return (Path(__file__).resolve().parent.parent / "app" / "static" / name).read_text(encoding="utf-8")


def test_the_breakdown_script_loads_before_the_pages_that_use_it():
    page = _static("index.html")
    work = page.index("/static/features/gradework.js")
    assert work < page.index("/static/features/match.js") and work < page.index("/static/features/share.js")


def test_the_breakdown_is_drawn_under_both_cards_and_on_the_match_page():
    assert _static("features/share.js").count("gradeWork(gradeWork.fromCard(") == 2
    assert "gradeWork.fromMatch(" in _static("features/match.js")


def test_the_breakdown_never_builds_html_from_api_text():
    assert "innerHTML" not in _static("features/gradework.js")


def test_the_breakdown_uses_a_class_nothing_else_on_the_page_uses():
    css = _static("features.css")
    assert 'class: "gwork"' in _static("features/gradework.js")
    assert css.count(".gwork {") == 1  # `.gw` is the width bar in the graph, so the breakdown must not share it


def test_the_builds_tile_has_the_proven_and_popular_views():
    js = _static("app.js")
    assert '"Most popular"' in js and 'label: "Proven"' in js and "popular_rule" in js
