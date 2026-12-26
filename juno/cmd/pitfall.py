import argparse
from collections.abc import Mapping

from juno import config
from juno.adapters import dupack, forgotten, gate, triggervet
from juno.cmd import dupnotice, gateio, write
from juno.core import (
    commandmask,
    dupcand,
    itemblock,
    mdscan,
    patterns,
    pitfalldup,
    pitfallfmt,
    topics,
    writegate,
)
from juno.core.errors import FORMAT, LENGTH, Refused

REL = "pitfalls.md"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--triggers", help="comma separated trigger words (omit for a general one)")
    parser.add_argument(
        "--error",
        help="regular expression for the error text of a failed call; the pitfall then comes with "
        "that failure instead of before every matching call",
    )
    parser.add_argument(
        "--guard",
        help="regular expression for the wrong form of a Bash command, quoted text left out "
        "(write --guard='...' when it starts with a dash); a candidate until it is accepted",
    )
    gateio.evidence_option(parser)
    parser.add_argument("text", help="the recurring mistake and the correct behaviour")


def pattern_of(cfg: config.Config, raw: str | None, flag: str) -> str:
    """A usable pattern as typed, "" without the flag; refuses one the hooks could not run."""
    if raw is None:
        return ""
    why = patterns.problem(raw)
    if why:
        raise Refused(f"{flag} {raw!r} is not usable: {why}", FORMAT)
    return gate.scan_line(cfg, raw, flag)


def with_patterns(line: str, guard: str, error: str) -> str:
    """The line with the patterns given on the command line; the others stay."""
    fields = pitfallfmt.parse(line)
    if fields is None:
        return line
    return pitfallfmt.render(
        fields._replace(guard=guard or fields.guard, error=error or fields.error)
    )


def do(cfg: config.Config, args: argparse.Namespace) -> int:
    seg = write.guard(cfg)
    text = gate.scan_line(cfg, args.text, "pitfall")
    gate.anchor(cfg, seg, args.evidence, user_only=False)
    evidence = commandmask.mask(gate.scan_line(cfg, args.evidence, "evidence"))
    guard = pattern_of(cfg, args.guard, "--guard")
    error = pattern_of(cfg, args.error, "--error")
    found = topics.split_triggers(args.triggers, write.preset(cfg))
    for trigger in found:
        problem = topics.trigger_problem(trigger)
        if problem:
            raise Refused(problem, FORMAT)
    vetted = triggervet.vet(cfg, found) if found else triggervet.Vetted([])
    found = vetted.kept
    shown = ", ".join(found[: topics.MAX_TRIGGERS]) or "-"
    line = pitfallfmt.render(
        pitfallfmt.Fields(
            text, shown, f"{evidence}; segment {seg.seg8}", write.today(), guard, error
        )
    )
    with write.locked(cfg):
        current = gate.read(cfg, REL)
        rows, preset, acked = mdscan.rows(current), write.preset(cfg), dupack.read(cfg, REL)
        live = mdscan.live_rows(current)
        apart = dupcand.apart(live, text, acked)
        near = dupcand.find(live, text, preset, skip=apart)
        if near is not None:
            merged = pitfalldup.merge(
                rows[near], text, found, evidence, seg.seg8, write.today(), write.preset(cfg)
            )
            line = rows[near] = with_patterns(merged, guard, error)
            new = writegate.join(rows)
        elif any(row.startswith("- ") for row in live):  # no line says it; one may look alike
            near = itemblock.insert(rows, [line], flat=True)
            new = writegate.join(rows)
        else:
            new, _ = writegate.add_item(current, line, preset, base="# Pitfalls\n\n", flat=True)
        written = dupcand.text_of(line if near is None else mdscan.rows(new)[near])
        if len(line) > topics.PITFALL_LINE_CHARS:
            raise Refused(
                f"the pitfall line would have {len(line)} characters (at most "
                f"{topics.PITFALL_LINE_CHARS}); shorten the text, the evidence or a pattern",
                LENGTH,
            )
        res = gate.commit(cfg, seg, "pitfall", REL, new, evidence)
        gone = forgotten.replaced(cfg, seg, res, current, new, evidence)
    triggervet.report(vetted)
    code = gateio.report(res, "pitfall written to", gone)
    notice = dupnotice.line(REL, mdscan.live_rows(gate.read(cfg, REL)), written, acked, preset)
    if notice:
        print(notice)
    return code


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return gateio.run_verb(args, env, do)
