import shlex

from juno.core import dupcand

FRAGMENT = 40


def fragment(text: str) -> str:
    """The start of a line's text, cut at a word, for `--was`."""
    cut = text[:FRAGMENT]
    return cut if len(text) <= FRAGMENT else cut.rsplit(" ", 1)[0]


def line(rel: str, rows: list[str], text: str, acked: frozenset[dupcand.Pair], preset: str) -> str:
    """One line about the row that may teach the same lesson as the one just written (`text`),
    with both commands ready to run; empty without one."""
    index = next((i for i, row in enumerate(rows) if dupcand.text_of(row) == text), None)
    found = dupcand.partner(rows, index, acked, preset) if index is not None else None
    if index is None or found is None:
        return ""
    other, sign = found
    pair = sorted((other, index))
    ref = shlex.quote(f"{rel}:" + ",".join(str(i + 1) for i in pair))
    was = " ".join(f"--was {shlex.quote(fragment(dupcand.text_of(rows[i])))}" for i in pair)
    merge = dupcand.merge_command(ref, was, [rows[i] for i in pair])
    return (
        f"Juno: line {index + 1} may repeat line {other + 1} ({sign}). One lesson: {merge}; "
        f"two lessons: juno fix --distinct {ref} {was} --evidence E"
    )
