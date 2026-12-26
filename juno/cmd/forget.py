import argparse
from collections.abc import Mapping

from juno import config
from juno.adapters import forgotten, gate
from juno.cmd import fix, gateio, write
from juno.core import emptyfile, writegate
from juno.core.ledger import Segment


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("ref", help="<vault-relative file>.md:<line number>")
    parser.add_argument("--was", required=True, help="a fragment of the line as it is now")
    gateio.evidence_option(parser, "why the line is wrong: your words, or repo:<name>/ticket:<KEY>")


def move(
    cfg: config.Config,
    seg: Segment,
    rel: str,
    lines: list[str],
    index: int,
    evidence: str,
    extra: dict[str, object] | None = None,
    run_cap: bool = True,
) -> gate.Result:
    day = write.today()
    original = gate.read(cfg, rel)
    gone = lines.pop(index)
    # The last content line takes the whole file with it: one write, one undo.
    left = "\n".join(lines) + "\n"
    empty = emptyfile.empty(rel, left)
    res = gate.commit(
        cfg,
        seg,
        "forget",
        rel,
        left if empty else writegate.join(lines),
        evidence,
        extra=extra,
        delete=empty,
        run_cap=run_cap,
    )
    kept = f"{gone} · forgotten {day} · from {rel} · {res.id}"
    if empty:
        kept = emptyfile.archive_line(gone, "forgotten", day, rel, res.id, left)
    hidden = forgotten.private(original)
    forgotten.keep(cfg, seg, "forget-archive", [kept], evidence, res.id, extra, hidden=hidden)
    return res


def left_note(cfg: config.Config, rel: str) -> str:
    """Said after a write that took the file along, so nobody looks for it."""
    gone = not gate.read(cfg, rel)
    return f"Juno: {rel} had no other content line and left the vault with it" if gone else ""


def do(cfg: config.Config, args: argparse.Namespace) -> int:
    seg = write.guard(cfg)
    evidence = gate.anchor(cfg, seg, args.evidence, user_only=False)
    with write.locked(cfg):
        rel, lines, index = fix.locate(cfg, args.ref, args.was, forget=True)
        res = move(cfg, seg, rel, lines, index, evidence)
        note = left_note(cfg, rel)
    code = gateio.report(res, "line moved to the archive from")
    if note:
        print(note)
    return code


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return gateio.run_verb(args, env, do)
