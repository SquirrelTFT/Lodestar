"""Hero pages: pure functions that turn raw Deadlock API rows into what the Heroes UI shows.

No network and no web framework here, same as coach.py. Every section is built from optional inputs,
so one missing endpoint only removes that section instead of breaking the whole page.
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Mapping, Sequence

from .coach import METRICS, _finish, baseline_by_hero

Row = Mapping[str, Any]

# Small, face-focused portraits first: they crop cleanly into squares and circles.
HERO_ART_FIELDS = ("icon_image_small_webp", "icon_image_small", "icon_hero_card_webp", "icon_hero_card")
ITEM_ART_FIELDS = ("image_webp", "image", "shop_image_small_webp", "shop_image_small")

MIN_HERO_MATCHES = 30  # below this the bracket stats for a hero are mostly noise
MIN_MATCHUP_GAMES = 50
POPULAR_PER_STAGE = 8
# A build only shows when it has a real record behind it. Raise or lower these to taste.
MIN_BUILD_MATCHES = 1000  # games on record before a win rate means much (about 3 points of wobble at 1,000)
MIN_BUILD_WIN_RATE = 0.50
MIN_BUILD_PLAYERS = 20  # one person grinding 1,000 games with a build proves nothing about the build
MIN_TRACKED_MATCHES = 100  # builds with at least this many games count as "checked" in the empty message
MAX_BUILD_CANDIDATES = 12
MAX_BUILDS = 6
# "Most popular" is a different question from "proven": how many people actually run a build, win rate or not.
# It still needs enough games and enough different players that one person grinding can't top the list.
MIN_POPULAR_MATCHES = 300
MAX_POPULAR_CANDIDATES = 8  # a couple more than are shown, so one that can't be drawn doesn't leave a gap
MAX_POPULAR = 6
MAX_BUILD_CATEGORIES = 6
MAX_BUILD_ITEMS = 10
HERO_TYPES = ("assassin", "brawler", "marksman", "mystic")


# --------------------------------------------------------------------------- small helpers


def _pick(images: Mapping[str, Any] | None, fields: Sequence[str]) -> str | None:
    images = images or {}
    for field in fields:
        value = images.get(field)
        if value:
            return str(value)
    return None


def hero_icon(hero: Row) -> str | None:
    return _pick(hero.get("images"), HERO_ART_FIELDS)


def wilson_lower_bound(wins: float, games: float, z: float = 1.96) -> float:
    """Pessimistic win rate, so a 4-0 record does not outrank 600-400."""
    if games <= 0:
        return 0.0
    p = wins / games
    denom = 1 + z * z / games
    centre = p + z * z / (2 * games)
    margin = z * math.sqrt(p * (1 - p) / games + z * z / (4 * games * games))
    return (centre - margin) / denom


def _trim(text: Any, limit: int) -> str | None:
    if not isinstance(text, str):
        return None
    text = " ".join(text.split())
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _as_percent(values: Iterable[float]) -> float:
    """The API names these fields *_pct. Treat them as 0-100, but accept 0-1 if every value is tiny."""
    vals = [float(v) for v in values if v is not None]
    return 100.0 if vals and max(vals) <= 1.0 else 1.0


# --------------------------------------------------------------------------- hero list


def hero_summary(hero: Row) -> dict[str, Any]:
    desc = hero.get("description") or {}
    hero_type = hero.get("hero_type")
    colors = hero.get("colors") or {}
    return {
        "id": hero["id"],
        "name": hero.get("name") or f"Hero {hero['id']}",
        "icon": hero_icon(hero),
        "type": hero_type if hero_type in HERO_TYPES else None,
        "role": _trim(desc.get("role"), 90),
        "complexity": hero.get("complexity") if isinstance(hero.get("complexity"), int) else None,
        "color_hex": colors.get("style_hex") if isinstance(colors.get("style_hex"), str) else None,
    }


def hero_catalog(heroes: Iterable[Row]) -> list[dict[str, Any]]:
    """Playable heroes, alphabetical, in the slim shape the grid needs."""
    rows = [hero_summary(h) for h in heroes if h.get("id") is not None and not h.get("disabled")]
    return sorted(rows, key=lambda h: h["name"].lower())


# --------------------------------------------------------------------------- items


def item_summary(item: Row) -> dict[str, Any]:
    return {
        "id": item["id"],
        "name": item.get("name") or item.get("class_name") or f"Item {item['id']}",
        "icon": _pick(item, ITEM_ART_FIELDS),
        "tier": item.get("item_tier") if isinstance(item.get("item_tier"), int) else None,
        "slot": item.get("item_slot_type") if isinstance(item.get("item_slot_type"), str) else None,
    }


def item_index(items: Iterable[Row]) -> dict[int, dict[str, Any]]:
    return {i["id"]: item_summary(i) for i in items if i.get("id") is not None}


def _pretty_class_name(name: str) -> str:
    return name.replace("upgrade_", "").replace("_", " ").strip().title() or name


def popular_items(hero: Row, items: Mapping[int, Mapping[str, Any]]) -> dict[str, list[dict[str, Any]]] | None:
    stages = hero.get("popular_items")
    if not isinstance(stages, Mapping):
        return None
    out: dict[str, list[dict[str, Any]]] = {}
    for key, label in (("early_game", "early"), ("mid_game", "mid"), ("late_game", "late")):
        rows = stages.get(key) or []
        scale = _as_percent([r.get("pick_pct") for r in rows] + [r.get("winrate_pct") for r in rows])
        picks = []
        for r in sorted(rows, key=lambda r: -(r.get("pick_pct") or 0))[:POPULAR_PER_STAGE]:
            known = items.get(r.get("item_id"))
            picks.append(
                {
                    "id": r.get("item_id"),
                    "name": known["name"] if known else _pretty_class_name(str(r.get("class_name") or "item")),
                    "icon": known["icon"] if known else None,
                    "tier": known["tier"] if known else None,
                    "pick_pct": round(float(r.get("pick_pct") or 0) * scale, 1),
                    "win_pct": round(float(r.get("winrate_pct") or 0) * scale, 1),
                }
            )
        out[label] = picks
    return out if any(out.values()) else None


# --------------------------------------------------------------------------- bracket stats


def bracket_stats(hero_id: int, rows: Sequence[Row]) -> dict[str, Any] | None:
    """How this hero does at the chosen rank, set against the average hero there."""
    per_hero = baseline_by_hero(rows, min_matches=1)
    me = per_hero.get(hero_id)
    if not me or me["matches"] < MIN_HERO_MATCHES:
        return None

    total = sum(h["matches"] for h in per_hero.values())

    def average(key: str) -> float | None:
        pairs = [(h[key], h["matches"]) for h in per_hero.values() if h.get(key) is not None]
        weight = sum(m for _, m in pairs)
        return sum(v * m for v, m in pairs) / weight if weight else None

    typical = {k: average(k) for k in ("kills", "deaths", "assists", "last_hits", "denies", "net_worth", "accuracy")}
    evidence = "strong" if me["matches"] >= 2000 else "moderate" if me["matches"] >= 300 else "weak"

    metrics = []
    for metric in METRICS:
        actual, expected = me.get(metric.key), typical.get(metric.key)
        if actual is None or expected is None:
            continue
        res = _finish(metric, float(actual), float(expected), int(me["matches"]), evidence, "bracket", None)
        if res:
            res.pop("tip", None)
            res["diff_pct"] = round(float(actual) / float(expected) - 1, 4) if expected else 0.0
            metrics.append(res)

    return {
        "matches": int(me["matches"]),
        "win_rate": me["win_rate"],
        "pick_rate": me["matches"] / total if total else 0.0,
        "typical_pick_rate": 1 / len(per_hero),
        "kda": (me["kills"] + me["assists"]) / max(me["deaths"], 1.0),
        "typical_kda": ((typical["kills"] or 0) + (typical["assists"] or 0)) / max(typical["deaths"] or 1.0, 1.0),
        "evidence": evidence,
        "metrics": metrics,
    }


# --------------------------------------------------------------------------- matchups


def matchups(
    hero_id: int, rows: Sequence[Row], heroes: Mapping[int, Mapping[str, Any]], *, limit: int = 5
) -> dict[str, list[dict[str, Any]]] | None:
    mine = [
        r for r in rows if r.get("hero_id") == hero_id and (r.get("matches_played") or 0) >= MIN_MATCHUP_GAMES
    ]
    if not mine:
        return None

    def entry(r: Row) -> dict[str, Any]:
        enemy = heroes.get(r["enemy_hero_id"], {})
        games = int(r["matches_played"])
        return {
            "hero_id": r["enemy_hero_id"],
            "name": enemy.get("name") or f"Hero {r['enemy_hero_id']}",
            "icon": enemy.get("icon"),
            "win_rate": r["wins"] / games,
            "matches": games,
        }

    strong = sorted((r for r in mine if r["wins"] * 2 > r["matches_played"]), key=lambda r: -wilson_lower_bound(r["wins"], r["matches_played"]))
    weak = sorted(
        (r for r in mine if r["wins"] * 2 < r["matches_played"]),
        key=lambda r: -wilson_lower_bound(r["matches_played"] - r["wins"], r["matches_played"]),
    )
    return {"strong": [entry(r) for r in strong[:limit]], "weak": [entry(r) for r in weak[:limit]]}


# --------------------------------------------------------------------------- proven and popular builds


def build_records(rows: Iterable[Row] | None) -> list[dict[str, Any]]:
    """Win records from /v1/analytics/hero-build-stats rows. Rows that don't parse are skipped."""
    out = []
    for row in rows or []:
        try:
            wins, losses, build_id = int(row["wins"]), int(row["losses"]), int(row["hero_build_id"])
        except (KeyError, TypeError, ValueError):
            continue
        matches = wins + losses
        if wins < 0 or losses < 0 or matches == 0:
            continue
        out.append(
            {
                "build_id": build_id,
                "matches": matches,
                "wins": wins,
                "players": int(row.get("players") or 0),
                "win_rate": wins / matches,
                "confidence": wilson_lower_bound(wins, matches),
            }
        )
    return out


