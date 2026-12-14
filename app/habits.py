"""Item timing and build habits.

Two things, both worked out from the match record and the items list, with no guessing:

* **Build check** (one match): when you bought each item, set against when the players at your rank typically buy it.
* **Habits audit** (your last games): does the same thing keep happening? Dying with a lot of souls unspent, having no
  Vitality item by a set minute, finishing with no Vitality item at all.

Everything here is a pure function of data already read from the API, so it can be tested without a network.
Every number a sentence uses is returned next to the sentence, and every cut-off lives in the constants below.

What the data can and cannot say
--------------------------------
* The item-stats analytics endpoint gives ONE average buy time per item across everyone who bought it, winners and losers
  together. It is not a "winners' time", so nothing here calls it that. Each item also carries its number of matches.
* "Unspent souls" is an estimate: your net worth at the last souls snapshot before a death, minus the listed cost of the
  items you owned (bought and not yet sold) at that moment. Net worth counts items you own at what they cost, so the
  difference is what you were still holding. It can only under-state what you held (gains after the snapshot are missed),
  and it is left out whenever a cost is unknown or a purchase could not be read, rather than guessed.
* "Vitality" is the API's own item category (`item_slot_type`). If the category is missing for the items you bought, the
  habits that need it say they cannot be checked.
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Mapping, Sequence

from .heroes import item_summary
from .matchdetail import MAX_ITEMS

Row = Mapping[str, Any]

# --------------------------------------------------------------------------- cut-offs (hand-picked, easy to change)

MAX_MATCHES = 12  # games in the audit: the most recent ones
FETCH_CONCURRENCY = 4  # match records are large, so read a few at a time
MIN_MATCHES = 5  # a habit needs at least this many games where it could be checked
MIN_OCCURRENCES = 3  # ...and at least this many games where it happened,
MIN_SHARE = 0.25  # ...or this share of those games, whichever is more

HOARD_SOULS = 1500  # "a lot": about one mid-game item. Died holding this many unspent souls or more
MAX_SNAPSHOT_AGE_S = 150  # a souls reading older than this before a death is not trusted for that death
DEFENCE_BY_MINUTE = 12  # a Vitality item is expected by now
MIN_KEPT_ITEMS = 6  # "all-damage" needs a build this big to be called a build

LATE_GAP_S = 90  # an item bought this much later (or earlier) than typical is called late (early)
MIN_ITEM_MATCHES = 200  # typical buy times built from fewer matches than this are not shown
STATS_DAYS = 30  # how far back the typical buy times look

FACTS_VERSION = 1  # bump when what `match_facts` stores changes, so saved copies are worked out again

VITALITY = "vitality"
SLOTS = ("weapon", "spirit", VITALITY)


# --------------------------------------------------------------------------- small helpers


def _int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _games(n: int) -> str:
    return f"{n} game" if n == 1 else f"{n} games"


def clock(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    return f"{s // 60}:{s % 60:02d}"


def span(seconds: int) -> str:
    """A length of time in words ("1 min 30 s"), never negative."""
    s = abs(int(round(seconds)))
    minutes, rest = divmod(s, 60)
    parts = ([f"{minutes} min"] if minutes else []) + ([f"{rest} s"] if rest or not minutes else [])
    return " ".join(parts)


def stats_since(now: float, days: int = STATS_DAYS) -> int:
    """The start of the typical-times window, rounded down to the hour so the same question repeats exactly."""
    return int(now) // 3600 * 3600 - days * 86400


# --------------------------------------------------------------------------- the items list


def item_facts(items: Iterable[Any]) -> dict[int, dict[str, Any]]:
    """Item id -> name, icon, tier, slot (as the match page already knows them) plus ``cost`` (None when not listed)."""
    out: dict[int, dict[str, Any]] = {}
    for raw in items or []:
        if not isinstance(raw, Mapping) or not _int(raw.get("id")):
            continue
        facts = item_summary(raw)
        cost = raw.get("cost")
        facts["cost"] = cost if _int(cost) and cost >= 0 else None
        out[raw["id"]] = facts
    return out


# --------------------------------------------------------------------------- souls held at a death


def _owned_at(bought: Sequence[Row], t: int) -> list[Row]:
    """Purchases you held at second ``t``: bought by then (a purchase in that very second counts) and not yet sold."""
    held = []
    for item in bought:
        if not _int(item.get("t")) or item["t"] > t:
            continue
        sold = item.get("sold_t")
        if _int(sold) and sold and sold <= t:
            continue
        held.append(item)
    return held


def _snapshot_at(souls: Mapping[str, Any] | None, t: int) -> tuple[int, float] | None:
    """The latest souls reading at or before ``t``: (second, net worth). None when there is none."""
    if not isinstance(souls, Mapping):
        return None
    times, worth = souls.get("times"), souls.get("you")
    if not isinstance(times, list) or not isinstance(worth, list):
        return None
    best: tuple[int, float] | None = None
    for pt, nw in zip(times, worth):
        if _num(pt) and _num(nw) and pt <= t and (best is None or pt > best[0]):
            best = (int(pt), float(nw))
    return best


def unspent_souls_at(
    t: int, souls: Mapping[str, Any] | None, bought: Sequence[Row], facts: Mapping[int, Mapping[str, Any]]
) -> tuple[int | None, str | None]:
    """Souls you were holding at second ``t``, as (amount, None), or (None, why it cannot be told).

    Net worth at the last reading before ``t``, less the cost of everything you owned at ``t``. Purchases after the
    reading and before ``t`` are taken off too, which is why the answer is a floor: it never over-states what you held.
    """
    reading = _snapshot_at(souls, t)
    if reading is None:
        return None, "no_reading"
    if t - reading[0] > MAX_SNAPSHOT_AGE_S:
        return None, "stale_reading"
    spent = 0
    for item in _owned_at(bought, t):
        cost = (facts.get(item.get("item_id")) or {}).get("cost")
        if not _int(cost):
            return None, "unknown_cost"
        spent += cost
    return max(0, int(round(reading[1] - spent))), None


# --------------------------------------------------------------------------- one match, boiled down


def match_facts(detail: Mapping[str, Any], facts: Mapping[int, Mapping[str, Any]]) -> dict[str, Any]:
    """What one parsed match (``matchdetail.parse_match``) says about your habits, with no cut-offs applied.

    Cut-offs are applied later in ``audit``, so the saved copy of this stays correct if a cut-off changes."""
    bought = [i for i in detail.get("items") or [] if isinstance(i, Mapping) and _int(i.get("t"))]
    unnamed = detail.get("items_unnamed") if _int(detail.get("items_unnamed")) else 0
    purchases_known = bool(bought) and unnamed == 0 and len(bought) < MAX_ITEMS
    slots_known = bool(bought) and all(i.get("slot") in SLOTS for i in bought)

    deaths = detail.get("deaths")
    death_rows: list[dict[str, Any]] = []
    if isinstance(deaths, list):
        for t in deaths:
            if not _int(t):
                continue
            if not purchases_known:
                amount, why = None, "purchases_unreadable"
            else:
                amount, why = unspent_souls_at(t, detail.get("souls"), bought, facts)
            death_rows.append({"t": t, "unspent": amount, "why": why})

    vitality = [i for i in bought if i.get("slot") == VITALITY]
    kept = [i for i in bought if not (_int(i.get("sold_t")) and i.get("sold_t"))]
    return {
        "v": FACTS_VERSION,
        "match_id": detail.get("match_id"),
        "won": detail.get("won"),
        "duration_s": detail.get("duration_s") if _int(detail.get("duration_s")) else None,
        "left_early_at": detail.get("left_early_at") if _int(detail.get("left_early_at")) else None,
        "deaths_known": isinstance(deaths, list),
        "deaths": death_rows,
        "purchases_known": purchases_known,
        "slots_known": slots_known,
        "has_items": bool(bought),
        "first_vitality_s": min(i["t"] for i in vitality) if vitality else None,
        "kept_items": len(kept),
        "kept_vitality": sum(1 for i in kept if i.get("slot") == VITALITY),
    }


# --------------------------------------------------------------------------- the three habits, game by game
# Each returns None (this game cannot tell us) or (it happened?, a number for the sentence).


def _hoarding(f: Mapping[str, Any]) -> tuple[bool, int] | None:
    if not f.get("deaths_known"):
        return None
    measured = [d["unspent"] for d in f.get("deaths") or [] if _int(d.get("unspent"))]
    if not measured:
        return None
    worst = max(measured)
    return worst >= HOARD_SOULS, worst


def _late_defence(f: Mapping[str, Any]) -> tuple[bool, int] | None:
    limit = DEFENCE_BY_MINUTE * 60
    duration, left = f.get("duration_s"), f.get("left_early_at")
    if not _int(duration) or duration < limit or (_int(left) and left < limit):
        return None  # the game ended (or you left) before the minute that counts
    first = f.get("first_vitality_s")
    if _int(first) and first <= limit:
        return False, first
    if f.get("purchases_known") and f.get("slots_known"):
        return True, 0
    return None


def _all_damage(f: Mapping[str, Any]) -> tuple[bool, int] | None:
    if f.get("has_items") and (f.get("kept_vitality") or 0) >= 1:
        return False, f.get("kept_items") or 0
    if f.get("purchases_known") and f.get("slots_known") and (f.get("kept_items") or 0) >= MIN_KEPT_ITEMS:
        return True, f.get("kept_items") or 0
    return None


# --------------------------------------------------------------------------- the audit


def _verdict(measured: int, hits: int) -> tuple[str, int]:
    """("found" | "clear" | "not_enough" | "unavailable", games it must happen in to count as a habit)."""
    needed = max(MIN_OCCURRENCES, math.ceil(MIN_SHARE * measured))
    if measured == 0:
        return "unavailable", needed
    if measured < MIN_MATCHES:
        return "not_enough", needed
    return ("found" if hits >= needed else "clear"), needed


def _habit(
    key: str,
    icon: str,
    title: str,
    outcomes: Sequence[tuple[Mapping[str, Any], tuple[bool, int] | None]],
    *,
    requested: int,
    found_headline: str,
    evidence: Any,
    reason: str,
    unavailable: str,
    how: list[str],
) -> dict[str, Any]:
    measured = [(f, o) for f, o in outcomes if o is not None]
    hit = [(f, o) for f, o in measured if o[0]]
    status, needed = _verdict(len(measured), len(hit))
    n, hits = len(measured), len(hit)
    if status == "unavailable":
        summary = unavailable
    elif status == "not_enough":
        summary = f"Only {n} of your last {requested} games could be checked for this, and it takes {MIN_MATCHES}."
    elif status == "found":
        summary = evidence(hits, n, hit)
    else:
        summary = f"In {hits} of {n} games this happened. It takes {needed} before it counts as a habit, so nothing stands out."
    return {
        "key": key,
        "icon": icon,
        "title": title,
        "status": status,
        "headline": found_headline if status == "found" else title,
        "summary": summary,
        "reason": reason if status == "found" else None,
        "how": how,
        "games": hits,
        "of": n,
        "needed": needed,
        "match_ids": [f["match_id"] for f, _ in hit if _int(f.get("match_id"))][:5],
    }


def thresholds() -> dict[str, Any]:
    return {
        "max_matches": MAX_MATCHES,
        "min_matches": MIN_MATCHES,
        "min_occurrences": MIN_OCCURRENCES,
        "min_share": MIN_SHARE,
        "hoard_souls": HOARD_SOULS,
        "max_snapshot_age_s": MAX_SNAPSHOT_AGE_S,
        "defence_by_minute": DEFENCE_BY_MINUTE,
        "min_kept_items": MIN_KEPT_ITEMS,
    }


_COUNT_RULE = (
    f"A habit is only named when at least {MIN_MATCHES} games could be checked and it happened in at least "
    f"{MIN_OCCURRENCES} of them, or {round(MIN_SHARE * 100)}% of them if that is more."
)


def audit(
    all_facts: Sequence[Mapping[str, Any]], *, requested: int | None = None, unreadable: int = 0
) -> dict[str, Any]:
    """The three habits across your recent games. ``all_facts`` is ``match_facts`` for each game that could be read."""
    facts = list(all_facts)
    requested = len(facts) + unreadable if requested is None else requested
    hoard = _habit(
        "hoarding", "gem", "Souls spent before dying",
        [(f, _hoarding(f)) for f in facts],
        requested=requested,
        found_headline="You often die with a lot of souls unspent.",
        evidence=lambda hits, n, hit: (
            f"In {hits} of {n} games where this could be checked, you died holding {HOARD_SOULS:,} or more unspent souls. "
            f"Your biggest pile was {max(o[1] for _, o in hit):,}."
        ),
        reason="Souls only make you stronger once they are spent, so a death with a pile in the bank is a stronger build you did not have yet.",
        unavailable="None of these games had souls over time, death times and item costs that could be read together, so this could not be checked.",
        how=[
            "Net worth at the last souls reading before each death, minus the listed cost of the items you owned at that moment.",
            f"A reading more than {MAX_SNAPSHOT_AGE_S} seconds before the death is not used, and neither is a death where an item's cost or a purchase is unknown.",
            "Gains after the reading are not counted, so the real pile was at least this big.",
            _COUNT_RULE,
        ],
    )
    late = _habit(
        "late_defence", "shield", f"A Vitality item by minute {DEFENCE_BY_MINUTE}",
        [(f, _late_defence(f)) for f in facts],
        requested=requested,
        found_headline=f"You often have no Vitality item by minute {DEFENCE_BY_MINUTE}.",
        evidence=lambda hits, n, hit: (
            f"In {hits} of {n} games that lasted past minute {DEFENCE_BY_MINUTE}, you had bought no Vitality item by then."
        ),
        reason="Vitality is the item category for health and resistances, so a game without one is fought on the health you started with.",
        unavailable="The API's item data does not say which items are Vitality, or your purchases could not be read, so this could not be checked.",
        how=[
            "Vitality is the category the API gives each item (its item slot type). Nothing is guessed from item names.",
            f"Only games that lasted past minute {DEFENCE_BY_MINUTE}, and that you stayed in that long, are counted.",
            "A game where some purchases could not be read is left out unless a Vitality item was already found.",
            _COUNT_RULE,
        ],
    )
    damage = _habit(
        "all_damage", "crosshair", "A Vitality item in your final build",
        [(f, _all_damage(f)) for f in facts],
        requested=requested,
        found_headline="Some of your builds have no Vitality item at the end.",
        evidence=lambda hits, n, hit: (
            f"In {hits} of {n} games you finished with {MIN_KEPT_ITEMS} or more items and none of them were Vitality items."
        ),
        reason="A build with no health or resistance items trades everything for damage, which is easy to burst down once the fights get big.",
        unavailable="The API's item data does not say which items are Vitality, or your purchases could not be read, so this could not be checked.",
        how=[
            "Items you sold again are not counted as part of your final build.",
            f"A build needs at least {MIN_KEPT_ITEMS} items before it is called a build.",
            "This can overlap with the minute-12 check: a game with no Vitality item at all fails both.",
            _COUNT_RULE,
        ],
    )
    habits = [hoard, late, damage]
    found = sum(1 for h in habits if h["status"] == "found")
    analysed = len(facts)
    if analysed < MIN_MATCHES:
        summary = f"Only {analysed} of your last {requested} games could be read, and it takes {MIN_MATCHES} to look for habits."
    elif found:
        summary = f"{found} habit{'s' if found != 1 else ''} stand{'s' if found == 1 else ''} out across your last {analysed} games."
    else:
        summary = f"Nothing stands out across your last {analysed} games."
    return {
        "requested": requested,
        "analysed": analysed,
        "unreadable": unreadable,
        "enough": analysed >= MIN_MATCHES,
        "found": found,
        "summary": summary,
        "habits": habits,
        "thresholds": thresholds(),
    }


# --------------------------------------------------------------------------- the build check: your times against typical


def parse_item_stats(rows: Any) -> dict[int, dict[str, Any]]:
    """item id -> {matches, players, wins, losses, avg_s}. Anything that is not a usable row is skipped.

    The API gives one average per item across every buyer, wins and losses together. If an item comes back more than
    once (a bucketed answer), the row with the most matches is kept."""
    out: dict[int, dict[str, Any]] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, Mapping):
            continue
        item_id, matches, avg = row.get("item_id"), row.get("matches"), row.get("avg_buy_time_s")
        if not _int(item_id) or not _int(matches) or matches < 1 or not _num(avg) or avg < 0:
            continue
        keep = out.get(item_id)
        if keep and keep["matches"] >= matches:
            continue
        wins, losses, players = row.get("wins"), row.get("losses"), row.get("players")
        out[item_id] = {
            "matches": matches,
            "players": players if _int(players) else None,
            "wins": wins if _int(wins) else None,
            "losses": losses if _int(losses) else None,
            "avg_s": float(avg),
        }
    return out


def build_check(
    bought: Sequence[Row], typical: Mapping[int, Mapping[str, Any]], *, min_matches: int = MIN_ITEM_MATCHES
) -> dict[str, Any]:
    """Each item you bought (the first time you bought it) against the typical buy time, biggest late gap first."""
    rows: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in sorted((i for i in bought if isinstance(i, Mapping)), key=lambda i: (i.get("t") or 0, i.get("item_id") or 0)):
        item_id, t = item.get("item_id"), item.get("t")
        if not _int(item_id) or not _int(t) or item_id in seen:
            continue
        seen.add(item_id)
        row: dict[str, Any] = {
            "item_id": item_id,
            "name": item.get("name") or f"Item {item_id}",
            "icon": item.get("icon"),
            "tier": item.get("tier"),
            "slot": item.get("slot"),
            "bought_s": t,
            "sold_s": item.get("sold_t") if _int(item.get("sold_t")) and item.get("sold_t") else None,
            "typical_s": None,
            "gap_s": None,
            "matches": None,
            "verdict": "no_data",
        }
        stat = typical.get(item_id)
        if stat:
            row["matches"] = stat["matches"]
        if stat and stat["matches"] >= min_matches:
            gap = int(round(t - stat["avg_s"]))
            row["typical_s"] = int(round(stat["avg_s"]))
            row["gap_s"] = gap
            row["verdict"] = "late" if gap >= LATE_GAP_S else "early" if gap <= -LATE_GAP_S else "on_pace"
        rows.append(row)
    ranked = sorted((r for r in rows if r["gap_s"] is not None), key=lambda r: (-r["gap_s"], r["bought_s"], r["item_id"]))
    rows = ranked + [r for r in rows if r["gap_s"] is None]
    count = {v: sum(1 for r in rows if r["verdict"] == v) for v in ("late", "early", "on_pace", "no_data")}
    compared = len(rows) - count["no_data"]
    if not rows:
        summary = "No purchases to compare."
    elif not compared:
        summary = "None of your items has enough matches at your rank to give a typical buy time."
    elif count["late"]:
        worst = ranked[0]
        summary = (
            f"{count['late']} of {compared} items were bought {span(LATE_GAP_S)} or more later than typical. "
            f"The biggest gap is {worst['name']}, {span(worst['gap_s'])} later."
        )
    else:
        summary = f"None of your {compared} compared items was bought {span(LATE_GAP_S)} or more later than typical."
    return {"items": rows, "counts": count, "compared": compared, "summary": summary}
