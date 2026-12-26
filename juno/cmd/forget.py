import argparse
from collections.abc import Mapping

from juno import config
from juno.adapters import forgotten, gate
from juno.cmd import fix, gateio, write
from juno.core import emptyfile, itemblock, writegate
from juno.core.errors import CONFLICT, Refused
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
    start, end, gone, stay = itemblock.take(lines, index)
    lines[start:end] = stay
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
    tail = f" · forgotten {day} · from {rel} · {res.id}"
    if empty:
        tail = emptyfile.archive_line("", "forgotten", day, rel, res.id, left)
    kept = itemblock.stamped(gone, tail)
    hidden = forgotten.private(original)
    forgotten.keep(cfg, seg, "forget-archive", [kept], evidence, res.id, extra, hidden=hidden)
    return res


def left_note(cfg: config.Config, rel: str) -> str:
    """Said after a write that took the file along, so nobody looks for it."""
    gone = not gate.read(cfg, rel)
    return f"Juno: {rel} had no other content line and left the vault with it" if gone else ""


def check_rest(lines: list[str], start: int, end: int, stay: list[str]) -> None:
    row, words = itemblock.turned(lines, start, end, stay)
    if row >= 0:
        raise Refused(
            f'without line {start + 1}, line {row + 1} would stand under "{words}"; forget that '
            "line with what it introduces, or reword it with `juno fix`",
            CONFLICT,
        )


def do(cfg: config.Config, args: argparse.Namespace) -> int:
    seg = write.guard(cfg)
    evidence = gate.anchor(cfg, seg, args.evidence, user_only=False)
    with write.locked(cfg):
        rel, lines, index = fix.locate(cfg, args.ref, args.was, forget=True)
        if itemblock.Items(lines).names_more(index):
            raise Refused(
                f"line {index + 1} speaks about the lines below it, which would then say something "
                "else; forget those first, or reword it with `juno fix`",
                CONFLICT,
            )
        start, end, gone, stay = itemblock.take(lines, index)
        check_rest(lines, start, end, stay)
        taken = gone.split("\n")
        res = move(cfg, seg, rel, lines, index, evidence)
        note = left_note(cfg, rel)
    more = f" with the {len(taken) - 1} that belong to it" if len(taken) > 1 else ""
    code = gateio.report(res, f"line{more} moved to the archive from")
    print("\n".join(f"  {x}" for x in taken))
    if note:
        print(note)
    return code


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return gateio.run_verb(args, env, do)
