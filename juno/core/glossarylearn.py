"""Synonym groups Juno learns for the user's `glossary.md` at session end (the `glossary` kind).

Two sources, strongest first:
- Search retry (no model): within one user turn, a `juno search` wording (or a literal grep of the
  vault) that found nothing, or not the file the next one found, followed by a wording that hit.
  When the wordings differ by exactly one word each and a hit file holds the second word but not
  the first, the two words are a group (`retry_pairs`; the adapter reads the hit file).
- The card-run model: groups where the typed prompts name a thing with one word and the files
  or results of the segment name it with another.

Every proposal passes `accept`: 2-6 terms of 2-40 characters that expand in search, none generic,
no private data, not grouped already or taken out by the user before, not bridging two groups,
and grounded: one term in a vault file and another in the typed prompts or search wordings.
"""

import itertools
import json
import os
import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from juno.core import bashview, userglossary, writegate

MAX_TERMS = 6
TERM_MIN = 2
TERM_MAX = 40
PER_RUN = 3
HIT_FILES = 3
OUTPUT_CHARS = 8000
BAD_PARTS = ("=", "·", "[[", "]]", "<!--", "-->")
SEARCH_VALUE_FLAGS = frozenset({"--repo", "--ticket", "--limit", "--since", "--until"})
GREP_SKIP_FLAGS = frozenset(
    {"-c", "--count", "-L", "--files-without-match", "-v", "--invert-match"}
)
HIT_RE = re.compile(r"^(\S.*?\.md)(?: \[archive\])?(?: \[superseded\])? · ")
EMPTY_RE = re.compile(r"^no results for: (.+)$", re.M)
QUOTED_RE = re.compile(r'"([^"]*)"')
WORD_PATTERN_RE = re.compile(r"^[\w-]+$")
REASONS = (
    "format",  # not a list of 2+ different terms, or a term with `=`, `·`, `[[` or a comment
    "count",  # more than 6 terms, or a merged line past 6
    "length",  # a term outside 2-40 characters
    "short",  # a term search never expands (2 letters, not an all-caps abbreviation)
    "generic",  # a stopword, generic command word or number
    "private",  # the privacy scan or a `[privacy] names` entry
    "duplicate",  # an earlier group of this run holds it
    "known",  # one glossary line holds every term already
    "rejected",  # the user removed or undid a pair of it before
    "bridge",  # it would join two glossary lines
    "ungrounded",  # no term in a vault file with another in the prompts or search wordings
    "capped",  # past 3 groups this run
    "limit",  # the glossary line or file would pass its size limit
)


@dataclass(frozen=True)
class Search:
    query: str  # one wording as typed
    hits: tuple[str, ...]  # vault-relative .md paths it found, best first
    turn: int  # typed prompts before it: two searches of one turn serve one need


@dataclass(frozen=True)
class Pair:
    first: str  # the word that missed
    second: str  # the word that hit
    files: tuple[str, ...]  # the hit files of the second wording


def search_wordings(tokens: list[str]) -> list[str] | None:
    """The wordings of a `juno search` segment, None for any other command."""
    exe = bashview.segment_exe(tokens)
    if exe is None or os.path.basename(tokens[exe]) != "juno":
        return None
    rest = tokens[exe + 1 :]
    if not rest or rest[0] != "search":
        return None
    out: list[str] = []
    skip = False
    for token in rest[1:]:
        if skip:
            skip = False
        elif token.startswith("-"):
            skip = token in SEARCH_VALUE_FLAGS
        else:
            out.append(token)
    return out


def vault_rel(path: str, vault: str, home: str) -> str | None:
    if path.startswith("~/") and home:
        path = home + path[1:]
    root = vault.rstrip("/") + "/"
    if not path.startswith(root):
        return None
    rel = os.path.normpath(path[len(root) :])
    return rel if rel.endswith(".md") and not rel.startswith("..") else None


