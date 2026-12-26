"""Near-duplicate detection and merging for pitfalls.md lines.

A pitfall line is `- text · triggers: a, b · evidence; segment 1234abcd · 2026-01-01`.
Two lines look like the same failure when their texts share most of their words, or when their
evidence quotes the same error message; which of these may be merged unasked is `dupcand.find`.
"""

import difflib
import re

from juno.core import fold, pitfallfmt, topics, writegate

WORD_RE = re.compile(r"[\w.=-]+")
MIN_WORD = 4
MIN_SHARED = 4
OVERLAP = 0.6
ERROR_MIN_CHARS = 20
ERROR_MIN_WORDS = 3


def words(text: str, preset: str = "none") -> set[str]:
    return {w for w in WORD_RE.findall(fold.fold(text, preset)) if len(w) >= MIN_WORD}


def near_text(a: str, b: str, preset: str = "none") -> bool:
    """Same wording (writegate's ratio) or most of the shorter text's words shared."""
    fa, fb = fold.fold(a, preset), fold.fold(b, preset)
    if fa == fb:
        return True
    if difflib.SequenceMatcher(None, fa, fb, autojunk=False).ratio() >= writegate.NEAR_RATIO:
        return True
    wa, wb = words(a, preset), words(b, preset)
    shared = len(wa & wb)
    return shared >= MIN_SHARED and shared / min(len(wa), len(wb)) >= OVERLAP


def error_pieces(evidence: str, preset: str = "none") -> list[str]:
    pieces = [fold.fold(p, preset) for p in evidence.split("; ")]
    return [p for p in pieces if len(p) >= ERROR_MIN_CHARS and len(p.split()) >= ERROR_MIN_WORDS]


def same_error(a: str, b: str, preset: str = "none") -> bool:
    pa, pb = error_pieces(a, preset), error_pieces(b, preset)
    return any(x in y or y in x for x in pa for y in pb)


def split(line: str) -> tuple[str, list[str], str] | None:
    """(text, triggers, evidence) of a pitfall line, or None when it is malformed."""
    found = topics.pitfall_line(line)
    if found is None:
        return None
    return found["text"], found["triggers"], found["evidence"].rsplit("; segment ", 1)[0]


def merge(
    old: str,
    text: str,
    triggers: list[str],
    evidence: str,
    sid8: str,
    today: str,
    preset: str = "none",
    guard: str = "",
    keep_text: bool = False,
) -> str:
    """Update `old` with a new sighting: longer text (and its evidence) wins, triggers unite, and
    the line keeps the patterns it has (`guard` fills an empty place, an error pattern never comes
    with a merge: it changes how the line is delivered).

    The old text and evidence stay with `keep_text`, when only a model said the two are one
    lesson, and whenever the line has a pattern: that was written for this text. A line that would
    grow too long goes without the new triggers, or takes the date alone."""
    have, kept = split(old), pitfallfmt.parse(old)
    if have is None or kept is None:
        return old
    old_text, old_triggers, old_evidence = have
    longer = len(old_text.rstrip(".")) >= len(text.rstrip("."))
    keep_old = keep_text or bool(kept.guard or kept.error) or longer
    chosen = old_text if keep_old else text
    proof = f"{old_evidence if keep_old else evidence}; segment {sid8}"
    for extra in (triggers, []):
        seen: dict[str, str] = {}
        for trigger in [*old_triggers, *extra]:
            seen.setdefault(fold.fold(trigger, preset), trigger)
        row = pitfallfmt.render(
            pitfallfmt.Fields(
                chosen,
                ", ".join(list(seen.values())[: topics.MAX_TRIGGERS]) or "-",
                kept.evidence if keep_text else proof,
                today,
                kept.guard or guard,
                kept.error,
            )
        )
        if len(row) <= topics.PITFALL_LINE_CHARS:
            return row
    return pitfallfmt.render(kept._replace(date=today))


def pairs(text: str, preset: str = "none") -> list[tuple[int, int]]:
    """1-based file line numbers of every near-duplicate pair among the pitfall lines."""
    rows = [
        (n, found)
        for n, row in enumerate(text.splitlines(), 1)
        if row.startswith("- ") and (found := split(row)) is not None
    ]
    return [
        (a, b)
        for (a, x), (b, y) in ((p, q) for i, p in enumerate(rows) for q in rows[i + 1 :])
        if near_text(x[0], y[0], preset) or same_error(x[2], y[2], preset)
    ]