def proven_gaps(rec: Mapping[str, Any]) -> list[str]:
    """Which parts of the proven bar a build misses: "games", "win_rate" and/or "players". Empty means proven."""
    gaps = []
    if rec["matches"] < MIN_BUILD_MATCHES:
        gaps.append("games")
    if rec["win_rate"] < MIN_BUILD_WIN_RATE:
        gaps.append("win_rate")
    if rec["players"] < MIN_BUILD_PLAYERS:
        gaps.append("players")
    return gaps


def proven_candidates(rows: Iterable[Row] | None, *, limit: int = MAX_BUILD_CANDIDATES) -> list[dict[str, Any]]:
    """Builds with enough games, enough different players and a win rate at or above the floor.

    Ordered by the pessimistic win rate, so 56% over 20,000 games outranks 58% over 1,000.
    """
    keep = [r for r in build_records(rows) if not proven_gaps(r)]
    keep.sort(key=lambda r: (-r["confidence"], -r["matches"]))
    return keep[:limit]


def popular_candidates(rows: Iterable[Row] | None, *, limit: int = MAX_POPULAR_CANDIDATES) -> list[dict[str, Any]]:
    """The most played builds: enough games and enough different players to be a real following.

    Ordered by games on record, whatever the win rate. A build can be both popular and proven, or only popular.
    """
    keep = [r for r in build_records(rows) if r["matches"] >= MIN_POPULAR_MATCHES and r["players"] >= MIN_BUILD_PLAYERS]
    keep.sort(key=lambda r: (-r["matches"], -r["players"], r["build_id"]))
    return keep[:limit]


