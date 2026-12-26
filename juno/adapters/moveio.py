"""Lines that move from one vault file to others (#117): the targets are written first and the
source last, so a process that stops half way leaves a line in two files and never in none.

The rows of the targets name the write of the source as their `link` before it exists, and say so
with `ahead`: `juno undo` takes back such rows when that write never came. A write that fails
takes the earlier ones back at once."""

import os
from collections.abc import Callable
from typing import NamedTuple

from juno import config
from juno.adapters import fs, gate, store, writelog
from juno.core.errors import IO, Refused
from juno.core.ledger import Segment

AHEAD: dict[str, object] = {"ahead": True}


class Write(NamedTuple):
    verb: str
    rel: str
    text: str


class Stopped(Refused):
    """A move that failed half way. `left`: the writes that could not be taken back."""

    def __init__(self, message: str, left: list[str]) -> None:
        super().__init__(message, IO)
        self.left = left


def move(
    cfg: config.Config,
    seg: Segment,
    source: Write,
    targets: list[Write],
    evidence: str,
    extra: dict[str, object] | None = None,
    engine: bool = False,
    archive: tuple[str, Callable[[str], gate.Result]] | None = None,
) -> gate.Result:
    """Write the targets, then `archive` (its file, and what writes it, given the write id of the
    source), then the source. Returns the write of the source."""
    if not engine:
        gate.check_run_cap(cfg, seg)
    wid, extra = writelog.new_id(), dict(extra or {})
    ahead = {**extra, "link": wid, **AHEAD}
    files = [t.rel for t in targets] + ([archive[0]] if archive else []) + [source.rel]
    before = {rel: fs.read_bytes(gate.vault_file(cfg, rel)) for rel in files}
    made: list[tuple[Write, str, gate.Result]] = []
    try:
        for t in targets:
            old = gate.read(cfg, t.rel)
            res = gate.commit(
                cfg, seg, t.verb, t.rel, t.text, evidence, extra=ahead, engine=engine,
                run_cap=False, refresh=False, follow=False,
            )  # fmt: skip
            made.append((t, old, res))
        if archive:
            archive[1](wid)
        done = gate.commit(
            cfg, seg, source.verb, source.rel, source.text, evidence, extra=extra, engine=engine,
            run_cap=False, refresh=not engine, wid=wid,
        )  # fmt: skip
    except BaseException as error:
        left = take_back(cfg, seg, wid, before)
        if not isinstance(error, Exception):
            raise
        raise Stopped(
            message(source.rel, error, left, str(extra.get("run") or "")), left
        ) from error
    for t, old, res in made:  # the excerpts of a line follow it once it has left the source
        if res.id:
            new = gate.read(cfg, t.rel)
            gate.follow_evidence(cfg, seg, res.id, t.verb, t.rel, old, new, evidence, ahead)
    return done


def message(rel: str, error: Exception, left: list[str], run: str) -> str:
    said = f"the move out of {rel} stopped ({' '.join(str(error).split()) or type(error).__name__})"
    if not left:
        return f"{said}; nothing was moved"
    how = f"--run {run}" if run else left[0]
    return (
        f"{said}; every line is still there, some in two files: `juno undo {how}` takes that back"
    )


def take_back(
    cfg: config.Config, seg: Segment, wid: str, before: dict[str, bytes | None]
) -> list[str]:
    """Give every file its old bytes back, the source first: while that fails, the targets keep
    the lines. Returns the ids of the writes that still stand."""
    rows = [r for r in writelog.read(cfg) if wid in (r.get("id"), r.get("link"))]
    for rel in reversed(before):
        row = next((r for r in reversed(rows) if r.get("file") == rel), None)
        try:
            restore(cfg, seg, rel, before[rel], row)
        except (OSError, Refused) as error:
            store.log_error(cfg, "move-back", error)
            break
    undone = writelog.undone(writelog.read(cfg))
    return [str(r["id"]) for r in rows if r.get("id") not in undone]


def restore(
    cfg: config.Config, seg: Segment, rel: str, old: bytes | None, row: dict[str, object] | None
) -> None:
    path = gate.vault_file(cfg, rel)
    if row is not None:
        text = (old or b"").decode("utf-8", "replace")
        gate.commit(
            cfg, seg, "undo", rel, text, f"undo {row['id']}", extra={"of": row["id"]},
            delete=old is None, refresh=False,
        )  # fmt: skip
    if fs.read_bytes(path) == old:
        return
    if old is None:  # a write the log never got: its own bytes go back as they were
        os.unlink(path)
    else:
        fs.atomic_write(path, old)
