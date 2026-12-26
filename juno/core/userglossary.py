"""The user's own synonym groups, `glossary.md` at the vault root, for `juno search` and the
recall prefetch (#105).

Each list line is one group, `- auth = authentication = login`: every term stands for every
other, in any language. Blank lines, headings, HTML comments and other text are ignored. Terms
are compared on folded text (`fold.fold` with the preset), whole words only, a multi-word term
as a phrase. A term under 3 letters never expands, except a 2-letter all-caps abbreviation
written that way in the file (`PR`, `CI`). One expansion adds at most 8 words per matched term
and 16 per query. The file is read up to 64 KiB and 512 lines (adapters/glossaryio.py).
"""

import re
from collections.abc import Collection
from dataclasses import dataclass, field

from juno.core import fold, itemblock, mdscan
from juno.core.errors import CAP, FORMAT, LENGTH, MISSING, Refused

REL = "glossary.md"
MAX_BYTES = 64 * 1024
MAX_LINES = 512
TERM_WORDS = 8
QUERY_WORDS = 16
TERM_MIN = 3
TERM_MAX = 60
LINE_MAX = 300
LIST_RE = re.compile(r"^[ \t]{0,3}[-*+][ \t]+(.*)$")
WORD_RE = re.compile(r"\w+")
UNPARSED = "unparsed"
SINGLE = "single"


@dataclass(frozen=True)
class Term:
    text: str  # as written in the file
    key: str  # folded words joined by one space
    expands: bool


@dataclass(frozen=True)
class Line:
    number: int  # 1-based line of the file
    raw: str
    terms: tuple[Term, ...]  # empty when the line cannot be parsed
    problem: str = ""  # "", UNPARSED or SINGLE


@dataclass(frozen=True)
class Glossary:
    lines: tuple[Line, ...] = ()
    over: bool = False  # the file goes past the read limit
    index: dict[str, list[tuple[Term, int]]] = field(default_factory=dict)  # key -> (term, line)
    longest: int = 0  # most words in one term

    def group_lines(self) -> list[Line]:
        return [line for line in self.lines if line.terms]


def key_of(text: str, preset: str) -> str:
    return " ".join(WORD_RE.findall(fold.fold(text, preset)))


def expands(text: str) -> bool:
    letters = text.replace(" ", "")
    if len(letters) >= TERM_MIN:
        return True
    return len(letters) == 2 and letters.isalpha() and letters.isupper()


def split_terms(body: str) -> list[str]:
    return [" ".join(part.split()) for part in body.split("=")]


def parse_line(number: int, raw: str, preset: str) -> Line | None:
    """The group of one list line; None for a line that is not a list line."""
    match = LIST_RE.match(raw)
    if not match:
        return None
    terms: list[Term] = []
    seen: set[str] = set()
    for text in split_terms(match.group(1)):
        key = key_of(text, preset)
        if not key or len(text) > TERM_MAX:
            return Line(number, raw, (), UNPARSED)
        if key not in seen:
            seen.add(key)
            terms.append(Term(text, key, expands(text)))
    return Line(number, raw, tuple(terms), SINGLE if len(terms) < 2 else "")


def parse(text: str, preset: str, over: bool = False) -> Glossary:
    lines: list[Line] = []
    index: dict[str, list[tuple[Term, int]]] = {}
    longest = 0
    for number, raw in enumerate(mdscan.live_rows(text), 1):
        line = parse_line(number, raw, preset)
        if line is None:
            continue
        lines.append(line)
        if line.problem:
            continue
        for term in line.terms:
            index.setdefault(term.key, []).append((term, len(lines) - 1))
            longest = max(longest, term.key.count(" ") + 1)
    return Glossary(tuple(lines), over, index, longest)


