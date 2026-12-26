"""`<state>/guards.json`: which guards the user accepted, and the check before a Bash call (#119).

Per pitfall name: `status` (`active`, `off`, or
`candidate` once a changed pattern was noticed), `sha` (of the accepted pattern), `t` (when it
became active), `windows` (the times it was active, which a replay leaves out), the `replay`
counts it was accepted with, and how often it denied a command and how often that command was sent
again. Never a command, an error text or the pattern itself."""

import json
import os
import sys
import time
from collections.abc import Callable
from typing import Any

from juno import config
from juno.adapters import fs, patternrun, store, topicsio
from juno.adapters.vaultview import DiskVault
from juno.core import guards, guardview, sessionkey, topics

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

    def change(records: dict[str, guards.Record]) -> None:
        old = records.pop(row.key, {})
        records[row.name] = {
            "status": guards.ACTIVE,
            "sha": guards.sha(row.pattern),
            "t": stamp,
            "windows": [*closed(old, stamp), [stamp, None]][-WINDOWS:],
            "replay": replay,
            "denied": 0,
            "resent": 0,
        }

    update(cfg, change)


def turn_off(cfg: config.Config, row: guards.Row, now: float | None = None) -> None:
    stamp = round(time.time() if now is None else now, 3)

    def change(records: dict[str, guards.Record]) -> None:
        record = records.get(row.key)
        if record is not None:
            record.update(status=guards.OFF, windows=closed(record, stamp))

    update(cfg, change)


def close_changed(cfg: config.Config, preset: str, now: float) -> None:
    """A guard whose pattern changed denies nothing: end its active time, so that the calls from
    here on count in a replay of the new pattern."""
    records = load(cfg)
    if not any(r.get("status") == guards.ACTIVE for r in records.values()):
        return
    changed = {
        row.key
        for row in guards.rows(pitfalls_text(cfg), records, preset)
        if row.status != guards.ACTIVE and row.record.get("status") == guards.ACTIVE
    }

    def change(fresh: dict[str, guards.Record]) -> None:
        for key in changed & set(fresh):
            if fresh[key].get("sha") == records[key].get("sha"):
                fresh[key].update(status=guards.CANDIDATE, windows=closed(fresh[key], now))

    if changed:
        update(cfg, change)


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


def marker(cfg: config.Config, sid: object, agent: object, command: str) -> str | None:
    """Says that this session and agent was already told about this very command. Not under the
    `<sid>.<who>.` prefix of the topic markers, which a compact clears."""
    key = sessionkey.key(sid)
    if key is None:
        return None
    name = f"{key}.guard-{topics.who(agent)}.{guards.identical(command)}"
    return os.path.join(store.state_dir(cfg, "topics"), name)


def matching(
    live: list[tuple[str, topics.Entry]], command: str
) -> tuple[list[tuple[str, topics.Entry]], str]:
    """The guards that match the command, and the first error of those that could not tell."""
    view = guardview.blank(command)
    hits: list[tuple[str, topics.Entry]] = []
    failed = ""
    for key, entry in live:
        try:
            if patternrun.found(entry[6], view):
                hits.append((key, entry))
        except Exception as exc:
            failed = failed or f"guard {entry[0]} skipped ({type(exc).__name__})"
    return hits, failed


def refusal(cfg: config.Config, payload: dict[str, Any]) -> str:
    """Why this Bash call is denied, or "" to let it run. The identical command runs the second
    time, so a wrong guard costs one call. Without a session id or a writable state dir nothing
    could remember the first time, so nothing is denied."""
    tool_in = payload.get("tool_input")
    command = tool_in.get("command") if isinstance(tool_in, dict) else None
    records = load(cfg)
    if not isinstance(command, str) or not any(
        r.get("status") == guards.ACTIVE for r in records.values()
    ):
        return ""
    live = guards.live(topicsio.index(cfg), records)
    if not live:
        return ""
    hits, failed = matching(live, command)
    if failed:
        sys.stderr.write(f"Juno: {failed}\n")
    if not hits or not pitfalls_text(cfg):
        return ""
    told = marker(cfg, payload.get("session_id"), payload.get("agent_id"), command)
    if told is None:
        return ""
    keys = [key for key, _ in hits]
    if not topicsio.claim(told):
        if topicsio.claim(told + ".again"):
            count(cfg, keys, "resent")
        return ""
    count(cfg, keys, "denied")
    return guards.reason([e[3] for _, e in hits], cfg.get_int("caps", "hook_output_chars"))
