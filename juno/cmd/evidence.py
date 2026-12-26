"""`juno evidence` (#129): what a vault line rests on. With a write id it prints the stored
excerpts and where the transcript is; without one it lists the doubtful lines and the newest
excerpts. `--confirm` takes the doubtful mark off the lines of a write."""

import argparse
import os
import time
from collections.abc import Mapping
from typing import Any

from juno import config
from juno.adapters import evidenceio, gate, store, writelog
from juno.cmd import gateio, write
from juno.core import evidence, writegate
from juno.core.errors import BUSY, FORMAT, USAGE, Refused

LISTED = 20


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("id", nargs="?", help="a write id (w-xxxxxxxx); none lists excerpts")
    parser.add_argument(
        "--confirm", action="store_true", help="the user says the lines of this write are right"
    )
    parser.add_argument("--evidence", help="with --confirm: the user's own words")
    parser.add_argument("--json", action="store_true")


def source_line(item: Mapping[str, Any]) -> str:
    path = item.get("transcript")
    where = f"segment {item.get('sid8')}"
    if isinstance(path, str) and os.path.isfile(path):
        return f"{where}; transcript: {path}"
    return f"{where}; the transcript is gone, this excerpt is what is left"


def reasons_of(marks: Mapping[str, Mapping[str, Any]], key: str) -> list[str]:
    return [evidence.REASONS.get(r, r) for r in marks.get(key, {}).get("reasons") or []]


def missing(cfg: config.Config, wid: str) -> str:
    if any(r.get("id") == wid for r in writelog.read(cfg)):
        return (
            f"no evidence excerpt was stored for {wid}: it is older than excerpts, or the write "
            "or its session keeps none"
        )
    return (
        f"{wid} is not in this machine's write log: its evidence is on the machine that wrote the "
        "line, or the write is older than the log"
    )


def show(cfg: config.Config, args: argparse.Namespace, wid: str) -> int:
    entry = evidenceio.writes(cfg).get(wid)
    marks = evidenceio.doubts(cfg)
    try:
        evidenceio.note_opened(cfg, wid)
    except OSError as exc:
        store.log_error(cfg, "evidence.opened", exc)
    if entry is None:
        doubtful = [r for k, d in marks.items() if d.get("id") == wid for r in reasons_of(marks, k)]
        text = missing(cfg, wid) + (f"\nunconfirmed: {'; '.join(doubtful)}" if doubtful else "")
        write.emit(args, {"id": wid, "lines": [], "note": text}, f"Juno: {text}")
        return 0
    out = [f"{wid} · {entry.get('rel')} · {day(entry)}"]
    lines = []
    for key, line in entry["lines"].items():
        reasons: list[str] = reasons_of(marks, key)
        by = line.get("by")
        out.append(f"- {line.get('text')}")
        out += [f"  unconfirmed: {'; '.join(reasons)}"] if reasons else []
        out += [f"  no longer the live line: changed or removed by {by}"] if by else []
        for item in line.get("excerpts") or []:
            out += [f"  {item.get('text')}", f"  ({source_line(item)})"]
        lines.append({**line, "reasons": reasons})
    write.emit(args, {"id": wid, "rel": entry.get("rel"), "lines": lines}, "\n".join(out))
    return 0


def day(entry: Mapping[str, Any]) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(float(entry.get("t") or 0)))


def listing(cfg: config.Config, args: argparse.Namespace) -> int:
    rows = evidenceio.writes(cfg)
    marks = evidenceio.doubts(cfg)
    doubtful = [
        {"id": d.get("id"), "rel": d.get("rel"), "reasons": reasons_of(marks, k)}
        for k, d in marks.items()
        if d.get("reasons")
    ]
    live = [
        {"id": w, "rel": e.get("rel"), "text": x.get("text"), "excerpt": item.get("text")}
        for w, e in sorted(rows.items(), key=lambda p: -float(p[1].get("t") or 0))
        for x in e["lines"].values()
        if not x.get("by")
        for item in (x.get("excerpts") or [])[-1:]
    ][:LISTED]
    out = [f"doubtful lines: {len(doubtful)}"]
    out += [
        f"  {d['id']} {d['rel']}: {'; '.join(reasons_of(marks, k))}"
        for k, d in marks.items()
        if d.get("reasons")
    ]
    out.append(f"newest excerpts: {len(live)}")
    out += [f"  {x['id']} {x['rel']}: {x['text']}\n    {x['excerpt']}" for x in live]
    write.emit(args, {"doubtful": doubtful, "excerpts": live}, "\n".join(out))
    return 0


def confirm(cfg: config.Config, args: argparse.Namespace, wid: str) -> int:
    seg = write.guard(cfg)
    gate.anchor(cfg, seg, args.evidence, user_only=True)
    try:
        done = evidenceio.confirm(cfg, wid)
    except TimeoutError:
        raise Refused("the evidence state is locked; retry in a moment", BUSY) from None
    text = f"{done} lines of {wid} confirmed" if done else f"no line of {wid} is marked doubtful"
    write.emit(args, {"id": wid, "confirmed": done}, f"Juno: {text}")
    return 0


def do(cfg: config.Config, args: argparse.Namespace) -> int:
    if not args.id:
        if args.confirm:
            raise Refused("--confirm needs a write id", USAGE)
        return listing(cfg, args)
    wid = args.id.strip()
    if not writegate.WRITE_ID_RE.match(wid):
        raise Refused("write id must look like w-1a2b3c4d", FORMAT)
    return confirm(cfg, args, wid) if args.confirm else show(cfg, args, wid)


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return gateio.run_verb(args, env, do)
