import argparse

from juno import config
from juno.adapters import forgotten, gate
from juno.cmd import fix, forget, gateio, write
from juno.core import consolidate, emptyfile, itemblock, writegate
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
        if len({consolidate.section_of(lines, n - 1) for n in numbers}) > 1:
            raise Refused("the lines are not in the same section of the file", USAGE)
        found_items = itemblock.Items(lines)
        for n in numbers:
            if found_items.comment(n - 1):
                raise Refused(f"line {n} is in a comment; a merge takes live lines only", USAGE)
            if found_items.names_more(n - 1):
                raise Refused(f"line {n} names the lines below it; it stays", USAGE)
        if len({tuple(u.lines[-1] for u in found_items.above(n - 1)) for n in numbers}) > 1:
            raise Refused("the lines do not stand under the same heading or lead-in", USAGE)
        first = min(numbers) - 1
        gone = [lines[first]]
        original = gate.read(cfg, rel)
        bullet = lines[first].startswith("- ") and not text.startswith("- ")
        lines[first] = ("- " if bullet else "") + text
        fix.check_patterns(rel, lines[first])
        for n in sorted(numbers, reverse=True):
            if n - 1 != first:  # with the lines that belong to it, as `forget` takes it
                start, end = itemblock.span(lines, n - 1)
                forget.check_rest(lines, start, end, [])
                gone.insert(1, "\n".join(lines[start:end]))
                del lines[start:end]
        # A merged line that says nothing (`Links: ...`) empties the file, as a forget would.
        left = "\n".join(lines) + "\n"
        empty = emptyfile.empty(rel, left)
        new = left if empty else writegate.join(lines)
        res = gate.commit(cfg, seg, "merge", rel, new, evidence, delete=empty)
        day = write.today()
        # the line that stays as it was did not leave the vault
        gone = [old for old in gone if old != lines[first]] or gone
        tails = [f" · forgotten {day} · from {rel} · {res.id}"] * len(gone)
        if empty:
            tails[-1] = emptyfile.archive_line("", "forgotten", day, rel, res.id, left)
        kept = [itemblock.stamped(*x) for x in zip(gone, tails, strict=True)]
        hidden = forgotten.private(original)
        forgotten.keep(cfg, seg, "merge-archive", kept, evidence, res.id, hidden=hidden)
        note = forget.left_note(cfg, rel)
    code = gateio.report(res, f"{len(numbers)} lines merged into one in")
    below = [line for block in gone for line in block.split("\n")[1:]]
    if below:
        print("Juno: what belonged to the merged lines went to the archive with them:")
        print("\n".join(f"  {x}" for x in below))
    if note:
        print(note)
    return code
