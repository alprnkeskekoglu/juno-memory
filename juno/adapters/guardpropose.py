"""The session-end run proposes a guard for a mistake that keeps coming back (#119).

`<state>/guard-errors.json` counts how often each error (`core/errorkey`, a hash) was seen per
session in the last 30 days. When a failed command of this segment shows an error for the third
time and matches the guard of a pitfall that is not accepted yet, one pending item is queued in
the rule queue. It lists past commands the guard would have matched, redacted and shortened: the
only place that keeps command text, until the item is decided."""

import json
import os
import time
from collections import Counter
from collections.abc import Sequence
from typing import Any

from juno import config
from juno.adapters import fs, guardio, guardreplayio, patternrun, queues, store
from juno.core import candidates, errorkey, guardrecord, guardreplay, guards, guardview
from juno.core.guardreplay import FAILED, SUCCEEDED
from juno.core.ledger import Segment

FILE = "guard-errors.json"
VERSION = 1
SIGHTINGS = 3
DAYS = 30
KEEP = 500
SESSIONS = 50
PER_RUN = 2
REPLAY_SECONDS = 15
HINTS = 3
HINT = (
    "Errors that came back three times or more, with a command that had them. If the command text "
    'itself shows the mistake, give the pitfall about it (an existing line or a new one) a "guard":'
)
DAY = 86400

Failure = tuple[str, str]  # (command as typed, output)


def path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, FILE)


def sightings(
    cfg: config.Config, seg: Segment, now: float, failures: Sequence[Failure] = ()
) -> dict[str, int]:
    """Take over this session's counts; how often each error was seen in all sessions. The hook
    counted the session's failures, subagents included; the transcript of the segment counts too,
    in case its text reads differently from the hook's. The higher number of a session stays, so
    a second run over it changes nothing."""
    counted = Counter(errorkey.of(out) for _, out in failures if guardreplay.ran(out))
    counted |= seg.fail_keys
    counted.pop("", None)
    if not counted:
        return {}
    store.state_dir(cfg)
    with fs.locked(path(cfg) + ".lock", 2.0):
        data = store.read_json_dict(path(cfg))
        raw = data.get("errors") if data.get("v") == VERSION else None
        errors = {
            k: {"t": v["t"], "by": tallies(v["by"])}
            for k, v in (raw if isinstance(raw, dict) else {}).items()
            if isinstance(v, dict)
            and isinstance(v.get("by"), dict)
            and guardrecord.is_time(v.get("t"))
            and now - v["t"] <= DAYS * DAY
        }
        for key, count in counted.items():
            by = errors.get(key, {}).get("by", {})
            by[seg.seg8] = max(count, by.pop(seg.seg8, 0))
            errors[key] = {"t": now, "by": dict(list(by.items())[-SESSIONS:])}
        newest = sorted(errors, key=lambda k: errors[k]["t"])[-KEEP:]
        errors = {k: errors[k] for k in newest}
        text = json.dumps({"v": VERSION, "errors": errors}, indent=1) + "\n"
        fs.atomic_write(path(cfg), text.encode("utf-8"), 0o600)
    return {k: sum(v["by"].values()) for k, v in errors.items()}


def tallies(by: dict[str, Any]) -> dict[str, int]:
    return {k: v for k, v in by.items() if guardrecord.is_count(v)}


def repeated(failures: list[Failure], seen: dict[str, int]) -> list[str]:
    return [
        command
        for command, output in failures
        if guardreplay.ran(output) and seen.get(errorkey.of(output), 0) >= SIGHTINGS
    ]