def grep_parts(tokens: list[str], vault: str, home: str) -> tuple[str, bool] | None:
    """(pattern, files only) of a grep segment over the vault with one literal word pattern."""
    exe = bashview.segment_exe(tokens)
    if exe is None or os.path.basename(tokens[exe]) not in bashview.GREP_EXES:
        return None
    pattern: str | None = None
    paths: list[str] = []
    only = False
    skip = False
    args = tokens[exe + 1 :]
    for i, token in enumerate(args):
        if skip:
            skip = False
            continue
        short = token.startswith("-") and not token.startswith("--")
        if token in GREP_SKIP_FLAGS or (short and set(token[1:]) & {"c", "L", "v"}):
            return None
        if token in bashview.GREP_PATTERN_FLAGS:
            if pattern is not None or i + 1 >= len(args):
                return None
            pattern, skip = args[i + 1], True
        elif token in bashview.GREP_VALUE_FLAGS:
            skip = True
        elif token.startswith("-"):
            only = (
                only
                or token in ("--files-with-matches", "-l")
                or (not token.startswith("--") and "l" in token[1:])
            )
        elif pattern is None:
            pattern = token
        else:
            paths.append(token)
    root = vault.rstrip("/")
    full = [home + p[1:] if p.startswith("~/") and home else p for p in paths]
    inside = [p for p in full if p.rstrip("/") == root or p.startswith(root + "/")]
    if not pattern or not inside or not WORD_PATTERN_RE.match(pattern):
        return None
    return pattern, only


def search_hits(output: str) -> list[str]:
    return list(dict.fromkeys(m.group(1) for m in map(HIT_RE.match, output.splitlines()) if m))


def json_hits(output: str) -> list[str] | None:
    try:
        data = json.loads(output)
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        return None
    found = [r.get("relpath") for r in data["results"] if isinstance(r, dict)]
    return list(dict.fromkeys(str(r) for r in found if isinstance(r, str) and r.endswith(".md")))


def grep_hits(output: str, vault: str, home: str, only: bool) -> list[str]:
    found: list[str] = []
    for line in output.splitlines():
        path = line if only else line.split(":", 1)[0]
        rel = vault_rel(path.strip(), vault, home)
        if rel:
            found.append(rel)
    return list(dict.fromkeys(found))


def juno_searches(wordings: list[str], output: str, turn: int) -> list[Search]:
    as_json = output.lstrip().startswith("{")
    hits = json_hits(output) if as_json else search_hits(output)
    if hits is None:
        return []
    if len(wordings) == 1:
        return [Search(wordings[0], tuple(hits), turn)]
    if not hits:
        return [Search(w, (), turn) for w in wordings]
    found = EMPTY_RE.search(output) if not as_json else None
    empty = set(QUOTED_RE.findall(found.group(1))) if found else set()
    hit = [w for w in wordings if w not in empty]
    misses = [Search(w, (), turn) for w in wordings if w in empty]
    return [*misses, Search(" ".join(hit), tuple(hits), turn)]


def searches(events: Iterable[tuple[str, str, str]], vault: str, home: str = "") -> list[Search]:
    """The searches of a segment in order, from (kind, command, output) events: `user` events
    count turns, `bash` events with exactly one search segment become one or more `Search`."""
    out: list[Search] = []
    turn = 0
    for kind, command, output in events:
        if kind == "user":
            turn += 1
            continue
        if kind != "bash":
            continue
        found: list[Search] = []
        count = 0
        for tokens in bashview.command_segments(command):
            wordings = search_wordings(tokens)
            grep = None if wordings is not None else grep_parts(tokens, vault, home)
            if wordings:
                count += 1
                found = juno_searches(wordings, output[:OUTPUT_CHARS], turn)
            elif grep:
                count += 1
                hits = grep_hits(output[:OUTPUT_CHARS], vault, home, grep[1])
                found = [Search(grep[0], tuple(hits), turn)]
        if count == 1:
            out += found
    return out


def words(text: str, preset: str) -> dict[str, str]:
    """Folded word -> the word as written, first spelling kept."""
    found: dict[str, str] = {}
    for word in userglossary.WORD_RE.findall(text):
        found.setdefault(userglossary.key_of(word, preset), word)
    return found


def retry_pairs(found: Sequence[Search], preset: str, generic: Collection[str]) -> list[Pair]:
    """One pair per search that a later search of the same turn reworded by exactly one word and
    found a file it did not find."""
    out: list[Pair] = []
    for first, second in itertools.pairwise(found):
        if first.turn != second.turn or not second.hits:
            continue
        files = tuple(f for f in second.hits[:HIT_FILES] if f not in first.hits)
        a = {k: w for k, w in words(first.query, preset).items() if k not in generic}
        b = {k: w for k, w in words(second.query, preset).items() if k not in generic}
        gone, new = a.keys() - b.keys(), b.keys() - a.keys()
        if files and len(gone) == 1 and len(new) == 1:
            out.append(Pair(a[gone.pop()], b[new.pop()], files))
    return out


def padded(text: str, preset: str) -> str:
    return " " + userglossary.key_of(text, preset) + " "


def holds(text: str, key: str) -> bool:
    """`text` is a `padded` text; `key` a folded term."""
    return f" {key} " in text