def expand(
    glossary: Glossary, query: str, preset: str, skip: Collection[str] = ()
) -> dict[str, list[str]]:
    """The synonyms each glossary term in `query` adds, keyed by the term as the file writes it:
    no term the query already holds, none in `skip` (folded words another expansion added), each
    word once, at most TERM_WORDS words per term and QUERY_WORDS per query."""
    if not glossary.index:
        return {}
    words = WORD_RE.findall(fold.fold(query, preset))
    present: list[str] = []
    for start in range(len(words)):
        for size in range(min(glossary.longest, len(words) - start), 0, -1):
            present.append(" ".join(words[start : start + size]))
    typed = set(present)
    taken = typed | {key_of(word, preset) for word in skip}
    out: dict[str, list[str]] = {}
    budget = QUERY_WORDS
    for key in dict.fromkeys(present):
        found = [(term, at) for term, at in glossary.index.get(key, []) if term.expands]
        if not found or budget <= 0:
            continue
        room = min(TERM_WORDS, budget)
        added: list[str] = []
        for _, position in found:
            for term in glossary.lines[position].terms:
                size = term.key.count(" ") + 1
                if term.key in taken or size > room:
                    continue
                taken.add(term.key)
                added.append(term.text)
                room -= size
                budget -= size
        if added:
            out[found[0][0].text] = added
    return out


def group_terms(raw: str, preset: str) -> list[str]:
    """The terms of a group the user gives `juno glossary add`, checked."""
    terms = split_terms(raw)
    keys: list[str] = []
    out: list[str] = []
    for text in terms:
        key = key_of(text, preset)
        if not key:
            raise Refused(
                'a group is terms joined by "=", each with a letter or digit, '
                'e.g. "auth = authentication = login"',
                FORMAT,
            )
        if len(text) > TERM_MAX:
            raise Refused(f"a term is at most {TERM_MAX} characters: {text[:40]}...", LENGTH)
        if key not in keys:
            keys.append(key)
            out.append(text)
    if len(out) < 2:
        raise Refused('a group needs two or more different terms, e.g. "deploy = release"', FORMAT)
    return out


def line_of(terms: list[str]) -> str:
    return "- " + " = ".join(terms)


def add(text: str, terms: list[str], preset: str) -> tuple[str, int | None]:
    """The file with the group added: merged into the first line that shares a term (with any
    other line that shares one folded into it too), else appended. Also the 1-based line it
    merged into, None when appended."""
    glossary = parse(text, preset)
    keys = {key_of(t, preset) for t in terms}
    hits = [line for line in glossary.group_lines() if keys & {t.key for t in line.terms}]
    rows = mdscan.rows(text)
    if not hits:
        new_line = line_of(terms)
        check_size(new_line)
        return limited("\n".join([*rows, new_line]).lstrip("\n") + "\n"), None
    merged: list[str] = []
    seen: set[str] = set()
    for text_term in [t.text for line in hits for t in line.terms] + terms:
        key = key_of(text_term, preset)
        if key not in seen:
            seen.add(key)
            merged.append(text_term)
    new_line = line_of(merged)
    check_size(new_line)
    first = hits[0].number
    notes: list[str] = []  # what stands under the lines that go now belongs to the merged one
    for line in reversed(hits[1:]):
        _, *below = take(rows, line.number)
        notes = below + notes
    end = itemblock.span(rows, first - 1)[1]
    rows[end:end] = notes
    rows[first - 1] = new_line
    return limited("\n".join(rows) + "\n"), first


def check_size(line: str) -> None:
    if len(line) > LINE_MAX:
        raise Refused(
            f"the group line would be {len(line)} characters (at most {LINE_MAX}); "
            "split it into narrower groups",
            LENGTH,
        )


def limited(text: str) -> str:
    if len(mdscan.rows(text)) > MAX_LINES or len(text.encode("utf-8")) > MAX_BYTES:
        raise Refused(
            f"{REL} would pass its read limit ({MAX_LINES} lines, {MAX_BYTES // 1024} KiB); "
            "remove a group first",
            CAP,
            kind="file",
        )
    return text


def remove(text: str, number: int, preset: str) -> tuple[str, str]:
    """The file without list line `number` (1-based), and that line with what belongs to it."""
    rows = mdscan.rows(text)
    if number not in {line.number for line in parse(text, preset).lines}:
        raise Refused(
            f"line {number} of {REL} is not a group line (see `juno glossary list`)", MISSING
        )
    gone = "\n".join(take(rows, number))
    return ("\n".join(rows) + "\n" if rows else ""), gone


def take(rows: list[str], number: int) -> list[str]:
    """Cut line `number` out with the lines that belong to it."""
    start, end = itemblock.span(rows, number - 1)
    gone = rows[start:end]
    del rows[start:end]
    return gone
