"""The look of the feature tabs, checked from the files themselves (there is no browser in the test run).

The pages were also looked at in a browser at 1280 and 390 wide; these tests keep the pieces that were
added for that from being quietly taken out, and keep the frontend rules the rest of the app follows."""

from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
FEATURES = sorted((STATIC / "features").glob("*.js"))


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def test_match_page_has_one_table_for_everyone_with_a_grades_and_numbers_switch():
    js = _read("features/match.js")
    assert "function everyoneTile" in js and 'class: `mx mx-${view}`' in js
    assert '["grades", "Grades"], ["numbers", "Numbers"]' in js
    assert "scoreTile" not in js and "gradeTeam" not in js  # the separate scoreboard is gone


def test_match_page_folds_every_line_of_the_grade_and_keeps_one_grades_disclosure():
    js = _read("features/match.js")
    assert 'class: "mg-lines"' in js and "Show every line of your grade" in js
    assert 'class: "mg-lines", open' not in js  # closed by default
    assert js.count('"How match grades work"') == 2  # the merged one, and the plain one for a match with no grade for you


def test_match_page_draws_a_loading_outline_and_keeps_the_hooks_the_other_features_use():
    js = _read("features/match.js")
    assert "function skeleton" in js and 'runHooks("match"' in js
    assert 'id: "t-items"' in js or 'id: "t-items"' in js.replace("{ id:", 'id:')  # the build check is placed after this tile
    assert "@keyframes mshimmer" in _read("features.css") and "prefers-reduced-motion" in _read("features.css")


def test_notes_tile_comes_last_on_the_match_page():
    assert "grid.append(tile)" in _read("features/notes.js")


def test_charts_name_the_lines_shade_the_gap_and_fade_the_trend():
    js, css = _read("features/charts.js"), _read("features.css")
    assert "endLabels" in js and "band" in js and "ch-area" in js and "linearGradient" in js
    assert ".ch-line.tone-you { stroke-width: 2.5; }" in css
    assert ".ch-line:not(.tone-you) { stroke-dasharray" in css
    match = _read("features/match.js")
    assert "endLabels: true" in match and 'band: ["you", "team"]' in match


def test_chart_text_is_never_smaller_than_twelve_pixels():
    css = _read("features.css")
    for rule in re.findall(r"\.(?:ch-tick|ch-ref-label|ch-end)\s*\{[^}]*\}", css):
        size = re.search(r"font:\s*\d+\s+([\d.]+)px", rule)
        assert size and float(size.group(1)) >= 12, rule


def test_the_trend_picker_stays_on_one_line_and_scrolls_instead_of_wrapping():
    css = _read("features.css")
    assert re.search(r"\.trend-seg\s*\{[^}]*flex-wrap:\s*nowrap[^}]*overflow-x:\s*auto", css)


def test_insights_runs_an_odd_first_card_full_width_and_has_one_notes_disclosure():
    js, css = _read("features/insights.js"), _read("features.css")
    assert "items.length % 2 === 1" in js and js.count('"How these are worked out"') == 1
    assert ".ins-grid > .insight:only-child, .ins-grid > .insight.wide { grid-column: 1 / -1; }" in css


def test_share_tab_has_one_grades_disclosure_under_each_card_and_sizes_the_overlay_to_its_card():
    js = _read("features/share.js")
    assert 'class: "notes share-notes"' not in js
    assert js.count("notesLabel:") == 2
    assert "frame.contentDocument" in js and "ov-stage" in js
    assert 'q.set("key", me.overlay_key)' in js  # the public-mode overlay key is still sent


def test_feature_scripts_never_build_markup_from_text():
    for path in FEATURES:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\.(innerHTML|outerHTML)\s*=|insertAdjacentHTML|document\.write|\beval\(", text), path.name


def test_feature_styles_use_the_type_scale_for_plain_text():
    allowed = {"12", "14", "16", "20", "28", "40"}
    odd = []
    for path in [STATIC / "features.css", *sorted((STATIC / "features").glob("*.css"))]:
        for line in path.read_text(encoding="utf-8").splitlines():
            if any(skip in line for skip in ("--display", "portrait", "pe-face", ".mg-letter", ".num")):
                continue  # big numbers and letters in the display face, and initials inside pictures, are sized to their boxes
            for size in re.findall(r"font(?:-size)?:\s*(?:\d{3}\s+)?([\d.]+)px", line):
                if size not in allowed:
                    odd.append((path.name, line.strip()[:70], size))
    assert not odd, odd