def line_pairs(line: str, preset: str) -> set[frozenset[str]]:
    parsed = userglossary.parse_line(0, line, preset)
    if parsed is None or parsed.problem:
        return set()
    return {frozenset(p) for p in itertools.combinations([t.key for t in parsed.terms], 2)}


def rejected_pairs(records: Sequence[Mapping[str, Any]], preset: str) -> set[frozenset[str]]:
    """Term pairs a live write of glossary.md took apart: a `juno glossary remove` or an undo of
    a learned group. Juno does not learn them again."""
    gone = {str(r["of"]) for r in records if r.get("verb") == "undo" and r.get("of")}
    out: set[frozenset[str]] = set()
    for rec in records:
        if rec.get("file") != userglossary.REL or str(rec.get("id")) in gone:
            continue
        if rec.get("verb") not in ("glossary", "undo"):
            continue
        for hunk in writegate.decode(rec.get("hunks")):
            before: set[frozenset[str]] = set()
            after: set[frozenset[str]] = set()
            for line in hunk.old:
                before |= line_pairs(line, preset)
            for line in hunk.new:
                after |= line_pairs(line, preset)
            out |= before - after
    return out


def clean_terms(raw: object) -> list[str] | None:
    if isinstance(raw, dict):
        raw = raw.get("terms")
    if not isinstance(raw, list) or not all(isinstance(t, str) for t in raw):
        return None
    return [" ".join(t.split()) for t in raw]


def term_problem(terms: list[str], preset: str, generic: Collection[str]) -> str | None:
    if any(not userglossary.key_of(t, preset) or any(p in t for p in BAD_PARTS) for t in terms):
        return "format"
    if len(terms) < 2:
        return "format"
    if len(terms) > MAX_TERMS:
        return "count"
    if any(not TERM_MIN <= len(t) <= TERM_MAX for t in terms):
        return "length"
    if any(not userglossary.expands(t) for t in terms):
        return "short"
    for term in terms:
        key = userglossary.key_of(term, preset)
        if key.replace(" ", "").isdigit() or all(w in generic for w in key.split()):
            return "generic"
    return None


@dataclass(frozen=True)
class Inputs:
    preset: str
    generic: frozenset[str]  # folded stopwords and generic trigger words
    existing: userglossary.Glossary
    rejected: frozenset[frozenset[str]]
    user_texts: tuple[str, ...]  # `padded` typed prompts and search wordings
    private: Callable[[str], bool]
    in_vault: Callable[[str], bool]  # a folded term occurs in a vault file
    cap: int = PER_RUN


def grounded(keys: list[str], inputs: Inputs) -> bool:
    users = {k for k in keys if any(holds(t, k) for t in inputs.user_texts)}
    if not users:
        return False
    return any(inputs.in_vault(k) and (users - {k}) for k in keys)


def accept(proposals: Sequence[object], inputs: Inputs) -> tuple[list[list[str]], dict[str, int]]:
    """The groups to write, best first, at most `cap`, and a count of the dropped ones by
    reason. A group may merge into one existing line (the line then holds at most `MAX_TERMS`
    terms), never join two lines."""
    preset = inputs.preset
    kept: list[list[str]] = []
    dropped: Counter[str] = Counter()
    groups = [({t.key for t in line.terms}, False) for line in inputs.existing.group_lines()]
    for raw in proposals:
        terms = clean_terms(raw)
        reason = "format" if terms is None else term_problem(terms, preset, inputs.generic)
        if terms is None or reason:
            dropped[reason or "format"] += 1
            continue
        terms = list({userglossary.key_of(t, preset): t for t in reversed(terms)}.values())[::-1]
        keys = {userglossary.key_of(t, preset) for t in terms}
        hits = [i for i, (group, _) in enumerate(groups) if group & keys]
        merged = groups[hits[0]][0] | keys if len(hits) == 1 else keys
        if inputs.private(" = ".join(terms)):
            reason = "private"
        elif hits and keys <= groups[hits[0]][0]:
            reason = "duplicate" if groups[hits[0]][1] else "known"
        elif any(frozenset(p) in inputs.rejected for p in itertools.combinations(keys, 2)):
            reason = "rejected"
        elif len(hits) > 1:
            reason = "bridge"
        elif len(merged) > MAX_TERMS:
            reason = "count"
        elif not grounded(sorted(keys), inputs):
            reason = "ungrounded"
        elif len(kept) >= inputs.cap:
            reason = "capped"
        if reason:
            dropped[reason] += 1
            continue
        kept.append(terms)
        if hits:
            groups[hits[0]] = (merged, True)
        else:
            groups.append((merged, True))
    return kept, dict(dropped)
