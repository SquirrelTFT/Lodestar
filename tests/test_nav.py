"""The page frame: the section bar with its More menu, the phone header, and the shared pieces polish relies on.

These read the served markup, scripts and styles. The look itself is checked in a browser; these keep the
structure from drifting (every section still has a tab and a panel, the menu can be reached by keyboard, the
dropdown arrow is allowed by the content security policy).
"""
import re

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def _tabs(markup: str) -> list[str]:
    return re.findall(r'<button class="tab"[^>]*data-tab="([\w-]+)"', markup)


def test_five_sections_sit_in_the_bar_and_four_open_from_more(client):
    page = client.get("/").text
    bar = page.split('<div class="tablist"', 1)[1].split('<div class="more">', 1)[0]
    more = page.split('<div id="more-pop"', 1)[1].split("</div>", 1)[0]
    assert _tabs(bar) == ["overview", "insights", "progress", "coach", "matches"]
    assert _tabs(more) == ["map", "heroes", "people", "share"]


def test_every_section_keeps_its_tab_id_and_panel(client):
    page = client.get("/").text
    for name in ("overview", "insights", "progress", "coach", "matches", "map", "heroes", "people", "share"):
        assert f'id="tab-{name}"' in page, name
        assert f'aria-controls="panel-{name}"' in page, name
        assert f'id="panel-{name}"' in page, name


def test_the_more_button_is_a_labelled_menu_button_and_starts_closed(client):
    page = client.get("/").text
    button = re.search(r'<button id="more-btn"[^>]*>', page).group(0)
    assert 'aria-haspopup="true"' in button and 'aria-expanded="false"' in button and 'aria-controls="more-pop"' in button
    assert re.search(r'<div id="more-pop"[^>]*\bhidden\b', page)
    assert 'aria-label="More sections"' in page
    assert 'id="i-more"' in page  # the three-dots icon the button shows when nothing under More is open


def test_the_script_wires_keyboard_and_outside_click_for_more(client):
    source = client.get("/static/app.js").text
    for needle in ('"ArrowDown"', '"Escape"', 'closest(".more")', "focusout", "syncMore"):
        assert needle in source, needle
    assert "skeleton," in source  # DLC.skeleton is exported for the other pages


def test_the_search_box_placeholder_is_short_enough_for_a_phone(client):
    page = client.get("/").text
    assert 'placeholder="Name, Steam link or ID"' in page


def test_the_header_nav_keeps_its_names_for_screen_readers_when_icons_only(client):
    page = client.get("/").text
    nav = page.split('<nav class="nav"', 1)[1].split("</nav>", 1)[0]
    for label in ("Analyse", "Heroes", "Saved"):
        assert f"<span>{label}</span>" in nav, label


def test_the_dropdown_arrow_is_a_data_image_the_policy_allows(client):
    css = client.get("/static/app.css").text
    assert "url(\"data:image/svg+xml" in css
    policy = client.get("/").headers["content-security-policy"]
    assert re.search(r"img-src[^;]*\bdata:", policy)


def test_the_type_scale_has_no_size_under_twelve_pixels(client):
    css = client.get("/static/app.css").text
    root = css.split(":root {", 1)[1].split("}", 1)[0]
    sizes = [int(n) for n in re.findall(r"--fs-(?:xs|sm|md|base|lg|xl|2xl|3xl|tile):\s*(\d+)px", root)]
    assert len(sizes) == 9 and min(sizes) >= 12
    small = re.findall(r"font(?:-size)?:[^;{}]*?\b(\d+(?:\.\d+)?)px", css)
    # font shorthands put the size after the weight, so only look at sizes, not line heights or letter spacing
    assert all(float(n) >= 12 for n in re.findall(r"font-size:\s*(\d+(?:\.\d+)?)px", css)), small


def test_matches_are_grouped_by_day_in_the_script(client):
    source = client.get("/static/app.js").text
    assert "function dayLabel" in source and '"Yesterday"' in source and "match-day" in source
