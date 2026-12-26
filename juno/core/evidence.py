"""What a vault line rests on, and when to doubt it (#129).

A line is known by its `linekey.key`. Excerpts are at most EXCERPT_CHARS characters, redacted
before they are cut."""

import re
from collections.abc import Collection, Mapping, Sequence
from typing import Any, NamedTuple

from juno.core import cmdseq, fold, pitfallfmt, privacy
from juno.core.linekey import SOURCE_RE, key, source_start, statement
from juno.core.redact import redact

EXCERPT_CHARS = 300
COMMAND_CHARS = 140
MAX_EXCERPTS = 3
TEXT_CHARS = 160
TRACKED = ("knowledge/", "projects/")
PITFALLS = "pitfalls.md"
UNRESOLVED, CORRECTED, CONTRADICTED, NEWER = "unresolved", "corrected", "contradicted", "newer"
REASONS = {
    UNRESOLVED: "its session ended with the same command still failing",
    CORRECTED: "the user corrected it in the session that wrote it",
    CONTRADICTED: "a later session contradicted it",
    NEWER: "a newer line on the same subject says otherwise",
}
RATE_DAYS = 14
MATCH_SHARE = 0.6
SAME_SUBJECT = 0.6
SRC_USER_RE = re.compile(r"(?:^| · src: )user ([\w-]+)")
TOKEN_RE = re.compile(r"[\w./-]{4,}")
NUMBER_RE = re.compile(r"(?<![\w.])\d+(?:\.\d+)*(?![\w])")
NEGATION_RE = re.compile(r"\b(?:never|not|no|don't|cannot|can't|without|isn't|doesn't)\b", re.I)


class Run(NamedTuple):
    command: str
    failed: bool
    output: str


def tracked(rel: str) -> bool:
    return rel == PITFALLS or rel.startswith(TRACKED)


def cited(line: str) -> str:
    """The evidence text a line carries, without its segment; "" for a `src:` reference."""
    fields = pitfallfmt.parse(line)
    if fields:
        return re.sub(r"; segment [0-9a-f]{8}$", "", fields.evidence)
    start = source_start(line)
    return SOURCE_RE.sub("", line[start + 1 :]) if start < len(line) else ""


def lines_of(text: str) -> dict[str, str]:
    """key -> line for every bullet of a file."""
    return {key(x): x for x in text.splitlines() if x.startswith("- ") and statement(x)}


def clean(text: str, prefixes: Sequence[str], home: str = "") -> str:
    """Secrets and personal data out of the whole text, then one line."""
    safe = privacy.mask(redact(text), prefixes)[0]
    return " ".join((safe.replace(home, "~") if len(home) > 1 else safe).split())


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def run_excerpt(run: Run, prefixes: Sequence[str], home: str = "") -> str:
    """`$ command -> the end of its output`: the error stands last."""
    safe = privacy.mask(redact(run.output), prefixes)[0]
    tail = " | ".join([" ".join(x.split()) for x in safe.splitlines() if x.strip()][-2:])
    tail = tail.replace(home, "~") if len(home) > 1 else tail
    head = f"$ {clip(clean(run.command, prefixes, home), COMMAND_CHARS)} -> "
    room = EXCERPT_CHARS - len(head)
    return head + ("…" + tail[-(room - 1) :] if len(tail) > room else tail or "(no output)")


def words_excerpt(text: str, quote: str, prefixes: Sequence[str], home: str = "") -> str:
    """The user's words, cut around `quote` when they are long."""
    safe = clean(text, prefixes, home)
    room = EXCERPT_CHARS - len('user: ""')
    at = max(safe.casefold().find(clean(quote, prefixes, home).casefold()), 0) if quote else 0
    start = max(min(at - room // 4, len(safe) - room), 0)
    shown = safe[start:]
    return f'user: "{clip("…" + shown[1:] if start else shown, room)}"'


def tokens(text: str) -> set[str]:
    return set(TOKEN_RE.findall(fold.fold(text)))


def match(runs: Sequence[Run], proof: str, said: str) -> int | None:
    """The run a line was learned from: the one its evidence quotes, else the one holding most of
    the evidence's words; a failed run and the later one win a tie."""
    folded, wanted, about = " ".join(fold.fold(proof).split()), tokens(proof), tokens(said)
    best: tuple[float, int] | None = None
    for index, run in enumerate(runs):
        hay = " ".join(
            fold.fold(f"{run.command}\n{run.output[:1000]}\n{run.output[-4000:]}").split()
        )
        have = set(TOKEN_RE.findall(hay))
        shared = wanted & have
        if len(folded) >= 8 and folded in hay:
            score = 10.0
        elif len(shared) >= 2 and len(shared) >= MATCH_SHARE * len(wanted):
            score = len(shared) / len(wanted)
        else:
            continue
        score += 0.5 * run.failed + (len(about & have) / len(about) if about else 0)
        if best is None or score >= best[0]:
            best = (score, index)
    return best[1] if best else None


def unresolved(runs: Sequence[Run], index: int) -> bool:
    """No later related command passed. A look-around command has no failure to resolve."""
    failed = runs[index]
    if not failed.failed or not cmdseq.counts(failed.command):
        return False
    return not any(
        not r.failed and cmdseq.related(failed.command, r.command) for r in runs[index + 1 :]
    )


def words(text: str, preset: str, stopwords: Collection[str]) -> set[str]:
    return fold.meaningful_words(text, preset, stopwords)


def disputes(new: str, old: str, preset: str, stopwords: Collection[str]) -> bool:
    """Two statements on the same subject of which one denies the other or gives another number."""
    a, b = words(new, preset, stopwords), words(old, preset, stopwords)
    if min(len(a), len(b)) < 3 or len(a & b) < SAME_SUBJECT * min(len(a), len(b)):
        return False
    if bool(NEGATION_RE.search(new)) != bool(NEGATION_RE.search(old)):
        return True
    have, had = set(NUMBER_RE.findall(new)), set(NUMBER_RE.findall(old))
    return bool(have and had) and not have & had


def merged(groups: Sequence[Sequence[Mapping[str, Any]]]) -> list[dict[str, Any]]:
    """The newest MAX_EXCERPTS excerpts of several lines, each text once, oldest first."""
    seen: dict[str, dict[str, Any]] = {}
    for item in sorted((dict(x) for g in groups for x in g), key=lambda x: float(x.get("t") or 0)):
        seen.pop(str(item.get("text")), None)
        seen[str(item.get("text"))] = item
    return list(seen.values())[-MAX_EXCERPTS:]


def rate(rows: Sequence[Mapping[str, Any]], now: float) -> tuple[int, int]:
    """(checked, shown): doubtful lines injected in a session within RATE_DAYS, and those of them
    whose evidence that session opened afterwards."""
    since = now - RATE_DAYS * 86400
    shown: dict[tuple[str, str], float] = {}
    for row in rows:
        if row["ev"] == "doubt_shown" and row["t"] >= since:
            shown.setdefault((str(row["sid8"]), str(row.get("item"))), float(row["t"]))
    opened = {
        (str(r["sid8"]), str(r.get("item")))
        for r in rows
        if r["ev"] == "evidence"
        and float(r["t"]) >= shown.get((str(r["sid8"]), str(r.get("item"))), float("inf"))
    }
    return len(opened), len(shown)
