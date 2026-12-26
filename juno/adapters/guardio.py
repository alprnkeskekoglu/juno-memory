"""`<state>/guards.json`: which guards the user accepted, and the check before a Bash call (#119).

Per pitfall name: `status` (`active`, `off`, or `candidate` once a changed pattern was noticed),
`sha` (of the accepted pattern), `t` (when it became active), `windows` (the times it was active,
which a replay leaves out), the `replay` counts it was accepted with, `beside` (other pitfalls that
held the same pattern meanwhile), and counts: commands it `denied`, denied ones that were `resent`,
and commands that `passed` because it had denied often enough. Never a command, an error text or
the pattern itself."""

import contextlib
import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from juno import config
from juno.adapters import fs, itemgate, patternrun, store, topicsio
from juno.adapters.vaultview import DiskVault
from juno.core import guards, guardview, sessionkey, topics

FILE = "guards.json"
VERSION = 1
WINDOWS = 20
BESIDE = 50
LOCK_SECONDS = 0.2


def path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, FILE)


def load(cfg: config.Config) -> dict[str, guards.Record]:
    """The records by pitfall name; a missing or broken file has none, so nothing is denied."""
    data = store.read_json_dict(path(cfg))
    found = data.get("guards")
    if data.get("v") != VERSION or not isinstance(found, dict):
        return {}
    return {str(k): v for k, v in found.items() if isinstance(v, dict)}


def pitfalls_text(cfg: config.Config) -> str:
    """pitfalls.md, "" when it is private, archived or retired."""
    view = DiskVault(cfg)
    text = view.read(topics.PITFALLS_FILE)
    return "" if view.hidden(topics.PITFALLS_FILE, text) else text


def update(
    cfg: config.Config,
    change: Callable[[dict[str, guards.Record]], None],
    timeout: float = 2.0,
) -> None:
    """Change the records under the file's lock. Raises TimeoutError when it stays busy."""
    store.state_dir(cfg)
    with fs.locked(path(cfg) + ".lock", timeout):
        records = load(cfg)
        change(records)
        text = json.dumps({"v": VERSION, "guards": records}, indent=1, sort_keys=True) + "\n"
        fs.atomic_write(path(cfg), text.encode("utf-8"), 0o600)


def activate(
    cfg: config.Config, row: guards.Row, replay: dict[str, int], now: float | None = None
) -> None:
    stamp = round(time.time() if now is None else now, 3)
    preset = cfg.get_str("language", "preset")
    others = guards.beside(guards.rows(pitfalls_text(cfg), {}, preset), row)

    def change(records: dict[str, guards.Record]) -> None:
        old = records.pop(row.key, {})
        records[row.name] = {
            "status": guards.ACTIVE,
            "sha": guards.sha(row.pattern),
            "t": stamp,
            "windows": [*closed(old, stamp), [stamp, None]][-WINDOWS:],
            "replay": replay,
            "beside": others,
            "denied": 0,
            "resent": 0,
            "passed": 0,
        }

    update(cfg, change)


def turn_off(cfg: config.Config, row: guards.Row, now: float | None = None) -> None:
    stamp = round(time.time() if now is None else now, 3)

    def change(records: dict[str, guards.Record]) -> None:
        record = records.get(row.key)
        if record is not None:
            record.update(status=guards.OFF, windows=closed(record, stamp))

    update(cfg, change)


def sync(cfg: config.Config, now: float) -> None:
    """Take over what changed in pitfalls.md since the guards were accepted. A guard with a changed
    pattern denies nothing: its active time ends, so that the calls from here on count in a replay
    of the new pattern. A pitfall that now holds an accepted pattern beside the accepted one is
    remembered: it must not inherit the acceptance when the other one goes."""
    records = load(cfg)
    if not guards.active_shas(records):
        return
    rows = guards.rows(pitfalls_text(cfg), records, cfg.get_str("language", "preset"))
    changed = {
        row.key
        for row in rows
        if row.status != guards.ACTIVE and row.record.get("status") == guards.ACTIVE
    }
    others = {
        row.key: [n for n in guards.beside(rows, row) if n not in (row.record.get("beside") or [])]
        for row in rows
        if row.status == guards.ACTIVE
    }
    others = {key: names for key, names in others.items() if names}

    def change(fresh: dict[str, guards.Record]) -> None:
        for key in (changed | set(others)) & set(fresh):
            if fresh[key].get("sha") != records[key].get("sha"):
                continue
            if key in changed:
                fresh[key].update(status=guards.CANDIDATE, windows=closed(fresh[key], now))
            else:
                fresh[key]["beside"] = [*(fresh[key].get("beside") or []), *others[key]][-BESIDE:]

    if changed or others:
        update(cfg, change)


