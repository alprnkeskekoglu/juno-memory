"""Doctor lines about pitfalls.md copies: near duplicates (WARN) and possible ones (INFO, #8).

Both are cleared by merging the lines, or by saying they are two lessons, which sticks."""

from collections.abc import Collection

from juno.core import dupcand, pitfalldup

Check = tuple[str, str, str]
SHOWN = 5
SPLIT = (
    "`juno fix --distinct pitfalls.md:<a>,<b> --was '<fragment>' --was '<fragment>' "
    "--evidence '<why>'`"
)


def listed(groups: list[str]) -> str:
    return ", ".join(groups[:SHOWN]) + (", ..." if len(groups) > SHOWN else "")


def pitfall_checks(text: str, preset: str, acked: Collection[dupcand.Pair] = ()) -> list[Check]:
    lines = text.splitlines()
    out: list[Check] = []
    twins = [
        (a, b)
        for a, b in pitfalldup.pairs(text, preset)
        if dupcand.pair_key(dupcand.text_of(lines[a - 1]), dupcand.text_of(lines[b - 1]))
        not in acked
    ]
    if twins:
        shown = listed([f"{a}/{b}" for a, b in twins])
        out.append(
            (
                "WARN",
                "pitfalls",
                f"pitfalls.md: {len(twins)} near-duplicate pair{'s' if len(twins) > 1 else ''} "
                f"(lines {shown}); keep the better one and remove the other with "
                "juno forget pitfalls.md:<line> --was '<fragment>' --evidence '<why>', or, when "
                f"they are two lessons, say so with {SPLIT}",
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
                "consolidate pitfalls.md` lists them. One lesson: `juno fix --merge "
                f"pitfalls.md:<a>,<b> ...`; two lessons: {SPLIT}",
            )
        )
    return out
