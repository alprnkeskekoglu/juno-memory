"""How alike two procedures are, so `/juno:learn` updates the one it already has instead of
adding a near copy (Hermes folds a re-learn into the existing skill; a library of near
duplicates is one of the failure modes the skill-library research names).

Three signals (#82): the word sets of title and steps, normalised so a path, a placeholder's
spelling or a literal id does not count as a difference; the ordered command skeleton of the
steps; and the same repo plus a shared specific trigger, which lowers the word threshold."""

import re
from collections.abc import Iterable, Sequence
from typing import NamedTuple

from juno.core import cmdseq

WORD_RE = re.compile(r"[\w./-]{3,}")
STOP = frozenset(
    "the and then run with from into for that this when each check make sure open use "
    "step steps".split()
)
SAME = 0.6
NEAR = 0.4  # the word threshold for the same repo and a shared specific trigger
SKELETON = 0.7  # the share of the longer command skeleton the two have in order
SKELETON_MIN = 3  # a shorter skeleton says too little (`git tag`, `git push`)

PLACEHOLDER_RE = re.compile(r"<[A-Za-z][\w \-]{0,30}>")
TICKET_RE = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")
UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b")
HEX_RE = re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}\b")
LONG_DIGITS_RE = re.compile(r"\d{6,}")  # a run id or a timestamp; not a port, version or year
PLACEHOLDER = "placeholder"

CODE_RE = re.compile(r"`([^`]+)`")
LEAD_WORDS = frozenset({"run", "runs", "execute", "call", "invoke"})
SCRIPT_RE = re.compile(r"^(?:\.{0,2}/)?[\w./-]*\.(?:py|sh|js|mjs|cjs|ts|rb|pl|bash|zsh)$")
PROSE = frozenset(
    "to for and with then on in into the a an of against from until so as at by".split()
)
EDGE = ",.;:()'\""


class Proc(NamedTuple):
    texts: Sequence[str]  # title and steps
    repos: Sequence[str] = ()
    triggers: Sequence[str] = ()


class Near(NamedTuple):
    slug: str
    score: float
    reason: str  # "words", "repo and trigger" or "commands"


def normal(text: str) -> str:
    """The text without what does not tell two flows apart: `<placeholders>` (however spelled),
    ticket keys, uuids and hex hashes are gone. A placeholder is dropped rather than made one
    shared word, which would make any two short procedures alike."""
    text = PLACEHOLDER_RE.sub(" ", text)
    text = UUID_RE.sub(" ", TICKET_RE.sub(" ", text))
    return HEX_RE.sub(" ", text.casefold())


def word(raw: str) -> str:
    """A path is its last segment: `/abs/repo/scripts/tool.py` and `tool.py` are one word."""
    raw = raw.rstrip("/")
    return raw.rsplit("/", 1)[-1] if "/" in raw else raw


def words(texts: Iterable[str]) -> set[str]:
    """The normalised words of 3+ characters, without stop words and long digit runs."""
    found = {word(w) for t in texts for w in WORD_RE.findall(normal(t))}
    return {w for w in found if len(w) >= 3 and w not in STOP and not LONG_DIGITS_RE.search(w)}


def similarity(a: Iterable[str], b: Iterable[str]) -> float:
    left, right = words(a), words(b)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def step_command(step: str) -> list[str]:
    """The shapes a step runs: its backticked commands, or else the first command in its prose
    (a script, an interpreter, or the word after `run`), with a prose word after it dropped."""
    codes = CODE_RE.findall(step)
    if codes:
        return [s for code in codes for t in cmdseq.parts(code) if (s := cmdseq.part_shape(t))]
    tokens = [t.strip(EDGE) for t in PLACEHOLDER_RE.sub(PLACEHOLDER, step).split()]
    for i, token in enumerate(tokens):
        lead = i > 0 and tokens[i - 1].casefold() in LEAD_WORDS
        if not (lead or SCRIPT_RE.match(token) or cmdseq.INTERPRETER_RE.match(token)):
            continue
        rest = tokens[i:]
        if len(rest) > 1 and rest[1].casefold() in PROSE:
            rest = rest[:1]
        found = cmdseq.part_shape(rest) if rest[0] else ""
        if found:
            return [found]
    return []


def skeleton(steps: Iterable[str]) -> list[str]:
    return [s for step in steps for s in step_command(step)]


def lcs(a: Sequence[str], b: Sequence[str]) -> int:
    row = [0] * (len(b) + 1)
    for x in a:
        prev = 0
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], prev + 1 if x == y else max(row[j], row[j - 1])
    return row[-1]


def skeleton_score(a: Sequence[str], b: Sequence[str]) -> float:
    """How much of the longer skeleton the two run in the same order; 0 under `SKELETON_MIN`."""
    if min(len(a), len(b)) < SKELETON_MIN:
        return 0.0
    return lcs(a, b) / max(len(a), len(b))


def kin(a: Proc, b: Proc) -> bool:
    """The same repo (both name one) and a shared trigger that is not a plain word."""
    shared = set(a.triggers) & set(b.triggers)
    return bool(set(a.repos) & set(b.repos)) and any(not t.isalpha() for t in shared)


def verdict(a: Proc, b: Proc) -> tuple[float, str] | None:
    """(score, reason) when the two are alike, else None."""
    score = similarity(a.texts, b.texts)
    if score >= SAME:
        return score, "words"
    if score >= NEAR and kin(a, b):
        return score, "repo and trigger"
    steps = skeleton_score(skeleton(a.texts[1:]), skeleton(b.texts[1:]))
    if steps >= SKELETON:
        return steps, "commands"
    return None


def nearest(mine: Proc, others: dict[str, Proc]) -> Near | None:
    """The most alike other procedure: a word match first, then the highest score."""
    found = [(v, slug) for slug, other in others.items() if (v := verdict(mine, other))]
    if not found:
        return None
    (score, reason), slug = max(found, key=lambda f: (f[0][1] == "words", f[0][0]))
    return Near(slug, score, reason)


def why(near: Near) -> str:
    """Why it is alike: the shared words, or the same commands in order."""
    if near.reason == "commands":
        return f"the same commands in order, {near.score:.2f}"
    if near.reason == "repo and trigger":
        return f"same repo and trigger, words {near.score:.2f}"
    return f"{near.score:.2f}"


def closest(mine: list[str], others: dict[str, list[str]]) -> tuple[str, float] | None:
    """The most alike other procedure by title and steps alone: (slug, score)."""
    near = nearest(Proc(mine), {slug: Proc(texts) for slug, texts in others.items()})
    return (near.slug, near.score) if near else None