def after_write(cfg: config.Config) -> None:
    """`sync` for a verb that changed pitfalls.md; a busy state file waits for the session end."""
    with contextlib.suppress(OSError, TimeoutError):
        sync(cfg, time.time())


def windows(record: guards.Record) -> list[tuple[float, float | None]]:
    """The times the guard was active, the last one open while it still is."""
    found: list[tuple[float, float | None]] = []
    for item in record.get("windows") or []:
        if isinstance(item, list) and len(item) == 2 and isinstance(item[0], (int, float)):
            end = item[1] if isinstance(item[1], (int, float)) else None
            found.append((float(item[0]), end))
    return found


def closed(record: guards.Record, now: float) -> list[list[float]]:
    return [[start, now if end is None else end] for start, end in windows(record)]


def count(cfg: config.Config, keys: list[str], field: str) -> None:
    def change(records: dict[str, guards.Record]) -> None:
        for key in keys:
            if key in records:
                old = records[key].get(field)
                records[key][field] = (old if isinstance(old, int) else 0) + 1

    try:
        update(cfg, change, LOCK_SECONDS)
    except (OSError, TimeoutError) as exc:
        store.log_error(cfg, "guards", exc)


def marker(cfg: config.Config, sid: object, agent: object, name: str) -> str | None:
    """A file that remembers something about this session and agent: the hash of a command that was
    denied, or how often a guard denied. Not under the `<sid>.<who>.` prefix of the topic markers,
    which a compact clears."""
    key = sessionkey.key(sid)
    if key is None:
        return None
    return os.path.join(store.state_dir(cfg, "topics"), f"{key}.guard-{topics.who(agent)}.{name}")


def matching(entries: list[topics.Entry], command: str) -> tuple[set[str], str]:
    """The patterns that match the command, and why some could not tell. All of them together get
    one time limit."""
    view = guardview.blank(command)
    budget = patternrun.Budget()
    hits: set[str] = set()
    failed: list[str] = []
    for entry in entries:
        try:
            if budget.found(entry[6], view):
                hits.add(entry[6])
        except Exception as exc:
            failed.append(f"{entry[0]} skipped ({type(exc).__name__})")
    more = f" and {len(failed) - 1} more" if len(failed) > 1 else ""
    return hits, f"guard {failed[0]}{more}" if failed else ""


@dataclass(frozen=True)
class Outcome:
    denied: str = ""  # the reason, when the command must not run
    context: str = ""  # what to say about a command that runs


def check(cfg: config.Config, payload: dict[str, Any]) -> Outcome:
    """What the guards say about this Bash call. The identical command runs the second time, and a
    guard denies at most `DENIALS` commands per session and agent, so one that is wrong cannot stop
    the work, also when the command changes a little each time. Without a session id or a
    writable state dir nothing could remember the first time, so nothing is denied."""
    tool_in = payload.get("tool_input")
    command = tool_in.get("command") if isinstance(tool_in, dict) else None
    records = load(cfg)
    if not isinstance(command, str) or not guards.active_shas(records):
        return Outcome()
    entries = guards.candidates_in(topicsio.index(cfg), records)
    if not entries:
        return Outcome()
    patterns, failed = matching(entries, command)
    if failed:
        sys.stderr.write(f"Juno: {failed}\n")
        store.log_error(cfg, "guards", RuntimeError(failed))
    if not patterns:
        return Outcome()
    preset = cfg.get_str("language", "preset")
    hits = [
        row
        for row in guards.rows(pitfalls_text(cfg), records, preset, active=True)
        if row.pattern in patterns
    ]
    if not hits:
        return Outcome()
    sid, agent = payload.get("session_id"), payload.get("agent_id")
    told = marker(cfg, sid, agent, guards.identical(command))
    if told is None:
        return Outcome()
    if not topicsio.claim(told):
        if topicsio.claim(told + ".again"):
            count(cfg, [row.key for row in hits], "resent")
        return Outcome()
    limit = cfg.get_int("caps", "hook_output_chars")
    lessons = list(dict.fromkeys(row.text for row in hits))
    left = [row.key for row in hits if take_denial(cfg, sid, agent, row.key)]
    if left:
        count(cfg, left, "denied")
        return Outcome(denied=guards.reason(lessons, limit))
    with contextlib.suppress(OSError):
        os.unlink(told)  # it was not denied, so sending it again is no second try
    count(cfg, [row.key for row in hits], "passed")
    context = guards.reminder(lessons, limit)
    topicsio.failing_open(cfg, "note_shown", lambda: itemgate.note_shown(cfg, sid, context), None)
    return Outcome(context=context)


def take_denial(cfg: config.Config, sid: object, agent: object, key: str) -> bool:
    """Use up one of the denials a guard has in this session and agent."""
    for number in range(1, guards.DENIALS + 1):
        path = marker(cfg, sid, agent, f"{key}.{number}")
        if path is not None and topicsio.claim(path):
            return True
    return False
