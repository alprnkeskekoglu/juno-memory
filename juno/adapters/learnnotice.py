"""One line at SessionStart for what the session-end card runs learned since the last notice.

Card runs write procedures, knowledge, pitfalls, threads and glossary groups on their own
(`actor: job:card`), with no word to the user. The line names them and the undo command until the
user has had it (`noticeack`).
"""

import os
import time
from collections import Counter

from juno import config
from juno.adapters import fs, noticeack, store, writelog

NOTIFIED_FILE = "learn-notified"
SKIP_VERBS = {"card"}  # the handoff card itself is announced elsewhere
MAX_RUNS = 3


def pending(cfg: config.Config) -> tuple[list[tuple[str, Counter[str], list[str]]], float]:
    """The card runs with live learning writes after the last notice: (run, verb counts,
    procedure slugs), and the newest write time."""
    marker = os.path.join(cfg.state, NOTIFIED_FILE)
    try:
        since = float(store.read_text(marker).strip() or 0)
    except ValueError:
        since = 0.0
    records = writelog.read(cfg)
    gone = writelog.undone(records)
    runs: dict[str, tuple[Counter[str], list[str]]] = {}
    newest = since
    for rec in records:
        t = rec.get("t")
        if not isinstance(t, (int, float)) or t <= since or rec.get("actor") != "job:card":
            continue
        verb, run = str(rec.get("verb") or ""), str(rec.get("run") or "")
        if verb in SKIP_VERBS or not run or rec.get("id") in gone:
            continue
        counts, slugs = runs.setdefault(run, (Counter(), []))
        counts[verb] += 1
        rel = str(rec.get("file") or "")
        if verb == "procedure" and rel.startswith("procedures/"):
            slugs.append(rel[len("procedures/") : -3])
        newest = max(newest, float(t))
    return [(run, c, s) for run, (c, s) in runs.items()], newest


def notice(cfg: config.Config) -> noticeack.Notice | None:
    """The runs since the confirmed marker, until this line is confirmed (`noticeack`)."""
    marker = os.path.join(cfg.state, NOTIFIED_FILE)
    if not os.path.exists(marker):  # first start with this notice: older runs are not news
        fs.ensure_private_dir(cfg.state)
        fs.atomic_write(marker, f"{time.time()}\n".encode(), 0o600)
        return None
    runs, newest = pending(cfg)
    if not runs:
        return None
    parts = []
    for run, counts, slugs in runs[-MAX_RUNS:]:
        what = ", ".join(
            f"{verb} {n}" + (f" ({', '.join(slugs)})" if verb == "procedure" and slugs else "")
            for verb, n in sorted(counts.items())
        )
        parts.append(f"{what} (`juno undo --run {run}` reverts)")
    line = (
        "Juno learned at the end of earlier segments, without asking: "
        + "; ".join(parts)
        + ". In your first reply, tell the user in one line what was learned and how to undo it."
    )
    return noticeack.Notice(NOTIFIED_FILE, str(newest), line)
