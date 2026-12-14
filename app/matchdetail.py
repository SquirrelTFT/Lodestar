"""One finished match, in the shape the match page needs.

Pure functions again: the API's match metadata in, plain JSON out.

The metadata endpoint is not typed in the API's spec, so everything here is read defensively. A
missing or odd field never raises. It just leaves that part of the page out, with a note saying why.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

Row = Mapping[str, Any]

MAX_ITEMS = 60
MIN_SNAPSHOTS = 2  # one point is not a graph


class MatchUnavailable(ValueError):
    """The match has no usable record for this player."""


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _rows(value: Any) -> list[Row]:
    return [r for r in value if isinstance(r, Mapping)] if isinstance(value, list) else []


def _snapshots(player: Row) -> list[tuple[int, float]]:
    """(seconds into the match, net worth) pairs, oldest first. One point per time."""
    points: dict[int, float] = {}
    for snap in _rows(player.get("stats")):
        t = _int(snap.get("time_stamp_s"))
        if t is None:
            t = _int(snap.get("game_time_s"))
        worth = snap.get("net_worth")
        if t is None or t < 0 or not isinstance(worth, (int, float)) or isinstance(worth, bool):
            continue
        points[t] = float(worth)
    return sorted(points.items())


def _value_at(points: Sequence[tuple[int, float]], t: int) -> float | None:
    """The player's net worth as of time t (the latest snapshot at or before it). None once they have left."""
    if not points or t < points[0][0] or t > points[-1][0]:
        return None
    best = None
    for pt, worth in points:
        if pt > t:
            break
        best = worth
    return best


def _mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def souls_timeline(me: Row, players: Sequence[Row]) -> dict[str, Any] | None:
    """You, your teammates and the enemy team over time, plus how far ahead your team was."""
    mine = _snapshots(me)
    if len(mine) < MIN_SNAPSHOTS:
        return None
    team = me.get("team")
    series = {id(p): _snapshots(p) for p in players}
    times = sorted({t for pts in series.values() for t, _ in pts})
    mates = [p for p in players if p is not me and p.get("team") == team]
    foes = [p for p in players if p.get("team") != team]
    team_size = sum(1 for p in players if p.get("team") == team)

    out: dict[str, list[float | None]] = {"you": [], "team": [], "enemy": [], "lead": []}
    for t in times:
        you = _value_at(mine, t)
        mate_vals = [v for p in mates if (v := _value_at(series[id(p)], t)) is not None]
        foe_vals = [v for p in foes if (v := _value_at(series[id(p)], t)) is not None]
        my_side = ([you] if you is not None else []) + mate_vals
        lead = None
        if my_side and foe_vals:  # averages times team size, so a player who left does not tip the scale
            lead = (_mean(my_side) - _mean(foe_vals)) * team_size
        out["you"].append(you)
        out["team"].append(_mean(mate_vals))
        out["enemy"].append(_mean(foe_vals))
        out["lead"].append(lead)

    keep = [i for i, v in enumerate(out["you"]) if v is not None]  # the graph follows you, so stop when you did
    return {"times": [times[i] for i in keep], **{k: [_round(v[i]) for i in keep] for k, v in out.items()}}


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def death_times(me: Row) -> list[int] | None:
    """Seconds into the match when you died, or None if the API did not say."""
    details = me.get("death_details")
    if not isinstance(details, list):
        return None
    times = [t for d in _rows(details) if (t := d.get("game_time_s")) is not None and isinstance(t, (int, float)) and t >= 0]
    if not times and (me.get("deaths") or 0) > 0:
        return None
    return sorted(int(t) for t in times)


def item_timeline(me: Row, items: Mapping[int, Mapping[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """What you bought and when. Also returns how many purchases could not be named."""
    rows: list[dict[str, Any]] = []
    unnamed = 0
    for event in _rows(me.get("items")):
        item_id = _int(event.get("item_id"))
        t = _int(event.get("game_time_s"))
        if item_id is None or t is None or t < 0:
            continue
        known = items.get(item_id)
        if not known:
            unnamed += 1
            continue
        sold = _int(event.get("sold_time_s"))
        rows.append(
            {
                "item_id": item_id,
                "name": known["name"],
                "icon": known.get("icon"),
                "tier": known.get("tier"),
                "slot": known.get("slot"),
                "t": t,
                "sold_t": sold if sold else None,  # 0 means never sold
            }
        )
    rows.sort(key=lambda r: (r["t"], r["item_id"]))
    return rows[:MAX_ITEMS], unnamed


def _player_row(p: Row, you: bool, names: Mapping[int, str], icons: Mapping[int, str]) -> dict[str, Any]:
    hero_id = _int(p.get("hero_id"))
    return {
        "hero_id": hero_id,
        "hero": names.get(hero_id, f"Hero {hero_id}") if hero_id is not None else "Unknown hero",
        "icon": icons.get(hero_id),
        "team": p.get("team"),
        "kills": p.get("kills") or 0,
        "deaths": p.get("deaths") or 0,
        "assists": p.get("assists") or 0,
        "net_worth": p.get("net_worth") or 0,
        "last_hits": p.get("last_hits") or 0,
        "denies": p.get("denies") or 0,
        "level": p.get("level"),
        "you": you,
        "left_early": bool(p.get("abandon_match_time_s")),
    }


def parse_match(
    raw: Mapping[str, Any],
    account_id: int,
    *,
    hero_names: Mapping[int, str] | None = None,
    hero_icons: Mapping[int, str] | None = None,
    items: Mapping[int, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    info = raw.get("match_info") if isinstance(raw, Mapping) else None
    if not isinstance(info, Mapping):
        raise MatchUnavailable("The Deadlock API has no record for that match yet.")
    players = _rows(info.get("players"))
    me = next((p for p in players if p.get("account_id") == account_id), None)
    if me is None:
        raise MatchUnavailable("That player is not in this match's records, so there is nothing to show for them.")

    names = hero_names or {}
    icons = hero_icons or {}
    winning = info.get("winning_team")
    won = (winning == me.get("team")) if winning in (0, 1) and me.get("team") in (0, 1) else None
    notes: list[str] = []

    souls = souls_timeline(me, players)
    if souls is None:
        notes.append("The API did not include souls over time for this match, so there is no graph.")

    deaths = death_times(me)
    if deaths is None and (me.get("deaths") or 0) > 0:
        notes.append("The API did not say when you died in this match, so the graph has no death markers.")

    bought, unnamed = item_timeline(me, items or {})
    if unnamed:
        notes.append(f"{unnamed} purchase{'s' if unnamed != 1 else ''} could not be matched to an item name and {'are' if unnamed != 1 else 'is'} left out.")
    if not _rows(me.get("items")):
        notes.append("The API did not include your item purchases for this match.")

    mine_team = me.get("team")
    scoreboard = sorted(
        (_player_row(p, p is me, names, icons) for p in players),
        key=lambda r: (r["team"] != mine_team, -(r["net_worth"] or 0)),
    )

    return {
        "match_id": info.get("match_id"),
        "start_time": _int(info.get("start_time")),
        "duration_s": _int(info.get("duration_s")),
        "won": won,
        "you": _player_row(me, True, names, icons),
        "left_early_at": _int(me.get("abandon_match_time_s")) or None,
        "souls": souls,
        "deaths": deaths,
        "items": bought,
        "items_unnamed": unnamed,
        "scoreboard": scoreboard,
        "notes": notes,
    }
