"""Rule-based coaching engine.

Pure functions only: no network and no web framework. It takes rows that were already
fetched from the Deadlock API and returns a JSON-serialisable report.

How it works
------------
1. Keep the player's recent matchmaking games that fall inside a match-length window.
2. For every hero they played, look up what players in the chosen rank bracket average on
   that hero (same match-length window, so a 25 minute stomp is not compared with a
   50 minute slog).
3. Compare the player to that expectation, metric by metric. Because each game is paired
   with its own hero's baseline, the comparison already accounts for the player's hero mix.
4. Rank the gaps by size, importance and how much evidence there is, and turn the top ones
   into a short "work on this" list.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

Row = Mapping[str, Any]

NORMAL_GAME_MODE = 1
MATCHMAKING_MODES = (1, 4)  # 1 = unranked, 4 = ranked (same numbering as deadlock-sdk)
MIN_BASELINE_MATCHES = 200  # ignore a hero's baseline if fewer matches than this back it
MIN_GAMES_FOR_REPORT = 5
MIN_GAMES_FOR_HERO_ROW = 5
MIN_GAMES_FOR_HERO_CARD = 5  # a hero needs this many games in the window before it gets a report card
HERO_CARD_LIMIT = 12

EVIDENCE_FACTOR = {"strong": 1.0, "moderate": 0.7, "weak": 0.4}


class NotEnoughData(ValueError):
    """Too few usable games (or baselines) to say anything meaningful."""


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    kind: str  # "count", "souls" or "pct": controls formatting
    lower_is_better: bool
    weight: float  # how much this metric matters when ranking gaps
    game_field: str | None  # column in match-history rows, None if not available per game
    tip: str


METRICS: tuple[Metric, ...] = (
    Metric(
        "deaths", "Deaths", "count", True, 1.3, "player_deaths",
        "Dying costs you farm time and feeds the enemy team. Review your last few deaths: were you "
        "alone, overextended, or fighting without key cooldowns? Staying closer to teammates and "
        "backing off earlier usually cuts deaths fastest.",
    ),
    Metric(
        "net_worth", "Final souls", "souls", False, 1.2, "net_worth",
        "Your end-of-match souls trail similar players. Check how much of each match you spend "
        "farming, and spend souls as soon as you can: unspent souls are power you are not using.",
    ),
    Metric(
        "last_hits", "Last hits", "count", False, 1.0, "last_hits",
        "You secure fewer last hits than your peers. Prioritise finishing troopers and neutrals "
        "yourself, and look for farm between fights instead of idling.",
    ),
    Metric(
        "accuracy", "Shot accuracy", "pct", False, 1.1, None,
        "Your shot accuracy trails players at this rank on the same heroes. Work on crosshair "
        "placement and firing in controlled bursts rather than spraying. Sandbox or practice "
        "sessions are a quick way to isolate it.",
    ),
    Metric(
        "kills", "Kills", "count", False, 0.7, "player_kills",
        "You get fewer kills than your peers. Look for picks when enemies are isolated or low, and "
        "check that your build gives you enough burst to finish fights.",
    ),
    Metric(
        "assists", "Assists", "count", False, 0.7, "player_assists",
        "Fewer assists suggests you are present in fewer fights. Rotate to your team's skirmishes "
        "earlier and join them instead of farming alone.",
    ),
    Metric(
        "denies", "Denies", "count", False, 0.6, "denies",
        "You deny fewer souls than your peers. Contest enemy soul orbs in lane when it is safe: "
        "it is cheap value over a whole match.",
    ),
)
METRICS_BY_KEY = {m.key: m for m in METRICS}


# --------------------------------------------------------------------------- helpers


def did_win(game: Row) -> bool:
    return game.get("match_result") == game.get("player_team")


def _mean(values: Iterable[float]) -> float:
    vals = list(values)
    return sum(vals) / len(vals) if vals else 0.0


def _mean_sd(values: Sequence[float]) -> tuple[float, float]:
    n = len(values)
    if n == 0:
        return 0.0, 0.0
    mean = sum(values) / n
    if n == 1:
        return mean, 0.0
    var = sum((v - mean) ** 2 for v in values) / (n - 1)
    return mean, math.sqrt(var)


def _normalise_fraction(value: Any) -> float | None:
    """Accept 0.37 or 37.0 and return 0.37. Returns None for missing or nonsense values."""
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v < 0:
        return None
    if v > 1.5:  # looks like a percentage
        v /= 100.0
    return v if v <= 1.0 else None


def format_value(metric: Metric, value: float) -> str:
    if metric.kind == "pct":
        return f"{value * 100:.1f}%"
    if metric.kind == "souls":
        return f"{value:,.0f}"
    return f"{value:.1f}"


def _status(delta: float) -> str:
    """delta is the improvement vs expectation as a fraction: positive = better than typical."""
    if delta <= -0.20:
        return "major"
    if delta <= -0.08:
        return "gap"
    if delta >= 0.08:
        return "strength"
    return "par"


# --------------------------------------------------------------------------- baselines


def baseline_by_hero(rows: Iterable[Row], min_matches: int = MIN_BASELINE_MATCHES) -> dict[int, dict[str, float | None]]:
    """Turn /v1/analytics/hero-stats rows (totals) into per-match averages per hero.

    Rows for the same hero are merged by summing, so this still works if the API returns
    several buckets per hero.
    """
    sums: dict[int, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    fields = (
        "matches", "wins", "total_kills", "total_deaths", "total_assists", "total_last_hits",
        "total_denies", "total_net_worth", "total_shots_hit", "total_shots_missed",
    )
    for row in rows:
        hero_id = row.get("hero_id")
        if hero_id is None:
            continue
        for f in fields:
            sums[hero_id][f] += float(row.get(f) or 0)

    out: dict[int, dict[str, float | None]] = {}
    for hero_id, s in sums.items():
        m = s["matches"]
        if m < min_matches:
            continue
        shots = s["total_shots_hit"] + s["total_shots_missed"]
        out[hero_id] = {
            "matches": m,
            "win_rate": s["wins"] / m,
            "kills": s["total_kills"] / m,
            "deaths": s["total_deaths"] / m,
            "assists": s["total_assists"] / m,
            "last_hits": s["total_last_hits"] / m,
            "denies": s["total_denies"] / m,
            "net_worth": s["total_net_worth"] / m,
            "accuracy": (s["total_shots_hit"] / shots) if shots > 0 else None,
        }
    return out


# --------------------------------------------------------------------------- game selection


def select_games(
    history: Iterable[Row], *, max_matches: int, min_duration_s: int, max_duration_s: int
) -> list[Row]:
    games = [
        g
        for g in history
        if g.get("game_mode") == NORMAL_GAME_MODE
        and g.get("match_mode") in MATCHMAKING_MODES
        and min_duration_s <= (g.get("match_duration_s") or 0) <= max_duration_s
        and not g.get("abandoned_time_s")
    ]
    games.sort(key=lambda g: g.get("start_time", 0), reverse=True)
    return games[:max_matches]


# --------------------------------------------------------------------------- metric maths


def _finish(
    metric: Metric, actual: float, expected: float, n: int, evidence: str, source: str, z_improve: float | None
) -> dict[str, Any] | None:
    if expected <= 0:
        return None
    delta = (expected - actual) / expected if metric.lower_is_better else (actual - expected) / expected
    status = _status(delta)
    priority = max(0.0, -delta) * metric.weight * EVIDENCE_FACTOR[evidence]
    return {
        "key": metric.key,
        "label": metric.label,
        "you": actual,
        "expected": expected,
        "you_fmt": format_value(metric, actual),
        "expected_fmt": format_value(metric, expected),
        "delta_pct": round(delta, 4),
        "status": status,
        "evidence": evidence,
        "n": n,
        "source": source,
        "z": None if z_improve is None else round(z_improve, 2),
        "priority": round(priority, 4),
        "lower_is_better": metric.lower_is_better,
        "tip": metric.tip,
    }


def _history_metric(metric: Metric, games: Sequence[Row], baseline: Mapping[int, Mapping[str, Any]]) -> dict[str, Any] | None:
    assert metric.game_field is not None
    actual_vals: list[float] = []
    expected_vals: list[float] = []
    for g in games:
        b = baseline.get(g["hero_id"])
        if not b or b.get(metric.key) is None:
            continue
        actual_vals.append(float(g.get(metric.game_field) or 0))
        expected_vals.append(float(b[metric.key]))
    n = len(actual_vals)
    if n == 0:
        return None
    # Paired differences: each game vs the baseline for the hero played in it.
    diffs = [a - e for a, e in zip(actual_vals, expected_vals)]
    mean_diff, sd = _mean_sd(diffs)
    z = mean_diff / (sd / math.sqrt(n)) if n > 1 and sd > 0 else 0.0
    z_improve = -z if metric.lower_is_better else z
    evidence = "strong" if abs(z_improve) >= 1.64 else "moderate" if abs(z_improve) >= 1.0 else "weak"
    return _finish(metric, _mean(actual_vals), _mean(expected_vals), n, evidence, "recent games", z_improve)


def _accuracy_metric(hero_stats: Iterable[Row], baseline: Mapping[int, Mapping[str, Any]]) -> dict[str, Any] | None:
    metric = METRICS_BY_KEY["accuracy"]
    weight_sum = 0.0
    actual_sum = 0.0
    expected_sum = 0.0
    for hs in hero_stats:
        b = baseline.get(hs.get("hero_id"))
        acc = _normalise_fraction(hs.get("accuracy"))
        w = float(hs.get("matches_played") or 0)
        if not b or b.get("accuracy") is None or acc is None or w <= 0:
            continue
        weight_sum += w
        actual_sum += acc * w
        expected_sum += float(b["accuracy"]) * w
    if weight_sum <= 0:
        return None
    evidence = "moderate" if weight_sum >= 30 else "weak"
    return _finish(
        metric, actual_sum / weight_sum, expected_sum / weight_sum, int(weight_sum), evidence, "lifetime average", None
    )


def _headline(m: dict[str, Any], bracket_label: str) -> str:
    unit = "" if m["key"] in ("accuracy",) else " per match"
    word = "better" if m["delta_pct"] > 0 else "worse"
    return (
        f"{m['label']}: you average {m['you_fmt']}{unit} vs {m['expected_fmt']} typical at {bracket_label} "
        f"on the same heroes ({abs(m['delta_pct']) * 100:.0f}% {word})."
    )


def _hero_rows(
    games: Sequence[Row],
    baseline: Mapping[int, Mapping[str, Any]],
    names: Mapping[int, str],
    icons: Mapping[int, str] | None = None,
    top: int = 5,
) -> list[dict[str, Any]]:
    icons = icons or {}
    by_hero: dict[int, list[Row]] = defaultdict(list)
    for g in games:
        by_hero[g["hero_id"]].append(g)
    rows: list[dict[str, Any]] = []
    for hero_id, gs in sorted(by_hero.items(), key=lambda kv: -len(kv[1])):
        b = baseline.get(hero_id)
        if len(gs) < MIN_GAMES_FOR_HERO_ROW or not b:
            continue
        deltas: list[tuple[float, Metric]] = []
        for m in METRICS:
            if m.game_field is None or b.get(m.key) in (None, 0):
                continue
            actual = _mean(float(g.get(m.game_field) or 0) for g in gs)
            exp = float(b[m.key])
            delta = (exp - actual) / exp if m.lower_is_better else (actual - exp) / exp
            deltas.append((delta, m))
        if not deltas:
            continue
        worst = min(deltas, key=lambda d: d[0])
        best = max(deltas, key=lambda d: d[0])
        wins = sum(1 for g in gs if did_win(g))
        rows.append(
            {
                "hero_id": hero_id,
                "name": names.get(hero_id, f"Hero {hero_id}"),
                "icon": icons.get(hero_id),
                "games": len(gs),
                "win_rate": wins / len(gs),
                "baseline_win_rate": b["win_rate"],
                "worst": {"key": worst[1].key, "label": worst[1].label, "delta_pct": round(worst[0], 4)},
                "best": {"key": best[1].key, "label": best[1].label, "delta_pct": round(best[0], 4)},
            }
        )
        if len(rows) >= top:
            break
    return rows


def _kda(kills: float, deaths: float, assists: float) -> float:
    """(kills + assists) per death, counting a deathless game as one death."""
    return (kills + assists) / max(deaths, 1.0)


def _hero_card_inputs(
    games: Sequence[Row],
    hero_stats: Sequence[Row],
    baseline: Mapping[int, Mapping[str, Any]],
    names: Mapping[int, str],
    icons: Mapping[int, str],
    limit: int = HERO_CARD_LIMIT,
) -> list[dict[str, Any]]:
    """Everything a per-hero report card needs: the player's games on one hero against that hero's baseline.

    The maths is the same as the overall report, just limited to one hero, so a hero's card never disagrees
    with the overall one about how a metric is measured. Fewer games means weaker evidence, and the card
    grades say so instead of guessing.
    """
    by_hero: dict[int, list[Row]] = defaultdict(list)
    for g in games:
        by_hero[g["hero_id"]].append(g)
    stats_by_hero: dict[Any, list[Row]] = defaultdict(list)
    for hs in hero_stats:
        stats_by_hero[hs.get("hero_id")].append(hs)

    out: list[dict[str, Any]] = []
    for hero_id, gs in sorted(by_hero.items(), key=lambda kv: -len(kv[1])):
        b = baseline.get(hero_id)
        if len(gs) < MIN_GAMES_FOR_HERO_CARD or not b:
            continue
        metrics: list[dict[str, Any]] = []
        for m in METRICS:
            if m.key == "accuracy":
                res = _accuracy_metric(stats_by_hero.get(hero_id, []), baseline)
            else:
                res = _history_metric(m, gs, baseline)
            if res:
                for key in ("tip", "priority"):  # the overall report carries these; a card does not need them
                    res.pop(key, None)
                metrics.append(res)
        if not metrics:
            continue
        wins = sum(1 for g in gs if did_win(g))
        out.append(
            {
                "hero_id": hero_id,
                "name": names.get(hero_id, f"Hero {hero_id}"),
                "icon": icons.get(hero_id),
                "games": len(gs),
                "wins": wins,
                "win_rate": wins / len(gs),
                "expected_win_rate": b["win_rate"],
                "kda": _kda(
                    _mean(float(g.get("player_kills") or 0) for g in gs),
                    _mean(float(g.get("player_deaths") or 0) for g in gs),
                    _mean(float(g.get("player_assists") or 0) for g in gs),
                ),
                "expected_kda": _kda(b["kills"], b["deaths"], b["assists"]),
                "metrics": metrics,
            }
        )
        if len(out) >= limit:
            break
    return out


def _recent_rows(
    games: Sequence[Row], names: Mapping[int, str], icons: Mapping[int, str], limit: int = 30
) -> list[dict[str, Any]]:
    return [
        {
            "match_id": g.get("match_id"),
            "hero_id": g["hero_id"],
            "name": names.get(g["hero_id"], f"Hero {g['hero_id']}"),
            "icon": icons.get(g["hero_id"]),
            "win": did_win(g),
            "kills": int(g.get("player_kills") or 0),
            "deaths": int(g.get("player_deaths") or 0),
            "assists": int(g.get("player_assists") or 0),
            "minutes": round((g.get("match_duration_s") or 0) / 60),
            "ranked": g.get("match_mode") == 4,
            "start_time": g.get("start_time"),
        }
        for g in games[:limit]
    ]


# --------------------------------------------------------------------------- public entry point


def build_report(
    *,
    history: Sequence[Row],
    hero_stats: Sequence[Row],
    baseline_rows: Sequence[Row],
    hero_names: Mapping[int, str],
    hero_icons: Mapping[int, str] | None = None,
    bracket_label: str,
    baseline_days: int = 30,
    max_matches: int = 100,
    min_duration_s: int = 1500,
    max_duration_s: int = 2700,
) -> dict[str, Any]:
    """Compare a player's recent games with rank-bracket baselines and return a report."""
    baseline = baseline_by_hero(baseline_rows)
    candidates = select_games(
        history, max_matches=max_matches, min_duration_s=min_duration_s, max_duration_s=max_duration_s
    )
    games = [g for g in candidates if g.get("hero_id") in baseline]
    excluded = len(candidates) - len(games)

    if len(games) < MIN_GAMES_FOR_REPORT:
        raise NotEnoughData(
            f"Only {len(games)} usable game(s) found (need at least {MIN_GAMES_FOR_REPORT}). "
            "Games are used only if they are unranked or ranked normal-mode matches inside the match-length "
            "window, on heroes with enough rank-bracket data. The API may also not have all of this "
            "player's matches yet."
        )

    metrics: list[dict[str, Any]] = []
    for m in METRICS:
        res = _accuracy_metric(hero_stats, baseline) if m.key == "accuracy" else _history_metric(m, games, baseline)
        if res:
            res["headline"] = _headline(res, bracket_label)
            metrics.append(res)

    focus = sorted((m for m in metrics if m["status"] in ("major", "gap")), key=lambda m: -m["priority"])[:3]
    strengths = sorted((m for m in metrics if m["status"] == "strength"), key=lambda m: -m["delta_pct"])[:2]
    metrics.sort(key=lambda m: -m["priority"])

    icons = hero_icons or {}
    wins = sum(1 for g in games if did_win(g))
    expected_wr = _mean(baseline[g["hero_id"]]["win_rate"] for g in games)
    kda = _kda(
        _mean(float(g.get("player_kills") or 0) for g in games),
        _mean(float(g.get("player_deaths") or 0) for g in games),
        _mean(float(g.get("player_assists") or 0) for g in games),
    )
    expected_kda = _kda(
        _mean(baseline[g["hero_id"]]["kills"] for g in games),
        _mean(baseline[g["hero_id"]]["deaths"] for g in games),
        _mean(baseline[g["hero_id"]]["assists"] for g in games),
    )

    notes = [
        f"Baselines are averages for players in {bracket_label}-bracket matches over the last {baseline_days} days, "
        "limited to the same match-length window and the same heroes you played.",
        "Gaps are starting points, not verdicts. Replay-level analysis (positioning, aim, movement) would be the next layer.",
    ]
    if len(games) < 20:
        notes.append(f"Only {len(games)} games matched, so treat smaller gaps as hints rather than conclusions.")
    if excluded:
        notes.append(f"{excluded} game(s) on heroes without enough baseline data were left out.")
    if any(m["key"] == "accuracy" for m in metrics):
        notes.append("Accuracy is a lifetime average per hero, not limited to your recent games.")

    return {
        "window": {
            "games_used": len(games),
            "games_available": len(history),
            "games_excluded_no_baseline": excluded,
            "min_minutes": round(min_duration_s / 60),
            "max_minutes": round(max_duration_s / 60),
            "baseline_days": baseline_days,
        },
        "overview": {
            "games": len(games),
            "wins": wins,
            "win_rate": wins / len(games),
            "expected_win_rate": expected_wr,
            "kda": kda,
            "expected_kda": expected_kda,
        },
        "focus": focus,
        "strengths": strengths,
        "metrics": metrics,
        "heroes": _hero_rows(games, baseline, hero_names, icons),
        "hero_metrics": _hero_card_inputs(games, hero_stats, baseline, hero_names, icons),
        "recent": _recent_rows(games, hero_names, icons),
        "notes": notes,
    }
