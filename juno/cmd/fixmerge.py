import argparse

from juno import config
from juno.adapters import forgotten, gate, guardio
from juno.cmd import fix, forget, gateio, write
from juno.core import consolidate, emptyfile, topics, writegate
from juno.core.errors import LENGTH, USAGE, Refused


def do(cfg: config.Config, args: argparse.Namespace) -> int:
    """`fix --merge`: several lines of one section become one line, as one write."""
    ref, text_arg = (args.ref, args.text) if args.text is not None else (None, args.ref)
    if ref is not None or text_arg is None:
        raise Refused(
            '--merge takes no <file>:<line> argument: fix --merge F:a,b --was .. "text"', USAGE
        )
    rel, numbers = consolidate.split_merge_ref(args.merge)
    if len(args.was) != len(numbers):
        raise Refused(
            f"give one --was per merged line ({len(numbers)}), in the order of the lines", USAGE
        )
    seg = write.guard(cfg)
    evidence = gate.anchor(cfg, seg, args.evidence, user_only=False)
    text = gate.scan_text(cfg, text_arg, "line")
    if "\n" in text or len(text) > fix.NEW_MAX:
        raise Refused(
            f"the merged line must be one line of at most {fix.NEW_MAX} characters", LENGTH
        )
    with write.locked(cfg):
        lines: list[str] = []
        for number, was in zip(numbers, args.was, strict=True):
            found, lines, _ = fix.locate(cfg, f"{rel}:{number}", was, forget=True)
        rel = found
        heads = {consolidate.section_of(lines, n - 1) for n in numbers}
        if len(heads) > 1:
            raise Refused("the lines are not in the same section of the file", USAGE)
        first = min(numbers) - 1
        gone = [lines[n - 1] for n in sorted(numbers)]
        original = gate.read(cfg, rel)
        bullet = lines[first].startswith("- ") and not text.startswith("- ")
        lines[first] = ("- " if bullet else "") + text
        fix.check_patterns(rel, lines[first])
        for n in sorted(numbers, reverse=True):
            if n - 1 != first:
                del lines[n - 1]
        # A merged line that says nothing (`Links: ...`) empties the file, as a forget would.
        left = "\n".join(lines) + "\n"
        empty = emptyfile.empty(rel, left)
        new = left if empty else writegate.join(lines)
        res = gate.commit(cfg, seg, "merge", rel, new, evidence, delete=empty)
        day = write.today()
        # the line that stays as it was did not leave the vault
        gone = [old for old in gone if old != lines[first]] or gone
        kept = [f"{old} · forgotten {day} · from {rel} · {res.id}" for old in gone]
        if empty:
            kept[-1] = emptyfile.archive_line(gone[-1], "forgotten", day, rel, res.id, left)
        hidden = forgotten.private(original)
        forgotten.keep(cfg, seg, "merge-archive", kept, evidence, res.id, hidden=hidden)
        note = forget.left_note(cfg, rel)
    if rel == topics.PITFALLS_FILE:
        guardio.after_write(cfg)
    code = gateio.report(res, f"{len(numbers)} lines merged into one in")
    if note:
        print(note)
    return code
