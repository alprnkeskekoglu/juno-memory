"""`<state>/procedure-candidates.json` (0600): the flows waiting to repeat (`core/proccandidate`).

Written by the session-end run and pruned by the weekly report. Never copied to the vault, shown
to a model or exported; `juno procedures candidates` lists them for the user."""

import json
import os
import time
from collections.abc import Callable

from juno import config
from juno.adapters import fs, ledgerio, store
from juno.core import proccandidate as pc
from juno.core import procmatch

FILE = "procedure-candidates.json"
VERSION = 1
MAX_BYTES = 1024 * 1024
WORK = frozenset({"prompt", "tool", "stop", "fail"})  # ledger events of someone at work


def path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, FILE)


def day_of(stamp: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(stamp))


def worked_day(cfg: config.Config, sid: str, now: float) -> str:
    """The local day of the session's last work. Not today: a card run may come the next morning,
    and so may the `end` record of a session left open."""
    source = ledgerio.ledger_path(cfg, sid)
    last = 0.0
    for line in store.read_text(source).splitlines() if source else ():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        stamp = row.get("t") if isinstance(row, dict) and row.get("ev") in WORK else None
        if isinstance(stamp, int | float):
            last = max(last, float(stamp))
    return day_of(last or now)


def raw(cfg: config.Config) -> list[object]:
    try:
        if os.path.getsize(path(cfg)) > MAX_BYTES:
            return []
    except OSError:
        return []
    items = store.read_json_dict(path(cfg)).get("items")
    return items if isinstance(items, list) else []


def load(cfg: config.Config, now: float) -> list[pc.Item]:
    return pc.live(raw(cfg), day_of(now))


def update(cfg: config.Config, now: float, change: Callable[[list[pc.Item]], list[pc.Item]]) -> int:
    """Rewrite the file from its live items; how many entries it lost."""
    fs.ensure_private_dir(cfg.state)
    with fs.locked(path(cfg) + ".lock"):
        before = raw(cfg)
        items = change(pc.live(before, day_of(now)))
        if items != before:
            text = json.dumps({"v": VERSION, "items": items}, ensure_ascii=False, indent=1)
            fs.atomic_write(path(cfg), (text + "\n").encode("utf-8"), 0o600)
        return max(len(before) - len(items), 0)


def keep(cfg: config.Config, new: pc.Item, now: float) -> None:
    update(cfg, now, lambda items: pc.kept(items, new))


def forget(cfg: config.Config, mine: procmatch.Proc, now: float) -> int:
    """Drop the candidates of a flow that is settled: written, or covered by a skill."""
    if not raw(cfg):
        return 0

    def rest(items: list[pc.Item]) -> list[pc.Item]:
        gone = pc.alike(items, mine)
        return [i for i in items if i not in gone]

    return update(cfg, now, rest)


def expire(cfg: config.Config, now: float) -> int:
    """The weekly run: drop what did not repeat in time."""
    return update(cfg, now, list) if raw(cfg) else 0
