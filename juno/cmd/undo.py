import argparse
import os
from collections.abc import Mapping

from juno import config
from juno.adapters import forgotten, fs, gate, git, judgeio, writelog
from juno.cmd import gateio, write
from juno.core import judge, writegate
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


def net_effects(after: list[Record], rel: str) -> list[Record]:
    ids = {r.get("id") for r in after}
    return [
        r
        for r in after
        if r.get("file") == rel
        and r.get("id") not in {x.get("of") for x in after}
        and not (r.get("verb") == "undo" and r.get("of") in ids)
    ]


def plan(cfg: config.Config, records: list[Record], rec: Record) -> tuple[str, str]:
    wid, rel = str(rec["id"]), str(rec["file"])
    raw = fs.read_bytes(gate.vault_file(cfg, rel))
    deleted = rec.get("after") == fs.sha256(b"")
    if deleted and raw:
        raise refuse(cfg, wid, f"{rel} was written again since; the old text would overwrite it")
    mine = writegate.decode(rec.get("hunks"))
    later = [
        writegate.decode(r.get("hunks"))
        for r in net_effects(records[records.index(rec) + 1 :], rel)
    ]
    if writegate.conflicts(mine, bool(rec.get("created")), later):
        raise refuse(cfg, wid, f"a later write changed the same lines of {rel}")
    new = writegate.revert(gate.read(cfg, rel), mine)
    if new is None:
        raise refuse(cfg, wid, f"{rel} no longer holds the written lines")
    if isinstance(rec.get("before"), str) and fs.sha256(raw or b"") == rec.get("after"):
        new = str(rec["before"])  # nothing changed since: the exact bytes, not only the lines
    return rel, new


def revert(cfg: config.Config, seg: Segment, records: list[Record], found: Record) -> list[str]:
    wid = str(found["id"])
    group = [found, *[r for r in records if r.get("link") == wid]]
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
    return [r.rel for r in done if r.changed]


def run_ids(records: list[Record], rid: str) -> list[str]:
    undone = writelog.undone(records)
    return [
        str(r["id"])
        for r in reversed(records)
        if r.get("run") == rid
        and not r.get("link")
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
        for wid in ids:
            records = writelog.read(cfg)
            found = next(r for r in records if r.get("id") == wid)
            try:
                revert(cfg, seg, records, found)
            except Refused as error:
                write.refused(cfg, args, error)
                failed.append(f"{wid}: {error}")
    print(f"Juno: run {rid}: {len(ids) - len(failed)} of {len(ids)} writes reverted")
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
        if found is None:
            raise Refused(f"no write {wid} in the write log", MISSING)
        if found.get("link"):
            parent = found["link"]
            raise Refused(f"write {wid} is part of {parent}; undo {parent}", CONFLICT)
        if wid in writelog.undone(records):
            raise Refused(f"write {wid} is already undone", CONFLICT)
        files = ", ".join(revert(cfg, seg, records, found))
    print(f"Juno: write {wid} reverted in {files}" if files else f"Juno: write {wid} left nothing")
    return 0


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return gateio.run_verb(args, env, do)
