"""What the dashboard shows of self-learning: procedures, this week's learning, write safety.

Pure over what it is handed (procedure rows from `juno procedures list`, write-log rows), plus
two read-only counts from the state dir: refused vault writes (`refusals.jsonl`) and the
`unsaved_claim` notices of the Stop hook (session ledgers). Missing files count as zero.
`ledger_events` also counts the Stop hook's `lang_drift` events for `juno doctor`.
"""

import json
import os
from collections.abc import Callable, Sequence
from typing import Any

from juno.adapters import fs

Block = dict[str, Any]
Rows = Callable[[], list[Block]]

WEEK = 7 * 86400
ORDER = ("review", "active", "stale")
CARD_RUN = "card-"
AUTO_RUN = "auto-"
FOLDER = "procedures/"


def procedures(rows: Rows | None) -> Block:
    found = rows() if rows else []
    live = [r for r in found if r.get("state") in ORDER]
    live.sort(key=lambda r: (ORDER.index(r["state"]), str(r.get("slug"))))
    return {
        "items": live,
        "archived": sum(1 for r in found if r.get("state") == "archived"),
        "skills": sum(1 for r in live if r.get("skill")),
        "review": sum(1 for r in live if r["state"] == "review"),
        "stale": sum(1 for r in live if r["state"] == "stale"),
        "missing": {str(r["slug"]): list(r["missing"]) for r in live if r.get("missing")},
    }


def stamp(row: Block) -> float | None:
    value = row.get("t")
    ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    return float(value) if ok and isinstance(value, (int, float)) else None


def recent(row: Block, now: float) -> bool:
    at = stamp(row)
    return at is not None and 0 <= now - at <= WEEK


def learned(writes: Sequence[Block], now: float) -> Block:
    """Procedure files written (new, or by a card run) and archived by the curator in 7 days,
    undone writes left out, with the newest run id of each for `juno undo --run`."""
    undone = {str(r.get("of")) for r in writes if r.get("verb") == "undo"}
    new: set[str] = set()
    gone: set[str] = set()
    run = {CARD_RUN: "", AUTO_RUN: ""}
    for row in sorted((r for r in writes if recent(r, now)), key=lambda r: stamp(r) or 0.0):
        rel, rid = str(row.get("file") or ""), str(row.get("run") or "")
        if row.get("verb") != "procedure" or not rel.startswith(FOLDER):
            continue
        if str(row.get("id")) in undone:
            continue
        if row.get("auto_kind") == "procedures" and rid.startswith(AUTO_RUN):
            gone.add(rel)
            run[AUTO_RUN] = rid
        elif rid.startswith(CARD_RUN) or row.get("created"):
            new.add(rel)
            run[CARD_RUN] = rid if rid.startswith(CARD_RUN) else run[CARD_RUN]
    return {
        "procedures": len(new),
        "archived": len(gone),
        "run": run[CARD_RUN],
        "archive_run": run[AUTO_RUN],
    }


def json_rows(raw: bytes | None) -> list[Block]:
    rows: list[Block] = []
    for line in (raw or b"").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def refused(state: str, now: float) -> int:
    total = 0
    for name in ("refusals.jsonl.1", "refusals.jsonl"):
        total += sum(
            1 for r in json_rows(fs.read_bytes(os.path.join(state, name))) if recent(r, now)
        )
    return total


def ledger_events(state: str, now: float, ev: str) -> int:
    """`ev` records of the last 7 days across the session ledgers (a byte prefilter first)."""
    folder = os.path.join(state, "ledgers")
    try:
        names = [n for n in os.listdir(folder) if n.endswith(".jsonl")]
    except OSError:
        return 0
    needle = json.dumps(ev).encode()
    total = 0
    for name in names:
        path = os.path.join(folder, name)
        try:
            if now - os.path.getmtime(path) > WEEK:
                continue
        except OSError:
            continue
        hits = b"\n".join(x for x in (fs.read_bytes(path) or b"").splitlines() if needle in x)
        total += sum(1 for r in json_rows(hits) if r.get("ev") == ev and recent(r, now))
    return total


def unsaved_claims(state: str, now: float) -> int:
    return ledger_events(state, now, "unsaved_claim")


def safety(state: str, now: float) -> Block:
    return {"refused": refused(state, now), "unsaved_claims": unsaved_claims(state, now)}