def _draw_build(rec: Mapping[str, Any], content: Mapping[int, Row], items: Mapping[int, Mapping[str, Any]]) -> dict[str, Any] | None:
    """One build ready to show, or None when none of its items are known (it can't be drawn)."""
    entry = content.get(rec["build_id"]) or {}
    build = entry.get("hero_build") or {}
    categories = []
    for cat in (build.get("details") or {}).get("mod_categories") or []:
        picked = [items[m["ability_id"]] for m in (cat.get("mods") or []) if m.get("ability_id") in items]
        if picked:
            categories.append({"name": _trim(cat.get("name"), 40) or "Items", "items": picked[:MAX_BUILD_ITEMS]})
    if not categories:
        return None
    gaps = proven_gaps(rec)
    return {
        "id": rec["build_id"],
        "name": _trim(build.get("name"), 60) or "Untitled build",
        "description": _trim(build.get("description"), 180),
        "win_rate": rec["win_rate"],
        "matches": rec["matches"],
        "players": rec["players"],
        "favorites": int(entry.get("num_favorites") or 0),
        "updated": build.get("last_updated_timestamp") or build.get("publish_timestamp"),
        "proven": not gaps,
        "gaps": gaps,  # what keeps it from being proven, for a build that is only popular
        "categories": categories[:MAX_BUILD_CATEGORIES],
    }


