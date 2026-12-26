import argparse
from collections.abc import Mapping

from juno import config
from juno.adapters import gate, store
from juno.cmd import gateio, write
from juno.core import fold, itemblock, mdscan, patterns, vaultfmt, writegate
from juno.core.errors import CONFLICT, FORMAT, LENGTH, MISSING, USAGE, Refused

NEW_MAX = 800
WAS_MIN = 8


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("ref", nargs="?", help="<vault-relative file>.md:<line number>")
    parser.add_argument(
        "--was",
        required=True,
        action="append",
        help="a fragment of the line as it is now; with --merge give one per line, in the "
        "order of the line numbers, each must match its own line",
    )
    parser.add_argument(
        "--merge",
        metavar="FILE:A,B,C",
        help="replace lines A,B,C of one section of FILE with the one text, as a single write "
        "(one write id, one undo, one cap unit); the removed lines go to the archive. "
        "Give no <file>:<line> then. `juno consolidate` lists candidates",
    )
    parser.add_argument(
        "--distinct",
        metavar="FILE:A,B",
        help="record that these lines, listed as possible duplicates, are different ones: doctor "
        "and `juno consolidate` stop listing them together. One --was per line; no line changes",
    )
    gateio.evidence_option(parser)
    parser.add_argument("text", nargs="?", help="the corrected line")


def locate(cfg: config.Config, ref: str, was: str, forget: bool) -> tuple[str, list[str], int]:
    rel, number = writegate.split_ref(ref)
    rel = store.spelled(cfg, rel)
    writegate.check_target(rel, forget)
    lines = mdscan.rows(gate.read(cfg, rel))
    preset = write.preset(cfg)
    fragment = fold.fold(was, preset)

    def hint() -> str:
        return writegate.closest(lines, fragment, [fold.fold(x, preset) for x in lines])

    if number > len(lines):
        raise Refused(f"{rel} has {len(lines)} lines{hint()}", MISSING)
    line = lines[number - 1]
    writegate.check_line_fix(line)
    if len(fragment) < WAS_MIN or fragment not in fold.fold(line, preset):
        more = hint() if len(fragment) >= WAS_MIN else ""
        raise Refused(
            f"line {number} of {rel} does not contain --was (the file changed?){more}", CONFLICT
        )
    return rel, lines, number - 1


def check_marks(lines: list[str], index: int, new: str) -> None:
    """A corrected line opens and closes the comments and code the old one did, no more: else the
    lines after it would hide or show."""
    marks, old = itemblock.MARKS_RE.findall, lines[index]
    loose = writegate.loose_comment(old) or writegate.loose_comment(new)
    if loose and marks(new) != marks(old):
        raise Refused("the corrected line must keep the comment marks of the old one", FORMAT)
    if any(index in (first, end - 1) for first, end in mdscan.scan(lines).fences):
        raise Refused("that line opens or closes a block of code", FORMAT)


def check_patterns(rel: str, line: str) -> None:
    """A pitfall line keeps only patterns the hooks can run (#126)."""
    why = patterns.line_problem(line) if rel == "pitfalls.md" else None
    if why:
        raise Refused(why, FORMAT)


def do(cfg: config.Config, args: argparse.Namespace) -> int:
    if args.distinct:
        from juno.cmd import fixdistinct

        return fixdistinct.do(cfg, args)
    if args.merge:
        from juno.cmd import fixmerge

        return fixmerge.do(cfg, args)
    if args.ref is None or args.text is None or len(args.was) != 1:
        raise Refused("fix takes <file>:<line>, one --was and the corrected line", USAGE)
    seg = write.guard(cfg)
    evidence = gate.anchor(cfg, seg, args.evidence, user_only=False)
    text = gate.scan_text(cfg, args.text, "line")
    if "\n" in text or len(text) > NEW_MAX:
        raise Refused(
            f"the corrected line must be one line of at most {NEW_MAX} characters", LENGTH
        )
    with write.locked(cfg):
        rel, lines, index = locate(cfg, args.ref, args.was[0], forget=False)
        bullet = lines[index].startswith("- ") and not text.startswith("- ")
        new = ("- " if bullet else "") + text
        check_marks(lines, index, new)
        lines[index : vaultfmt.item_end(lines, index, text)] = [new]
        check_patterns(rel, new)
        res = gate.commit(cfg, seg, "fix", rel, writegate.join(lines), evidence)
    return gateio.report(res, "line corrected in")


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return gateio.run_verb(args, env, do)
