"""How alike two procedures are, so `/juno:learn` updates the one it already has instead of
adding a near copy (Hermes folds a re-learn into the existing skill; a library of near
duplicates is one of the failure modes the skill-library research names)."""

import re
from collections.abc import Iterable

WORD_RE = re.compile(r"[\w./-]{3,}")
STOP = frozenset(
    "the and then run with from into for that this when each check make sure open use "
    "step steps".split()
)
SAME = 0.6


def words(texts: Iterable[str]) -> set[str]:
    return {w for t in texts for w in WORD_RE.findall(t.casefold()) if w not in STOP}


def similarity(a: Iterable[str], b: Iterable[str]) -> float:
    left, right = words(a), words(b)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def closest(mine: list[str], others: dict[str, list[str]]) -> tuple[str, float] | None:
    """The most alike other procedure at or above `SAME`: (slug, score)."""
    scored = [(similarity(mine, texts), slug) for slug, texts in others.items()]
    best = max(scored, default=(0.0, ""))
    return (best[1], best[0]) if best[0] >= SAME else None
