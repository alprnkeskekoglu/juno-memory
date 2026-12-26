import argparse
import os
from collections.abc import Mapping

from juno import config
from juno.adapters import forgotten, fs, gate, git, judgeio, writelog
from juno.cmd import gateio, write
from juno.core import judge, undoplan, writegate
from juno.core.errors import BUSY, CONFLICT, FORMAT, MISSING, USAGE, Refused
from juno.core.ledger import Segment

Record = dict[str, object]


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("id", nargs="?", help="a write id printed by a write verb (w-xxxxxxxx)")
    parser.add_argument("--run", help="revert every write of a job run, newest first")


def snapshot_hint(cfg: config.Config) -> str:
    vault = os.path.realpath(cfg.vault)
    last = git.run([f"--git-dir={vault}/.git", "log", "-1", "--format=%h %cs"], vault)
    if last:
        return f"the last snapshot is {last} (git -C {vault} show {last.split()[0]}:<file>)"
    return "there is no snapshot yet; run `juno snapshot` after fixing the file by hand"


def refuse(cfg: config.Config, wid: str, why: str) -> Refused:
    return Refused(f"write {wid} cannot be undone cleanly ({why}); {snapshot_hint(cfg)}", CONFLICT)


def plan(cfg: config.Config, records: list[Record], rec: Record) -> tuple[str, str]:
    wid, rel = str(rec["id"]), str(rec["file"])
    raw = (fs.read_bytes(gate.vault_file(cfg, rel)) or b"").decode("utf-8", "replace")
    rows = [r for r in records if r.get("file") == rel]
    try:
        return rel, undoplan.plan(rows, rows.index(rec), raw)
    except undoplan.Conflict as error:
        first = f"; `juno undo {error.first}` first" if error.first not in ("", wid) else ""
        raise refuse(cfg, wid, f"{rel} {error.why}{first}") from None


def orphan(records: list[Record], rec: Record) -> bool:
    """A target of a move whose last write, the source's, never came (`adapters/moveio.py`). A row
    without `ahead` had its parent before it: that one only left the log with the years."""
    return bool(rec.get("ahead")) and all(r.get("id") != rec.get("link") for r in records)


def revert(
    cfg: config.Config, seg: Segment, records: list[Record], found: Record
) -> list[gate.Result]:
    wid = str(found["id"])
    linked = [r for r in records if r.get("link") == wid]
    if orphan(records, found):
        gone = writelog.undone(records)
        linked = [r for r in records if r.get("link") == found["link"] and r["id"] not in gone]
        linked.remove(found)
    group = [found, *linked]
    plans = [plan(cfg, records, r) for r in group]
    done = [
        gate.commit(
            cfg,
            seg,
            "undo",
            rel,
            new,
            f"undo {wid}",
            extra={"of": rec["id"]},
            delete=(bool(rec.get("created")) and not new) or forgotten.header_only(rel, new),
        )
        for rec, (rel, new) in zip(group, plans, strict=True)
    ]
    return [r for r in done if r.changed]


def run_ids(records: list[Record], rid: str) -> list[str]:
    undone = writelog.undone(records)
    return [
        str(r["id"])
        for r in reversed(records)
        if r.get("run") == rid
        and (not r.get("link") or orphan(records, r))
        and r.get("verb") != "undo"
        and r.get("id") not in undone
    ]


def undo_mutes(cfg: config.Config, rid: str) -> int:
    """A mute run changed Juno's state, not the vault, so it has no writes to revert."""
    try:
        back = judgeio.restore(cfg, rid)
    except TimeoutError:
        raise Refused("the judge's state is locked; retry in a moment", BUSY) from None
    if not back:
        raise Refused(f"no muted items in run {rid}", MISSING)
    print(f"Juno: run {rid}: {back} muted items are shown again")
    return 0


def undo_run(cfg: config.Config, args: argparse.Namespace, seg: Segment, rid: str) -> int:
    if rid.startswith(judge.RUN_PREFIX):
        return undo_mutes(cfg, rid)
    with write.locked(cfg):
        ids = run_ids(writelog.read(cfg), rid)
        if not ids:
            raise Refused(f"no live writes in run {rid}", MISSING)
        failed: list[str] = []
        done: list[gate.Result] = []
        for wid in ids:
            records = writelog.read(cfg)
            if wid in writelog.undone(records):  # went back with another target of its move
                continue
            found = next(r for r in records if r.get("id") == wid)
            try:
                done += revert(cfg, seg, records, found)
            except Refused as error:
                write.refused(cfg, args, error)
                failed.append(f"{wid}: {error}")
    print(f"Juno: run {rid}: {len(ids) - len(failed)} of {len(ids)} writes reverted")
    for res in done:
        gateio.tell(res)
    for line in failed:
        print(f"Juno: {line}")
    return write.REFUSED if failed else 0


def do(cfg: config.Config, args: argparse.Namespace) -> int:
    seg = write.guard(cfg)
    if args.run:
        return undo_run(cfg, args, seg, args.run.strip())
    if not args.id:
        raise Refused("give a write id or --run <run id>", USAGE)
    wid = args.id.strip()
    if not writegate.WRITE_ID_RE.match(wid):
        raise Refused("write id must look like w-1a2b3c4d", FORMAT)
    with write.locked(cfg):
        records = writelog.read(cfg)
        found = next((r for r in records if r.get("id") == wid and r.get("verb") != "undo"), None)
        if found is None:  # the id a stopped move had promised
            found = next((r for r in records if r.get("link") == wid and orphan(records, r)), None)
        if found is None:
            raise Refused(f"no write {wid} in the write log", MISSING)
        if found.get("link") and not orphan(records, found):
            parent = found["link"]
            raise Refused(f"write {wid} is part of {parent}; undo {parent}", CONFLICT)
        if found["id"] in writelog.undone(records):
            raise Refused(f"write {wid} is already undone", CONFLICT)
        done = revert(cfg, seg, records, found)
    files = ", ".join(res.rel for res in done)
    print(f"Juno: write {wid} reverted in {files}" if files else f"Juno: write {wid} left nothing")
    for res in done:
        gateio.tell(res)
    return 0


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return gateio.run_verb(args, env, do)