def item_of(
    cfg: config.Config, seg: Segment, row: guards.Row, commands: list[str], now: float
) -> candidates.Item:
    result = guardreplayio.replay(cfg, row, samples=True, seconds=REPLAY_SECONDS)
    kept = result.tally.samples
    shown = [*kept.get(FAILED, []), *kept.get(SUCCEEDED, [])]
    if not shown:  # the transcripts are gone or elsewhere
        shown = [guardreplayio.sample(cfg, c) for c in commands[: guardreplay.SAMPLES]]
    return {
        "id": candidates.guard_id(row.name, guards.sha(row.pattern)),
        "kind": candidates.GUARD_KIND,
        "pitfall": row.name,
        "sha": guards.sha(row.pattern),
        "scope": row.name,
        "rule": f"deny once what matches {row.pattern}",
        "lesson": row.text,
        "commands": shown,
        "failed": result.counts[FAILED],
        "succeeded": result.counts[SUCCEEDED],
        "ready": not result.why,
        "why": "; ".join(result.why),
        "partial": result.partial,
        "source": "session-end",
        "sid": seg.sid,
        "seg8": seg.seg8,
        "t": now,
        "status": "pending",
    }


def propose(
    cfg: config.Config, seg: Segment, failures: list[Failure], now: float | None = None
) -> int:
    """Queue or refresh the proposals; how many are new."""
    now = time.time() if now is None else now
    preset = cfg.get_str("language", "preset")
    commands = repeated(failures, sightings(cfg, seg, now, failures))
    guardio.sync(cfg, now)
    queue = queues.read(cfg, queues.RULES)
    if not commands and not any(candidates.is_guard(i) for i in candidates.pending(queue)):
        return 0
    records = guardio.load(cfg)
    rows = guards.rows(guardio.pitfalls_text(cfg), records, preset)
    off = {r.get("sha") for r in records.values() if r.get("status") == guards.OFF}
    current = {candidates.guard_id(r.name, guards.sha(r.pattern)) for r in rows}
    items: list[candidates.Item] = []
    for row in rows:
        if len(items) >= PER_RUN or not proposable(row, off):
            continue
        if candidates.was_decided(queue, guards.sha(row.pattern)):
            continue
        hits = [c for c in commands if patternrun.quietly(row.pattern, guardview.blank(c))]
        if hits:
            items.append(item_of(cfg, seg, row, hits, now))

    def change(queue: list[candidates.Item]) -> int:
        queue[:] = candidates.prune(queue, now)
        for item in candidates.pending(queue):
            if candidates.is_guard(item) and item["id"] not in current:
                item.update(status="gone", decided_t=now)  # reworded, changed or removed
        return sum(candidates.add_guard(queue, item) for item in items)

    queued: int = queues.update(cfg, queues.RULES, change)
    return queued


def hint(cfg: config.Config, seg: Segment, failures: list[Failure]) -> str:
    """For the session-end model: errors seen three times whose command no guard matches yet. It is
    the way a pitfall without a guard gets one; the model writes the pattern, `propose` then queues
    it. The text is redacted like a sample."""
    commands = {}
    seen = sightings(cfg, seg, time.time(), failures)
    patterns: list[str] | None = None
    for command, output in reversed(failures):
        key = errorkey.of(output)
        if key in commands or not repeated([(command, output)], seen):
            continue
        if patterns is None:
            preset = cfg.get_str("language", "preset")
            rows = guards.rows(guardio.pitfalls_text(cfg), {}, preset)
            patterns = [r.pattern for r in rows if r.status != guards.INVALID]
        view = guardview.blank(command)
        if any(patternrun.quietly(pattern, view) for pattern in patterns):
            continue
        said = guardreplayio.sample(cfg, output.strip().splitlines()[-1])
        commands[key] = f"- {said} · command: {guardreplayio.sample(cfg, command)}"
        if len(commands) >= HINTS:
            break
    return "\n".join([HINT, *commands.values()]) if commands else ""


def proposable(row: guards.Row, off: set[str | None]) -> bool:
    """Not one the user already turned off, also with another wording of its lesson."""
    return row.status == guards.CANDIDATE and guards.sha(row.pattern) not in off


def settle(cfg: config.Config, row: guards.Row) -> None:
    """The guard was accepted: its pending proposal is done and drops its command text."""
    cid = candidates.guard_id(row.name, guards.sha(row.pattern))
    if not any(i["id"] == cid for i in queues.pending(cfg, queues.RULES)):
        return

    def change(queue: list[candidates.Item]) -> None:
        queues.mark([i for i in queue if i["id"] == cid], "accepted")

    queues.update(cfg, queues.RULES, change)
