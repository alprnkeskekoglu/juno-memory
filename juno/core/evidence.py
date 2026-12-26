"""What a vault line rests on, and when to doubt it (#129).

A line is known by its `linekey.key`. Excerpts are at most EXCERPT_CHARS characters, redacted
before they are cut."""

import re
from collections.abc import Collection, Mapping, Sequence
from typing import Any, NamedTuple

from juno.core import cmdseq, commandmask, doubt, fold, mdscan, pitfallfmt, privacy
from juno.core.doubt import disputes as disputes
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
MIN_WORDS = 2  # a sentence of the user must share with a line it is kept for
SRC_USER_RE = re.compile(r"(?:^| · src: )user ([\w-]+)")
TOKEN_RE = re.compile(r"[\w./-]{4,}")
SENTENCE_RE = re.compile(r"(?<=[.!?;])\s+|\n+")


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
    return {key(x): x for x in mdscan.live_rows(text) if x.startswith("- ") and statement(x)}


def clean(text: str, prefixes: Sequence[str], home: str = "") -> str:
    """Secrets and personal data out of the whole text, then one line."""
    safe = privacy.mask(redact(text), prefixes)[0]
    return " ".join((safe.replace(home, "~") if len(home) > 1 else safe).split())


def command(text: str, prefixes: Sequence[str], home: str = "") -> str:
    return clean(commandmask.mask(redact(text)), prefixes, home)


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def run_excerpt(run: Run, prefixes: Sequence[str], home: str = "") -> str:
    """`$ command -> the end of its output`: the error stands last."""
    safe = privacy.mask(commandmask.mask(redact(run.output)), prefixes)[0]
    tail = " | ".join([" ".join(x.split()) for x in safe.splitlines() if x.strip()][-2:])
    tail = tail.replace(home, "~") if len(home) > 1 else tail
    head = f"$ {clip(command(run.command, prefixes, home), COMMAND_CHARS)} -> "
    room = EXCERPT_CHARS - len(head)
    return head + ("…" + tail[-(room - 1) :] if len(tail) > room else tail or "(no output)")


def sentences(text: str) -> list[str]:
    return [x for part in SENTENCE_RE.split(text) if (x := " ".join(part.split()))]


def supporting(text: str, quote: str) -> str:
    """The sentences of a prompt that hold the quote, without their neighbours: those may name
    people or things that have nothing to do with the line."""
    parts = sentences(text)
    folded = [fold.fold(x, "tr") for x in parts]
    at = " ".join(folded).find(fold.fold(quote, "tr"))
    if at < 0 or not quote:
        return ""
    end = at + len(fold.fold(quote, "tr"))
    kept, pos = [], 0
    for part, flat in zip(parts, folded, strict=True):
        if pos < end and pos + len(flat) > at:
            kept.append(part)
        pos += len(flat) + 1
    return " ".join(kept)


def closest(text: str, line: str, preset: str) -> str:
    """The sentence of a prompt that says most of what the line says; "" when none does."""
    about = set(doubt.content(line, preset))
    best = max(
        sentences(text), key=lambda x: len(about & set(doubt.content(x, preset))), default=""
    )
    return best if len(about & set(doubt.content(best, preset))) >= MIN_WORDS else ""


def words_excerpt(text: str, quote: str, prefixes: Sequence[str], home: str = "") -> str:
    """The user's sentence that holds `quote`, cut around it when it is long; "" when the privacy
    scan finds something in it: the excerpt is a copy, so nothing is lost but the copy."""
    said = supporting(text, quote)
    if not said or privacy.scan(said, prefixes):
        return ""
    safe = clean(said, prefixes, home)
    room = EXCERPT_CHARS - len('user: ""')
    at = max(safe.casefold().find(clean(quote, prefixes, home).casefold()), 0)
    start = max(min(at - room // 4, len(safe) - room), 0)
    shown = safe[start:]
    return f'user: "{clip("…" + shown[1:] if start else shown, room)}"'


def given(text: str, prefixes: Sequence[str], home: str = "") -> str:
    """The evidence as it was given, when no command and no prompt holds it."""
    safe = "" if privacy.scan(text, prefixes) else command(text, prefixes, home)
    return clip(safe, EXCERPT_CHARS)


def tokens(text: str) -> set[str]:
    return set(TOKEN_RE.findall(fold.fold(text)))


def match(runs: Sequence[Run], proof: str, said: str) -> int | None:
    """The run a line was learned from: the one its evidence quotes, else the one holding most of
    the evidence's words; a failed run and the later one win a tie."""
    folded, wanted, about = " ".join(fold.fold(proof).split()), tokens(proof), tokens(said)
    best: tuple[float, int] | None = None
    for index, run in enumerate(runs):
        ran = run.command
        if "[" in proof:  # copied from the digest, where the command is masked
            ran += "\n" + commandmask.shown(ran)
        hay = " ".join(fold.fold(f"{ran}\n{run.output[:1000]}\n{run.output[-4000:]}").split())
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


def unresolved(
    runs: Sequence[Run], index: int, line: str = "", stopwords: Collection[str] = ()
) -> bool:
    """No later related command passed, nor another one that the line names as the way to go. A
    look-around command has no failure to resolve."""
    failed = runs[index]
    if not failed.failed or not cmdseq.counts(failed.command):
        return False
    return not any(
        cmdseq.related(failed.command, r.command)
        or doubt.answered(failed.command, r.command, line, stopwords)
        for r in runs[index + 1 :]
        if not r.failed
    )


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
