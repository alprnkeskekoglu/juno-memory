"""A line per injected topic, knowledge, procedure or pitfall item, so `juno doctor` can list the
ones fired most often in the last week (a noisy trigger shows up there)."""

import contextlib
import json
import os
import time
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Any

from juno import config
from juno.adapters import fs, store
from juno.core import jsonl, trigshape

FIRES_FILE = "topic-fires.jsonl"
DAY = 86400
DAYS = 7
SHOWN = 5
PRUNE_BYTES = 256 * 1024
LINE_KEY = 8  # characters of a line key: enough to tell the lines of one file apart


def path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, FIRES_FILE)


def every_row(cfg: config.Config) -> list[dict[str, Any]]:
    """The whole log: injected items and those an arm withheld (#127)."""
    found: list[dict[str, Any]] = []
    for line in jsonl.rows(store.read_text(path(cfg))):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if (
            isinstance(row, dict)
            and isinstance(row.get("t"), int | float)
            and isinstance(row.get("name"), str)
        ):
            found.append(row)
    return found


def rows(cfg: config.Config) -> list[dict[str, Any]]:
    """The items that were injected."""
    return [r for r in every_row(cfg) if not r.get("withheld")]


def record(
    cfg: config.Config,
    name: str,
    trigger: str = "",
    agent: str = "main",
    sid: str = "",
    now: float | None = None,
    *,
    hook: str = "",
    agent_id: str = "",
    cwd: str = "",
    weak: bool = False,
    withheld: str = "",
    lines: Sequence[str] | None = None,
) -> None:
    """Append one fire, with the hook, the subagent's id and the cwd that caused it; a state dir
    that cannot be written never fails the hook. `withheld`: the arm that kept the item back;
    `lines`: the keys of the lines a knowledge block showed (`core/linekey`), no text."""
    stamp = time.time() if now is None else now
    row = {"t": round(stamp, 3), "name": name, "trigger": trigger, "agent": agent, "sid": sid}
    row |= {"hook": hook, "agent_id": agent_id[:64], "cwd": cwd[:300]}
    if weak:
        row["weak"] = True  # a procedure fired on one plain word: no sign of use (#73)
    if withheld:
        row["withheld"] = withheld
    if lines is not None:
        row["lines"] = [k[:LINE_KEY] for k in lines]
    data = (json.dumps(row) + "\n").encode()
    with contextlib.suppress(OSError):
        store.state_dir(cfg)
        fd = os.open(path(cfg), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, data)
            big = os.fstat(fd).st_size > PRUNE_BYTES
        finally:
            os.close(fd)
        if big:
            keep = [r for r in every_row(cfg) if r["t"] >= stamp - DAYS * DAY]
            text = "".join(json.dumps(r) + "\n" for r in keep)
            fs.atomic_write(path(cfg), text.encode(), 0o600)


def top(
    cfg: config.Config, now: float | None = None, days: int = DAYS, limit: int = SHOWN
) -> list[tuple[str, int]]:
    cutoff = (time.time() if now is None else now) - days * DAY
    counts = Counter(r["name"] for r in rows(cfg) if r["t"] >= cutoff)
    return sorted(counts.items(), key=lambda p: (-p[1], p[0]))[:limit]


def noisy(
    cfg: config.Config,
    threshold: int,
    now: float | None = None,
    days: int = DAYS,
    keep: Callable[[dict[str, Any]], bool] | None = None,
) -> list[tuple[str, int, str]]:
    """Names fired more than `threshold` times in the window, with their most frequent trigger
    ('' for rows written before triggers were logged). `keep` drops the rows that no longer speak
    about the item (`core/firelive.py`); it is asked only about names over the threshold."""
    cutoff = (time.time() if now is None else now) - days * DAY
    recent = [r for r in rows(cfg) if r["t"] >= cutoff]
    if keep is not None:
        every = Counter(r["name"] for r in recent)
        recent = [r for r in recent if every[r["name"]] > threshold and keep(r)]
    counts: Counter[str] = Counter()
    triggers: dict[str, Counter[str]] = {}
    for row in recent:
        counts[row["name"]] += 1
        raw = row.get("trigger")
        if isinstance(raw, str):
            triggers.setdefault(row["name"], Counter()).update(t for t in raw.split(", ") if t)
    found: list[tuple[str, int, str]] = []
    for name, count in sorted(counts.items(), key=lambda p: (-p[1], p[0])):
        if count > threshold:
            seen: Counter[str] = triggers.get(name, Counter())
            # On a tie the plain word is the one to blame, and to drop.
            top = min(seen, key=lambda t: (-seen[t], not trigshape.plain(t), t), default="")
            found.append((name, count, top))
    return found


def weak_triggers(
    cfg: config.Config, name: str, now: float | None = None, days: int = DAYS
) -> set[str]:
    """The triggers of `name` that fired in the window only in generic company: every trigger
    the row matched is `trigshape.vague` (a plain word, and for knowledge a bare directory or a
    hyphenated name). Doctor drops them all from its narrowing hint, not only the top one (#80).
    Rows written before triggers were logged say nothing."""
    cutoff = (time.time() if now is None else now) - days * DAY
    found: set[str] = set()
    for row in rows(cfg):
        raw = row.get("trigger")
        if row["name"] != name or row["t"] < cutoff or not isinstance(raw, str):
            continue
        matched = [t for t in raw.split(", ") if t]
        if matched and all(trigshape.vague(name, t) for t in matched):
            found.update(matched)
    return found
