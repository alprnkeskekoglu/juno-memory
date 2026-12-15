"""One-shot SessionStart notices, kept until the user has had them (avenoxai/avenoxbeyin#1538).

The weekly report, stale fixer, learn and health notices each offer a `Notice`: the state file that
holds the key last confirmed (`marker`), the key of what it says now and its line. A notice is
offered while its key differs from its marker. When its line survives the start's fit it is
recorded here as shown (sid, turn, time); a cut line is not recorded. A later start confirms it the
way learned preferences are stamped (`prefsio.stamp_pass`): once that segment's ledger holds a
prompt the user typed after the start, the marker gets the key. Until then the same key is offered
again at most once a day; a new key is offered at once. A ledger pruned first confirms nothing."""

import json
import os
from dataclasses import dataclass
from typing import Any

from juno import config
from juno.adapters import fs, ledgerio, store

FILE = "notices-shown.json"
AGAIN_SECONDS = 86400


@dataclass(frozen=True)
class Notice:
    marker: str  # state file name that holds the confirmed key
    key: str
    line: str


def confirmed(cfg: config.Config, marker: str) -> str:
    return store.read_text(os.path.join(cfg.state, marker)).strip()


def confirm(cfg: config.Config, notice: Notice) -> None:
    fs.ensure_private_dir(cfg.state)
    fs.atomic_write(os.path.join(cfg.state, notice.marker), (notice.key + "\n").encode(), 0o600)


def load(cfg: config.Config) -> dict[str, dict[str, Any]]:
    raw = store.read_json_dict(os.path.join(cfg.state, FILE))
    return {k: v for k, v in raw.items() if isinstance(v, dict)}


def save(cfg: config.Config, data: dict[str, dict[str, Any]]) -> None:
    fs.ensure_private_dir(cfg.state)
    text = json.dumps(data, sort_keys=True) + "\n"
    fs.atomic_write(os.path.join(cfg.state, FILE), text.encode(), 0o600)


def offer(cfg: config.Config, notice: Notice | None, now: float) -> Notice | None:
    """The notice when it is due at this start: not shown within a day under the same key."""
    if notice is None or not notice.line:
        return None
    entry = load(cfg).get(notice.marker)
    if entry and entry.get("key") == notice.key:
        stamp = entry.get("t")
        if isinstance(stamp, int | float) and now - stamp < AGAIN_SECONDS:
            return None
    return notice


def settle(cfg: config.Config) -> None:
    """Confirm the shown notices whose segment has a typed prompt after the start."""
    data = load(cfg)
    if not data:
        return
    typed: dict[str, bool] = {}
    changed = False
    for marker, entry in list(data.items()):
        sid, turn = str(entry.get("sid") or ""), entry.get("turn")
        if not sid or not isinstance(turn, int) or not ledgerio.exists(cfg, sid):
            continue
        key = f"{sid}:{turn}"
        if key not in typed:
            typed[key] = bool(ledgerio.fold(cfg, sid).typed_after(turn))
        if typed[key]:
            confirm(cfg, Notice(marker, str(entry.get("key") or ""), ""))
            del data[marker]
            changed = True
    if changed:
        save(cfg, data)


def record_shown(
    cfg: config.Config, sid: str, turn: int, offered: list[Notice], text: str, now: float
) -> None:
    """Record the offered notices whose whole line is in the text the session got."""
    shown = [n for n in offered if n.line and n.line in text]
    if not shown:
        return
    data = load(cfg)
    for notice in shown:
        data[notice.marker] = {"key": notice.key, "sid": sid, "turn": turn, "t": now}
    save(cfg, data)
