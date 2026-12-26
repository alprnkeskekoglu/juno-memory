"""`<state>/guards.json`: which guards the user accepted, and the check before a Bash call (#119).

Per pitfall name: `status` (`active`, `off`, or `candidate` once a changed line was noticed), `sha`
and `text` (hashes of the accepted pattern and lesson), `t` (when it became active), `used` (when
the user's words last served, for an acceptance or `off`), `windows` (the times it was active,
which a replay leaves out), `back` (a write ended it, `juno undo` may bring it back), the `replay`
counts it was accepted with, and
counts: commands it `denied`, denied ones that were `resent`,
and commands that `passed` because it had denied often enough. Never a command, an error text or
the pattern itself."""

import contextlib
import copy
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
from juno.core import guardrecord, guards, guardview, sessionkey, topics

FILE = "guards.json"
VERSION = 1
WINDOWS = 20
LOCK_SECONDS = 0.2


def path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, FILE)


def load(cfg: config.Config) -> dict[str, guards.Record]:
    """The records by pitfall name; a missing or broken file has none, so nothing is denied."""
    data = store.read_json_dict(path(cfg))
    found = data.get("guards")
    if data.get("v") != VERSION or not isinstance(found, dict):
        return {}
    return {k: guardrecord.clean(v) for k, v in found.items() if isinstance(v, dict)}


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
        before = copy.deepcopy(records)
        change(records)
        if records == before:
            return
        text = json.dumps({"v": VERSION, "guards": records}, indent=1, sort_keys=True) + "\n"
        fs.atomic_write(path(cfg), text.encode("utf-8"), 0o600)


def activate(
    cfg: config.Config, row: guards.Row, replay: dict[str, int], now: float | None = None
) -> None:
    stamp = round(time.time() if now is None else now, 3)

    def change(records: dict[str, guards.Record]) -> None:
        old = records.get(row.name) or {}
        records[row.name] = {
            "status": guards.ACTIVE,
            "sha": guards.sha(row.pattern),
            "text": guards.sha(row.text),
            "t": stamp,
            "used": stamp,
            "windows": [*guardrecord.closed(old, stamp), [stamp, None]][-WINDOWS:],
            "replay": replay,
            "denied": 0,
            "resent": 0,
            "passed": 0,
        }

    update(cfg, change)


def turn_off(cfg: config.Config, row: guards.Row, now: float | None = None) -> None:
    stamp = round(time.time() if now is None else now, 3)

    update(cfg, lambda records: guardrecord.off(records, row, stamp))


def change_all(
    cfg: config.Config, change: Callable[[guardrecord.Records], guardrecord.Records]
) -> None:
    """Write the records back only when `change` changed them."""

    def apply(fresh: dict[str, guards.Record]) -> None:
        new = change(fresh)
        fresh.clear()
        fresh.update(new)

    records = load(cfg)
    if records and change(records) != records:
        update(cfg, apply)


def sync(cfg: config.Config, now: float) -> None:
    """End the acceptance of every line that changed by hand or is gone, so that the calls from
    here on count in a replay. A missing, hidden or unreadable file says nothing about its lines."""
    view = DiskVault(cfg)
    text = view.readable(topics.PITFALLS_FILE)
    if not text or view.hidden(topics.PITFALLS_FILE, text):
        return
    lines = guards.lines(text, cfg.get_str("language", "preset"))
    change_all(cfg, lambda records: guardrecord.settle(records, lines, now))


def follow(cfg: config.Config, before: str, after: str, undo: bool = False) -> list[str]:
    """After a write of Juno to pitfalls.md: end the acceptance of each lesson or pattern it
    changed, and say so. The file is written by then, so the write stands whatever happens; an
    acceptance that could not be ended counts for no line that differs from it."""
    try:
        preset = cfg.get_str("language", "preset")
        old, new = guards.lines(before, preset), guards.lines(after, preset)
        now = round(time.time(), 3)

        def change(records: guardrecord.Records) -> guardrecord.Records:
            return guardrecord.after_write(records, old, new, now, undo)

        records = load(cfg)
        notes = guardrecord.notes(records, change(records), old, new)
        change_all(cfg, change)
        return notes
    except Exception as exc:
        store.log_error(cfg, "guards", exc)
        return []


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
            count(cfg, [row.name for row in hits], "resent")
        return Outcome()
    limit = cfg.get_int("caps", "hook_output_chars")
    lessons = list(dict.fromkeys(row.text for row in hits))
    left = [row.name for row in hits if take_denial(cfg, sid, agent, row.name)]
    if left:
        count(cfg, left, "denied")
        return Outcome(denied=guards.reason(lessons, limit))
    with contextlib.suppress(OSError):
        os.unlink(told)  # it was not denied, so sending it again is no second try
    count(cfg, [row.name for row in hits], "passed")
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
