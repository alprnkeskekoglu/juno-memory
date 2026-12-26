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
ISO_TIME_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"
)
RUN_DIGITS = 10  # a ticket-shaped key with this many digits is a run id (`RUN-202601010000`)
# Names of standards and encodings that have the ticket shape (`UTF-8`, `SHA-256`, `ISO-8601`).
STANDARDS = frozenset(
    "UTF UCS SHA MD AES RSA ISO RFC CVE PEP HTTP TLS SSL IPV EC CP LATIN WINDOWS X".split()
)
DATE8_RE = re.compile(r"(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])")
ID_PATTERNS = (  # in priority: an earlier kind wins where two overlap
    ("timestamp", ISO_TIME_RE),
    ("uuid", UUID_RE),
    ("ticket", TICKET_RE),
    ("hash", HEX_RE),
    ("number", LONG_DIGITS_RE),
)
Span = tuple[int, int, str]  # start, end and kind: timestamp, uuid, run-id, ticket, hash, number


def kept_literal(text: str, start: int, end: int, kind: str) -> bool:
    """A match that is no id: a standard's name (`UTF-8`, `CVE-2024-1234`), a digit run that
    is part of a dotted version or decimal, or a bare `YYYYMMDD` date."""
    token = text[start:end]
    if kind == "ticket":
        return token.split("-", 1)[0] in STANDARDS or re.match(r"-\d", text[end:]) is not None
    if kind == "number":
        dotted = re.search(r"\d\.$", text[:start]) or re.match(r"\.\d", text[end:])
        return bool(dotted) or DATE8_RE.fullmatch(token) is not None
    return False


def id_spans(text: str) -> list[Span]:
    """Where `text` holds a run-specific value, with the shapes `normal` drops for the alike
    check (#82) plus ISO timestamps: ticket keys (`run-id` when the number has `RUN_DIGITS`),
    uuids, hex hashes and 6+ digit runs. `<placeholders>` are left alone (#92)."""
    taken = [(m.start(), m.end()) for m in PLACEHOLDER_RE.finditer(text)]
    out: list[Span] = []
    for kind, pattern in ID_PATTERNS:
        for m in pattern.finditer(text):
            start, end = m.span()
            if any(start < e and s < end for s, e in taken):
                continue
            taken.append((start, end))
            if kept_literal(text, start, end, kind):
                continue
            digits = m.group().rsplit("-", 1)[-1]
            named = "run-id" if kind == "ticket" and len(digits) >= RUN_DIGITS else kind
            out.append((start, end, named))
    return sorted(out)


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
    when: str = ""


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


TRIVIAL_DIRS = frozenset({"", ".", "..", "~"})


def parent(path: str) -> str:
    """The folder a path's last segment sits in, "" when there is none."""
    segments = path.rstrip("/").split("/")
    return segments[-2].casefold() if len(segments) > 1 and segments[-2] not in TRIVIAL_DIRS else ""


def path_words(raw: str) -> set[str]:
    """A path is its last segment, plus `folder/name` when it names a folder:
    `/abs/repo/scripts/tool.py` and `scripts/tool.py` share both, `tool.py` the first, and
    `api/deploy.sh` and `web/deploy.sh` only the name."""
    if "/" not in raw:
        return {raw}
    name = raw.rstrip("/").rsplit("/", 1)[-1]
    folder = parent(raw)
    return {name, f"{folder}/{name}"} if folder else {name}


def folders(texts: Iterable[str]) -> dict[str, set[str]]:
    """The folders each named file sits in, for paths that name one."""
    out: dict[str, set[str]] = {}
    for t in texts:
        for w in WORD_RE.findall(normal(t)):
            if "/" in w and (folder := parent(w)):
                out.setdefault(w.rstrip("/").rsplit("/", 1)[-1], set()).add(folder)
    return out


def other_paths(a: Iterable[str], b: Iterable[str]) -> bool:
    """One file name in different folders on the two sides (`api/deploy.sh`, `web/deploy.sh`):
    the same steps for another place, not a copy."""
    left, right = folders(a), folders(b)
    return any(not left[name] & right[name] for name in left.keys() & right.keys())


