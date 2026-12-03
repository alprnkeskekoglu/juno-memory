"""Exposure of learned preferences (spec 12.15), recorded by the Stop hook.

A preference counts as shown only when the main session's final reply carries its id and its exact
text together. This module only appends a ledger record and an index line; nothing is written to
the vault, and it never imports the write path (hot hook)."""

import os
import time

from juno import config
from juno.adapters import fs, ledgerio, store
from juno.core import prefs
from juno.core.ledger import Segment

INDEX_BYTES = 64 * 1024


def state_entries(cfg: config.Config) -> dict[str, object]:
    found = store.read_json_dict(os.path.join(cfg.state, prefs.STATE_FILE)).get("prefs")
    return found if isinstance(found, dict) else {}


def pending(cfg: config.Config) -> list[prefs.Pref]:
    """The active lines of the preference file that were not shown yet and are not held."""
    path = store.vault_file(cfg, *prefs.REL.split("/"))
    if path is None:
        return []
    entries = state_entries(cfg)
    out = []
    for pref in prefs.parse(store.read_text(path)):
        entry = entries.get(pref.id)
        if pref.promoted or not isinstance(entry, dict):
            continue
        if entry.get("shown_t") or entry.get("held"):
            continue
        out.append(pref)
    return out


def record(cfg: config.Config, seg: Segment, message: str) -> list[str]:
    """Note the not-yet-shown preferences the reply carries verbatim; the ids found."""
    if seg.private or seg.nosave or not message:
        return []
    preset = cfg.get_str("language", "preset")
    hits = [p for p in pending(cfg) if prefs.exposed(message, p, preset)]
    if not hits:
        return []
    ledgerio.record(
        cfg,
        seg,
        {
            "ev": prefs.SEEN_KIND,
            "ids": [p.id for p in hits],
            "turn": seg.turns,
            "sha": {p.id: p.sha for p in hits},
        },
    )
    line = f'{{"t":{round(time.time(), 3)},"sid":"{seg.sid}"}}'
    fs.append_log(os.path.join(cfg.state, prefs.SEEN_FILE), line, INDEX_BYTES)
    return [p.id for p in hits]