def builds(
    rows: Sequence[Row],
    content: Mapping[int, Row],
    items: Mapping[int, Mapping[str, Any]],
    *,
    limit: int = MAX_BUILDS,
) -> dict[str, Any]:
    """Proven builds and the most popular builds, ready to draw.

    `rows` are the win records, `content` maps build id to the build itself (name, items). Only real
    player builds appear: nothing is generated or guessed. `proven` is the builds that pass the rules above.
    `popular` is the most played builds whatever their win rate, each saying whether it is also proven and, if not,
    what it misses. `hidden` and `popular_hidden` count builds that qualify on record but could not be drawn
    (missing build or no known items).
    """

    def draw(candidates: list[dict[str, Any]], cap: int) -> tuple[list[dict[str, Any]], int]:
        out, hidden = [], 0
        for rec in candidates:
            if len(out) >= cap:
                break
            drawn = _draw_build(rec, content, items)
            if drawn is None:
                hidden += 1
            else:
                out.append(drawn)
        return out, hidden

    proven, hidden = draw(proven_candidates(rows), limit)
    popular, popular_hidden = draw(popular_candidates(rows), MAX_POPULAR)
    return {
        "proven": proven,
        "popular": popular,
        "checked": sum(1 for r in build_records(rows) if r["matches"] >= MIN_TRACKED_MATCHES),
        "hidden": hidden,
        "popular_hidden": popular_hidden,
        "rule": {"min_matches": MIN_BUILD_MATCHES, "min_win_rate": MIN_BUILD_WIN_RATE, "min_players": MIN_BUILD_PLAYERS},
        "popular_rule": {"min_matches": MIN_POPULAR_MATCHES, "min_players": MIN_BUILD_PLAYERS},
    }


# --------------------------------------------------------------------------- the whole page


def _safely(build: Any) -> Any:
    """Run one section builder. Unexpected data shapes drop that section rather than the whole page."""
    try:
        return build()
    except (KeyError, TypeError, ValueError, ZeroDivisionError, AttributeError):
        return None


def hero_detail(
    hero: Row,
    *,
    hero_index: Mapping[int, Mapping[str, Any]],
    items: Mapping[int, Mapping[str, Any]] | None,
    bracket_rows: Sequence[Row] | None,
    counter_rows: Sequence[Row] | None,
    build_rows: Sequence[Row] | None,
    build_content: Mapping[int, Row] | None = None,
) -> dict[str, Any]:
    """Assemble every section we can. Sections with no data come back as None and are listed in `unavailable`."""
    desc = hero.get("description") or {}
    summary = hero_summary(hero)
    summary["playstyle"] = _trim(desc.get("playstyle"), 420)
    summary["lore"] = _trim(desc.get("lore"), 420)

    item_map = items or {}
    sections = {
        "stats": _safely(lambda: bracket_stats(hero["id"], bracket_rows) if bracket_rows is not None else None),
        "items": _safely(lambda: popular_items(hero, item_map) if items is not None else None),
        "builds": _safely(
            lambda: builds(build_rows, build_content or {}, item_map) if build_rows is not None and items is not None else None
        ),
        "matchups": _safely(lambda: matchups(hero["id"], counter_rows, hero_index) if counter_rows is not None else None),
    }
    return {
        "hero": summary,
        **sections,
        "unavailable": [name for name, value in sections.items() if value is None],
    }
