"""`juno glossary add|remove|list`: the user's synonym groups in glossary.md (#105), which
`juno search` and the recall prefetch use. Writes go through the write gate like any verb."""

import argparse
import json
from collections.abc import Mapping

from juno import config
from juno.adapters import gate, glossaryio
from juno.cmd import gateio, write
from juno.core import userglossary as core


def add_arguments(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="action", required=True)
    add = sub.add_parser(
        "add", help="add a synonym group; a group sharing a term is merged into that line"
    )
    gateio.evidence_option(add)
    add.add_argument("group", help='terms joined by "=", e.g. "auth = authentication = login"')
    remove = sub.add_parser("remove", help="remove the group on line N of glossary.md")
    gateio.evidence_option(remove)
    remove.add_argument("line", type=int, help="the line number `juno glossary list` prints")
    lst = sub.add_parser("list", help="print the groups with their line numbers (read-only)")
    lst.add_argument("--json", action="store_true")


def do_add(cfg: config.Config, args: argparse.Namespace) -> int:
    seg = write.guard(cfg)
    raw = write.clean_line(cfg, args.group, "glossary group")
    terms = core.group_terms(raw, write.preset(cfg))
    evidence = gate.anchor(cfg, seg, args.evidence, user_only=False)
    with write.locked(cfg):
        new, merged = core.add(gate.read(cfg, core.REL), terms, write.preset(cfg))
        res = gate.commit(cfg, seg, "glossary", core.REL, new, evidence)
    if merged is None:
        return gateio.report(res, "synonym group added to")
    return gateio.report(res, f"synonym group merged into line {merged} of")


def do_remove(cfg: config.Config, args: argparse.Namespace) -> int:
    seg = write.guard(cfg)
    evidence = gate.anchor(cfg, seg, args.evidence, user_only=False)
    with write.locked(cfg):
        new, gone = core.remove(gate.read(cfg, core.REL), args.line, write.preset(cfg))
        res = gate.commit(cfg, seg, "glossary", core.REL, new, evidence)
    print(f"Juno: removed {gone.strip()}")
    return gateio.report(res, "synonym group removed from")


def do_list(cfg: config.Config, args: argparse.Namespace) -> int:
    found = glossaryio.load(cfg)
    rows = [
        {
            "line": line.number,
            "terms": [t.text for t in line.terms],
            **({"problem": line.problem} if line.problem else {}),
        }
        for line in found.lines
    ]
    if getattr(args, "json", False):
        data = {"file": core.REL, "groups": rows, "over_limit": found.over}
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print(f"Juno: no synonym groups in {core.REL}")
        return 0
    for line in found.lines:
        note = {core.UNPARSED: " (cannot be parsed)", core.SINGLE: " (a single term)"}
        print(f"{line.number}: {line.raw.strip()}{note.get(line.problem, '')}")
    if found.over:
        print(f"(only the first {core.MAX_LINES} lines and {core.MAX_BYTES // 1024} KiB are read)")
    return 0


ACTIONS = {"add": do_add, "remove": do_remove, "list": do_list}


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return write.execute(args, env, lambda cfg: ACTIONS[args.action](cfg, args))
