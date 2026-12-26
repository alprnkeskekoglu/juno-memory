"""Doctor lines about pitfalls.md copies: near duplicates (WARN) and possible ones (INFO, #8).

Both are cleared by merging the lines, or by saying they are two lessons, which sticks."""

from collections.abc import Collection

from juno.core import dupcand, mdscan

Check = tuple[str, str, str]
SHOWN = 5
WHY = "--was '<fragment>' --evidence '<why>'"
SPLIT = (
    "`juno fix --distinct pitfalls.md:<a>,<b> --was '<fragment>' --was '<fragment>' "
    "--evidence '<why>'`"
)


def listed(groups: list[str]) -> str:
    return ", ".join(groups[:SHOWN]) + (", ..." if len(groups) > SHOWN else "")


def keep_note(lines: list[str], a: int, b: int) -> str:
    """Which line of a pair stays because it has a pattern, and the command for the other one."""
    index, several = dupcand.keeper([lines[a - 1], lines[b - 1]])
    if several:
        return f"{a} and {b} both have a guard, keep the one `juno guard list` shows as active"
    if index is None:
        return ""
    stays, goes = (a, b) if index == 0 else (b, a)
    return f"keep {stays}, it has a pattern: juno forget pitfalls.md:{goes} {WHY}"


def advice(kept: list[str], count: int) -> str:
    """What to do about `count` pairs; `kept`: the notes of those with a pattern."""
    plain = f"keep the better one and remove the other with juno forget pitfalls.md:<line> {WHY}"
    notes = kept[:SHOWN] + (["`juno consolidate pitfalls.md` names the rest"] * (len(kept) > SHOWN))
    return "; ".join([*notes, *([plain] if count > len(kept) else [])])


def pitfall_checks(text: str, preset: str, acked: Collection[dupcand.Pair] = ()) -> list[Check]:
    lines = mdscan.live_rows(text)
    out: list[Check] = []
    twins = [
        (a, b)
        for a, b in dupcand.pairs(text, preset)
        if dupcand.pair_key(dupcand.text_of(lines[a - 1]), dupcand.text_of(lines[b - 1]))
        not in acked
    ]
    if twins:
        shown = listed([f"{a}/{b}" for a, b in twins])
        kept = [note for a, b in twins if (note := keep_note(lines, a, b))]
        out.append(
            (
                "WARN",
                "pitfalls",
                f"pitfalls.md: {len(twins)} near-duplicate pair{'s' if len(twins) > 1 else ''} "
                f"(lines {shown}); {advice(kept, len(twins))}, or, when they are two lessons, "
                f"say so with {SPLIT}",
            )
        )
    pairs = {frozenset(pair) for pair in twins}
    found = [
        numbers
        for _, numbers in dupcand.groups(list(enumerate(lines, 1)), acked, preset)
        if frozenset(numbers) not in pairs
    ]
    if found:
        plural = "s" if len(found) > 1 else ""
        out.append(
            (
                "INFO",
                "possible duplicates",
                f"pitfalls.md: {len(found)} group{plural} of lines share an error or a specific "
                f"trigger (lines {listed(['/'.join(map(str, g)) for g in found])}); `juno "
                "consolidate pitfalls.md` lists them with ready commands, which keep a line that "
                "has a pattern. One lesson: `juno fix --merge "
                f"pitfalls.md:<a>,<b> ...`; two lessons: {SPLIT}",
            )
        )
    return out