def words(texts: Iterable[str]) -> set[str]:
    """The normalised words of 3+ characters, without stop words and long digit runs."""
    found = {p for t in texts for w in WORD_RE.findall(normal(t)) for p in path_words(w)}
    return {w for w in found if len(w) >= 3 and w not in STOP and not LONG_DIGITS_RE.search(w)}


def similarity(a: Iterable[str], b: Iterable[str]) -> float:
    left, right = words(a), words(b)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


Step = tuple[str, str]  # the script's folder ("" when not named) and the command's shape


def located(tokens: list[str], shape: str) -> Step:
    """The shape with the folder of the script it names, when a path names one."""
    name = shape.split()[0]
    for token in tokens[:3]:
        if "/" in token and token.rstrip("/").rsplit("/", 1)[-1].casefold() == name:
            return parent(token), shape
    return "", shape


def step_tokens(step: str) -> list[tuple[list[str], str]]:
    """The tokens and the shape of each command a step runs: its backticked ones, or else the
    first command in its prose (a script, an interpreter, or the word after `run` that is no
    prose word), up to the next prose word."""
    codes = CODE_RE.findall(step)
    if codes:
        return [(t, s) for code in codes for t in cmdseq.parts(code) if (s := cmdseq.part_shape(t))]
    tokens = [t.strip(EDGE) for t in PLACEHOLDER_RE.sub(PLACEHOLDER, step).split()]
    for i, token in enumerate(tokens):
        if not token or token.casefold() in PROSE:
            continue
        lead = i > 0 and tokens[i - 1].casefold() in LEAD_WORDS
        if not (lead or SCRIPT_RE.match(token) or cmdseq.INTERPRETER_RE.match(token)):
            continue
        prose = (n for n, t in enumerate(tokens[i:]) if n and t.casefold() in PROSE)
        rest = ["<>" if t == PLACEHOLDER else t for t in tokens[i : i + next(prose, len(tokens))]]
        found = cmdseq.part_shape(rest)
        if found:
            return [(rest, found)]
    return []


def step_command(step: str) -> list[Step]:
    return [located(tokens, shape) for tokens, shape in step_tokens(step)]


def skeleton(steps: Iterable[str]) -> list[Step]:
    return [s for step in steps for s in step_command(step)]


def same_step(x: Step, y: Step) -> bool:
    """One command: the same shape, and the same folder when both name one."""
    return x[1] == y[1] and (not x[0] or not y[0] or x[0] == y[0])


def lcs(a: Sequence[Step], b: Sequence[Step]) -> int:
    row = [0] * (len(b) + 1)
    for x in a:
        prev = 0
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], prev + 1 if same_step(x, y) else max(row[j], row[j - 1])
    return row[-1]


def skeleton_score(a: Sequence[Step], b: Sequence[Step]) -> float:
    """The share of the longer skeleton the shorter covers, when the shorter runs wholly inside
    it in order: steps left out are fine, a step run differently is not (two flows that share
    lint, types and tests but end in a tag or a PR are not alike). 0 under `SKELETON_MIN`."""
    short, long = sorted((a, b), key=len)
    if len(short) < SKELETON_MIN or lcs(short, long) < len(short):
        return 0.0
    return len(short) / len(long)


def kin(a: Proc, b: Proc) -> bool:
    """The same repo (both name one) and a shared trigger that is not a plain word."""
    shared = set(a.triggers) & set(b.triggers)
    return bool(set(a.repos) & set(b.repos)) and any(not t.isalpha() for t in shared)


def verdict(a: Proc, b: Proc) -> tuple[float, str] | None:
    """(score, reason) when the two are alike, else None. Two procedures scoped to different
    repos, or naming one script in different folders, are never alike: the same flow for
    another repo or app is its own procedure."""
    if a.repos and b.repos and not set(a.repos) & set(b.repos):
        return None
    if other_paths(a.texts, b.texts):
        return None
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
