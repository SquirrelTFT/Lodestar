"""Win-condition and tilt insights, worked out from a player's saved match history.

Pure functions again: rows in, JSON out.

Two kinds of insight
--------------------
Win conditions   "You win 68% of games when you die 7 times or fewer, but only 31% above that."
Tilt             "After two losses in a row you win 31% of the next game."

Every insight compares the win rate of two groups of games. We keep it only when the gap is
unlikely to be luck. Splits that search for the best cut-off (deaths, match length) get a stricter
bar, because trying many cut-offs and keeping the best one flatters the result.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

from .coach import MATCHMAKING_MODES, NORMAL_GAME_MODE, did_win

Row = Mapping[str, Any]

MIN_GAMES = 20
MIN_GROUP = 8  # fewest games in each group we will compare
MIN_SPLIT_MINUTES = 15  # shorter games (early surrenders) say little about deaths or fights
SESSION_GAP_S = 45 * 60  # a longer break than this starts a new session
LIVE_SESSION_S = 3 * 3600  # a session still counts as "now" if its last game ended this recently
MIN_GAP = 0.10  # win-rate gap worth mentioning
DAY_PARTS = (("Night", 0, 6), ("Morning", 6, 12), ("Afternoon", 12, 18), ("Evening", 18, 24))

# z-score needed for each evidence level (anything lower is treated as luck and not shown).
# A cut-off that was searched for needs a higher bar than a fixed comparison.
FIXED_EVIDENCE = (("strong", 2.58), ("moderate", 1.96))
SEARCHED_EVIDENCE = (("strong", 3.2), ("moderate", 2.6))

# chi-square values (5% and 1%) for comparing several groups at once, by degrees of freedom
CHI_SQUARE = {1: (3.84, 6.63), 2: (5.99, 9.21), 3: (7.81, 11.34)}


# --------------------------------------------------------------------------- statistics


def two_proportion_z(wins_a: int, n_a: int, wins_b: int, n_b: int) -> float:
    """How many standard errors apart two win rates are (positive when a is higher)."""
    if n_a == 0 or n_b == 0:
        return 0.0
    pooled = (wins_a + wins_b) / (n_a + n_b)
    se = math.sqrt(pooled * (1 - pooled) * (1 / n_a + 1 / n_b))
    if se == 0:
        return 0.0
    return (wins_a / n_a - wins_b / n_b) / se


def _chi_square(groups: Sequence[Sequence[bool]]) -> float:
    """How far the win rates of several groups are from all being the same."""
    total = sum(len(g) for g in groups)
    wins = sum(sum(g) for g in groups)
    if total == 0 or wins in (0, total):
        return 0.0
    rate = wins / total
    chi = 0.0
    for g in groups:
        expected_wins, expected_losses = len(g) * rate, len(g) * (1 - rate)
        chi += (sum(g) - expected_wins) ** 2 / expected_wins + (len(g) - sum(g) - expected_losses) ** 2 / expected_losses
    return chi


def _evidence(z: float, ladder: Sequence[tuple[str, float]]) -> str | None:
    for name, need in ladder:
        if abs(z) >= need:
            return name
    return None


def _group(label: str, outcomes: Sequence[bool]) -> dict[str, Any]:
    n = len(outcomes)
    wins = sum(outcomes)
    return {"label": label, "games": n, "wins": wins, "win_rate": wins / n if n else 0.0}


def _pct(rate: float) -> str:
    return f"{rate * 100:.0f}%"


# --------------------------------------------------------------------------- preparing the games


def matchmaking_games(games: Sequence[Row]) -> list[Row]:
    """Real matchmaking games, oldest first."""
    pool = [
        g
        for g in games
        if g.get("game_mode") == NORMAL_GAME_MODE
        and g.get("match_mode") in MATCHMAKING_MODES
        and g.get("start_time")
    ]
    pool.sort(key=lambda g: (g["start_time"], g.get("match_id") or 0))
    return pool


def sessions(pool: Sequence[Row]) -> list[list[Row]]:
    """Split games (oldest first) into sittings: a gap of 45 minutes or more starts a new one."""
    out: list[list[Row]] = []
    for g in pool:
        if out:
            prev = out[-1][-1]
            prev_end = prev["start_time"] + (prev.get("match_duration_s") or 0)
            if g["start_time"] - prev_end <= SESSION_GAP_S:
                out[-1].append(g)
                continue
        out.append([g])
    return out


# --------------------------------------------------------------------------- win conditions


def best_split(items: Sequence[tuple[float, bool]], min_group: int) -> dict[str, Any] | None:
    """The cut-off on a number (deaths, say) that separates winning games from losing ones best."""
    best: dict[str, Any] | None = None
    for cut in sorted({v for v, _ in items})[:-1]:
        low = [w for v, w in items if v <= cut]
        high = [w for v, w in items if v > cut]
        if len(low) < min_group or len(high) < min_group:
            continue
        z = two_proportion_z(sum(low), len(low), sum(high), len(high))
        if best is None or abs(z) > abs(best["z"]):
            best = {"cut": cut, "low": low, "high": high, "z": z}
    return best


def _split_insight(key: str, items: Sequence[tuple[float, bool]], label_low: str, label_high: str) -> dict[str, Any] | None:
    split = best_split(items, max(MIN_GROUP, math.ceil(len(items) * 0.25)))
    if split is None:
        return None
    low, high = _group(label_low, split["low"]), _group(label_high, split["high"])
    gap = abs(low["win_rate"] - high["win_rate"])
    evidence = _evidence(split["z"], SEARCHED_EVIDENCE)
    if gap < MIN_GAP or evidence is None:
        return None
    return {
        "key": key,
        "group": "win",
        "cut": split["cut"],
        "a": low,
        "b": high,
        "low_is_better": low["win_rate"] > high["win_rate"],
        "gap": round(gap, 4),
        "evidence": evidence,
    }


def win_conditions(played: Sequence[Row]) -> list[dict[str, Any]]:
    """Cut-offs in deaths, fight involvement and match length that line up with winning."""
    games = [g for g in played if (g.get("match_duration_s") or 0) >= MIN_SPLIT_MINUTES * 60]
    out: list[dict[str, Any]] = []

    deaths = [(float(g.get("player_deaths") or 0), did_win(g)) for g in games]
    found = _split_insight("deaths", deaths, "", "")
    if found:
        t = int(found["cut"])
        found["a"]["label"], found["b"]["label"] = f"{t} or fewer", f"{t + 1} or more"
        better, worse = (found["a"], found["b"]) if found["low_is_better"] else (found["b"], found["a"])
        if found["low_is_better"]:
            found["headline"] = (
                f"You win {_pct(better['win_rate'])} of games when you die {t} times or fewer, "
                f"but only {_pct(worse['win_rate'])} with {t + 1} or more."
            )
            found["advice"] = (
                f"Treat {t} deaths as your ceiling. Once you are close to it, play the rest of the game safer: "
                "stay near your team and farm until your cooldowns are back."
            )
        else:
            found["headline"] = (
                f"You win more when you die more: {_pct(better['win_rate'])} with {t + 1} or more deaths, "
                f"against {_pct(worse['win_rate'])} with {t} or fewer."
            )
            found["advice"] = "Your style trades deaths for pressure. Check that those deaths are buying objectives or kills."
        out.append(found)

    fights = [(float((g.get("player_kills") or 0) + (g.get("player_assists") or 0)), did_win(g)) for g in games]
    found = _split_insight("fights", fights, "", "")
    if found:
        t = int(found["cut"])
        found["a"]["label"], found["b"]["label"] = f"{t} or fewer", f"{t + 1} or more"
        better, worse = (found["b"], found["a"]) if not found["low_is_better"] else (found["a"], found["b"])
        if not found["low_is_better"]:
            found["headline"] = (
                f"You win {_pct(better['win_rate'])} of games when you get {t + 1}+ kills and assists, "
                f"and {_pct(worse['win_rate'])} below that."
            )
            found["advice"] = "Your results follow how often you are in fights. Rotate to your team's skirmishes earlier."
        else:
            found["headline"] = (
                f"You win more with fewer kills and assists: {_pct(better['win_rate'])} at {t} or fewer, "
                f"against {_pct(worse['win_rate'])} above that."
            )
            found["advice"] = "You win by farming and picking spots, not by being in every fight."
        out.append(found)

    length = [(float(round((g.get("match_duration_s") or 0) / 60)), did_win(g)) for g in played]
    found = _split_insight("length", length, "", "")
    if found:
        t = int(found["cut"])
        found["a"]["label"], found["b"]["label"] = f"{t} min or shorter", f"Longer than {t} min"
        if found["low_is_better"]:
            found["headline"] = (
                f"You win {_pct(found['a']['win_rate'])} of games that end by {t} minutes, "
                f"but {_pct(found['b']['win_rate'])} of longer ones."
            )
            found["advice"] = "You win early and fade late. Turn a lead into objectives before the game drags on."
        else:
            found["headline"] = (
                f"You win {_pct(found['b']['win_rate'])} of games that go past {t} minutes, "
                f"but only {_pct(found['a']['win_rate'])} of shorter ones."
            )
            found["advice"] = "You grow into games. Avoid risky fights early and let your build come online."
        out.append(found)

    return sorted(out, key=lambda i: -i["gap"])


# --------------------------------------------------------------------------- tilt


def _paired(wins_a: Sequence[bool], wins_b: Sequence[bool], label_a: str, label_b: str, key: str) -> dict[str, Any] | None:
    if len(wins_a) < MIN_GROUP or len(wins_b) < MIN_GROUP:
        return None
    a, b = _group(label_a, wins_a), _group(label_b, wins_b)
    z = two_proportion_z(a["wins"], a["games"], b["wins"], b["games"])
    return {
        "key": key,
        "group": "tilt",
        "a": a,
        "b": b,
        "gap": round(abs(a["win_rate"] - b["win_rate"]), 4),
        "z": round(z, 2),
        "evidence": _evidence(z, FIXED_EVIDENCE),
    }


def _context(sitting: Sequence[Row]) -> list[tuple[Row, list[bool]]]:
    """Each game with the results that came before it in the same sitting."""
    results: list[bool] = []
    out = []
    for g in sitting:
        out.append((g, list(results)))
        results.append(did_win(g))
    return out


def tilt(pool: Sequence[Row], tz_offset_min: int) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    sittings = sessions(pool)
    context = [pair for s in sittings for pair in _context(s)]

    after_loss = [did_win(g) for g, before in context if before and not before[-1]]
    after_win = [did_win(g) for g, before in context if before and before[-1]]
    item = _paired(after_loss, after_win, "After a loss", "After a win", "after_loss")
    if item and item["evidence"] and item["gap"] >= MIN_GAP:
        worse = item["a"]["win_rate"] < item["b"]["win_rate"]
        item["headline"] = (
            f"After a loss you win {_pct(item['a']['win_rate'])} of your next games, against "
            f"{_pct(item['b']['win_rate'])} after a win."
            if worse
            else f"You bounce back: {_pct(item['a']['win_rate'])} after a loss, against {_pct(item['b']['win_rate'])} after a win."
        )
        item["advice"] = (
            "Losing seems to carry into the next game. Reset between games: take a minute and rethink your first fifteen minutes."
            if worse
            else "A loss does not throw you off. That is a real strength; keep queuing."
        )
        found.append(item)

    streak = [did_win(g) for g, before in context if len(before) >= 2 and not before[-1] and not before[-2]]
    rest = [did_win(g) for g, before in context if not (len(before) >= 2 and not before[-1] and not before[-2])]
    item = _paired(streak, rest, "After two losses", "Any other game", "streak")
    if item and item["evidence"] and item["gap"] >= MIN_GAP:
        worse = item["a"]["win_rate"] < item["b"]["win_rate"]
        item["headline"] = (
            f"On a two-loss streak you win only {_pct(item['a']['win_rate'])} of the next game, "
            f"against {_pct(item['b']['win_rate'])} otherwise."
            if worse
            else f"Two losses do not slow you down: {_pct(item['a']['win_rate'])} of the next game, "
            f"against {_pct(item['b']['win_rate'])} otherwise."
        )
        item["advice"] = (
            "Set a stop line: after two losses in a row, take a break or switch to a hero you know well."
            if worse
            else "No sign of tilt after a losing streak."
        )
        item["worse_after_streak"] = worse
        found.append(item)

    early = [did_win(g) for g, before in context if len(before) < 3]
    late = [did_win(g) for g, before in context if len(before) >= 3]
    item = _paired(early, late, "Games 1 to 3", "Game 4 onward", "fatigue")
    if item and item["evidence"] and item["gap"] >= MIN_GAP:
        worse = item["b"]["win_rate"] < item["a"]["win_rate"]
        item["headline"] = (
            f"Your win rate drops from {_pct(item['a']['win_rate'])} in the first three games of a sitting to "
            f"{_pct(item['b']['win_rate'])} from the fourth."
            if worse
            else f"You warm up: {_pct(item['b']['win_rate'])} from the fourth game of a sitting, against "
            f"{_pct(item['a']['win_rate'])} in the first three."
        )
        item["advice"] = (
            "Plan your sittings around three games, then take a real break."
            if worse
            else "Longer sittings suit you. Do not cut them short."
        )
        found.append(item)

    clock = _time_of_day(pool, tz_offset_min)
    if clock:
        found.append(clock)
    return sorted(found, key=lambda i: -i["gap"])


def _time_of_day(pool: Sequence[Row], tz_offset_min: int) -> dict[str, Any] | None:
    buckets: dict[str, list[bool]] = {name: [] for name, _, _ in DAY_PARTS}
    zone = timezone(timedelta(minutes=tz_offset_min))
    for g in pool:
        hour = datetime.fromtimestamp(g["start_time"], tz=zone).hour
        for name, lo, hi in DAY_PARTS:
            if lo <= hour < hi:
                buckets[name].append(did_win(g))
                break
    usable = {name: wins for name, wins in buckets.items() if len(wins) >= MIN_GROUP}
    if len(usable) < 2:
        return None
    best = max(usable, key=lambda n: sum(usable[n]) / len(usable[n]))
    worst = min(usable, key=lambda n: sum(usable[n]) / len(usable[n]))
    item = _paired(usable[best], usable[worst], best, worst, "time_of_day")
    if not item or item["gap"] < 0.15:
        return None
    # Picking the best and worst of up to four parts of the day flatters the gap, so test all parts at once.
    chi = _chi_square([usable[n] for n in usable])
    low, high = CHI_SQUARE[len(usable) - 1]
    if chi < low:
        return None
    item["evidence"] = "strong" if chi >= high else "moderate"
    item["bars"] = [_group(name, usable[name]) for name, _, _ in DAY_PARTS if name in usable]
    item["headline"] = (
        f"You play best in the {best.lower()}: {_pct(item['a']['win_rate'])} wins, "
        f"against {_pct(item['b']['win_rate'])} in the {worst.lower()}."
    )
    item["advice"] = f"When you can choose, queue in the {best.lower()}. Be careful with {worst.lower()} games."
    return item


# --------------------------------------------------------------------------- the sitting in progress


def current_sitting(pool: Sequence[Row], streak_insight: Mapping[str, Any] | None, now: int) -> dict[str, Any] | None:
    sittings = sessions(pool)
    if not sittings:
        return None
    last = sittings[-1]
    end = last[-1]["start_time"] + (last[-1].get("match_duration_s") or 0)
    if now - end > LIVE_SESSION_S:
        return None
    results = [did_win(g) for g in last]
    run, kind = 0, results[-1]
    for r in reversed(results):
        if r != kind:
            break
        run += 1
    losses_in_a_row = run if not kind else 0
    warning = None
    if streak_insight and streak_insight.get("worse_after_streak") and losses_in_a_row >= 2:
        warning = (
            f"You are {losses_in_a_row} losses in a row. After two losses you have won "
            f"{_pct(streak_insight['a']['win_rate'])} of the next game."
        )
    return {
        "games": len(last),
        "wins": sum(results),
        "losses": len(results) - sum(results),
        "results": results[-12:],
        "streak": {"win": kind, "length": run},
        "minutes": round((end - last[0]["start_time"]) / 60),
        "warning": warning,
    }


# --------------------------------------------------------------------------- entry point


def build_insights(games: Sequence[Row], *, tz_offset_min: int = 0, now: int) -> dict[str, Any]:
    pool = matchmaking_games(games)
    if len(pool) < MIN_GAMES:
        return {"enough": False, "games": len(pool), "needed": MIN_GAMES}
    played = [g for g in pool if not g.get("abandoned_time_s")]
    overall = sum(did_win(g) for g in pool) / len(pool)
    tilt_items = tilt(pool, tz_offset_min)
    streak = next((i for i in tilt_items if i["key"] == "streak"), None)
    return {
        "enough": True,
        "games": len(pool),
        "win_rate": overall,
        "sittings": len(sessions(pool)),
        "win_conditions": win_conditions(played),
        "tilt": tilt_items,
        "sitting": current_sitting(pool, streak, now),
        "notes": [
            "Every insight compares the win rate of two groups of games. It is shown only when the gap is "
            "unlikely to be luck, and the label says how sure we are.",
            "A cut-off such as 'seven deaths' is chosen to separate your wins from your losses as cleanly as possible. "
            "That flatters it, so these use a stricter test than the other comparisons.",
            "A sitting is a run of games with no break longer than 45 minutes between them.",
            "Several checks run on every player, so now and then one passes by luck. Treat 'Some evidence' as a hint to test "
            "over your next games, not a verdict.",
            "These are patterns in your own results, not proof of cause: dying a lot can be a symptom of a game that was already lost.",
        ],
    }
