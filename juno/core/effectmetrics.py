"""Metrics of the arms that withhold injected items (#127): what a session did, per side.

A session is one unit, its subagents' calls included. Every estimate is pooled: the sum over the
side's sessions, divided by its calls (`fail_rate`) or by its sessions. The interval resamples
whole sessions, because the calls of one session are not independent."""

import random
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from juno.core import arms

Outcome = dict[str, Any]
Pair = tuple[float, float]  # what was counted, and over how much

SMALL_CALLS = 20  # a rate over fewer calls is unstable: such sessions are reported apart
MIN_SESSIONS = 10  # per side: resampling fewer sessions gives an interval that means nothing
DRAWS = 2000
COVERAGE = 0.95
SIDES = ("on", "off")
CODES: dict[str, tuple[str, str]] = {  # code -> (counter, label)
    "fail_rate": ("fails", "failed calls per 100 calls"),
    "failure_repeats": ("repeats", "repeats of a failure class per session"),
    "user_corrections": ("cues", "user corrections per session"),
    "injected_chars": ("chars", "injected characters per session"),
}


def pair(code: str, unit: Mapping[str, Any]) -> Pair:
    value = float(unit.get(CODES[code][0]) or 0)
    return (100 * value, float(unit["calls"])) if code == "fail_rate" else (value, 1.0)


def pooled(pairs: Sequence[Pair]) -> float | None:
    over = sum(n for _, n in pairs)
    return sum(k for k, _ in pairs) / over if over else None


def bounds(values: list[float]) -> list[float] | None:
    if not values:
        return None
    values.sort()
    tail = (1 - COVERAGE) / 2
    last = len(values) - 1
    return [values[round(tail * last)], values[round((1 - tail) * last)]]


def intervals(sides: Mapping[str, Sequence[Pair]]) -> dict[str, list[float] | None]:
    """95% percentile intervals of each side's estimate and of `difference` (on minus off); none
    for a side with fewer than MIN_SESSIONS, nor for its difference."""
    sides = {s: p if len(p) >= MIN_SESSIONS else () for s, p in sides.items()}
    rng = random.Random(0)
    draws: dict[str, list[float]] = {"on": [], "off": [], "difference": []}
    for _ in range(DRAWS):
        got = {s: pooled(rng.choices(p, k=len(p))) if p else None for s, p in sides.items()}
        on, off = got["on"], got["off"]
        if on is not None:
            draws["on"].append(on)
        if off is not None:
            draws["off"].append(off)
        if on is not None and off is not None:
            draws["difference"].append(on - off)
    return {key: bounds(values) for key, values in draws.items()}


def units_of(name: str, rows: Mapping[str, Mapping[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """The sessions of each side that began under the arm, with their counts. One in which a
    recall prompt showed the arm's kind of item is kept apart by the caller."""
    found: dict[str, list[dict[str, Any]]] = {side: [] for side in SIDES}
    for row in rows.values():
        side = (row.get("arms") or {}).get(name)
        counts = (row.get("counters") or {}).get(name)
        if side in found and isinstance(counts, dict) and counts.get("whole"):
            found[side].append({**counts, "cues": row.get("cues"), "calls": counts.get("calls", 0)})
    return found


def effect(code: str, name: str, data: Mapping[str, Any]) -> Outcome:
    every = units_of(name, data.get("rows", {}))
    units = {s: [u for u in found if not u.get("recalled")] for s, found in every.items()}
    kept = {s: [u for u in found if u["calls"] >= SMALL_CALLS] for s, found in units.items()}
    small = {s: [u for u in found if u["calls"] < SMALL_CALLS] for s, found in units.items()}
    estimate: dict[str, dict[str, Any]] = {}
    for side, found in kept.items():
        estimate[side] = {c: pooled([pair(c, u) for u in found]) for c in CODES}
        for key in ("shown", "withheld"):
            estimate[side][key] = sum(int(u.get(key) or 0) for u in found)
    spread = intervals({s: [pair(code, u) for u in found] for s, found in kept.items()})
    on, off = estimate["on"][code], estimate["off"][code]
    return {
        "n": {s: len(found) for s, found in kept.items()},
        "stop_fired": False,
        "code": code,
        "estimate": estimate,
        "side_intervals": {s: spread[s] for s in SIDES},
        "recalled": {s: len(every[s]) - len(units[s]) for s in SIDES},
        "difference": None if on is None or off is None else on - off,
        "interval": spread["difference"],
        "small": {
            s: {"sessions": len(found), "fail_rate": pooled([pair("fail_rate", u) for u in found])}
            for s, found in small.items()
        },
    }


def metric(code: str) -> Callable[[str, Mapping[str, Any]], Outcome]:
    return lambda name, data: effect(code, name, data)


METRICS = {code: metric(code) for code in CODES}


def shown(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def between(interval: Sequence[float] | None) -> str:
    return "no interval" if not interval else f"95% {interval[0]:.2f} to {interval[1]:.2f}"


def lines(outcome: Mapping[str, Any], min_n: object) -> list[str]:
    """The report of one arm: each side, the difference with its interval, and what it allows."""
    code = outcome.get("code")
    if code not in CODES:
        return []
    out: list[str] = []
    for side in SIDES:
        est = outcome["estimate"][side]
        rest = ", ".join(f"{label} {shown(est[c])}" for c, (_, label) in CODES.items() if c != code)
        out.append(
            f"{side}: {outcome['n'][side]} sessions, {CODES[code][1]} {shown(est[code])} "
            f"({between(outcome['side_intervals'][side])}); {rest}; "
            f"{est['shown']} items shown, {est['withheld']} withheld"
        )
    interval = outcome.get("interval")
    out.append(
        f"difference (on minus off): {shown(outcome.get('difference'))} ({between(interval)}); "
        + verdict(outcome, min_n)
    )
    small = outcome["small"]
    out.append(
        f"under {SMALL_CALLS} tool calls, not counted above: "
        + ", ".join(
            f"{side} {small[side]['sessions']} sessions "
            f"(failed calls per 100 {shown(small[side]['fail_rate'])})"
            for side in SIDES
        )
    )
    recalled = outcome.get("recalled") or {}
    if any(recalled.values()):
        out.append(
            "left out, a recall prompt showed the withheld kind: "
            + ", ".join(f"{side} {recalled.get(side, 0)} sessions" for side in SIDES)
        )
    return out


def verdict(outcome: Mapping[str, Any], min_n: object) -> str:
    interval = outcome.get("interval")
    if arms.short_of(min_n, outcome.get("n")):
        return f"no conclusion: min_n is {min_n} sessions per side"
    if not interval:
        return f"no conclusion: an interval needs {MIN_SESSIONS} sessions per side"
    if interval[0] <= 0 <= interval[1]:
        return "the interval includes zero"
    return "the interval excludes zero"
