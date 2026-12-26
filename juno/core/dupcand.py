"""Candidates for "this line teaches the same thing as that one" (#8).

`pitfalldup` merges two pitfalls on its own only when they share most words or quote the same
error. Rewordings share little text, and whether they teach one lesson is a judgement, so it is
split: the session-end model names the existing line a new one repeats (by the id the prompt
showed), and `related` / `related_self` check that the two have something in common, so a wrong
answer cannot join lines that have nothing to do with each other. They cannot tell a repetition
from a neighbour on the same subject; that part is the model's.

`groups` lists what may be a duplicate among the lines already in the file, for `consolidate` and
doctor: lines with the same specific trigger, or the same error once paths, quoted values and
numbers are normalised. Measured on the labelled pairs in tests/fixtures/dup_pairs.json."""

import hashlib
import json
import re
import shlex
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any

from juno.core import (
    doubt,
    fold,
    jsonl,
    patterns,
    pitfalldup,
    pitfallfmt,
    ruledup,
    selfmodel,
    topics,
    writegate,
)

ACK_FILE = ".duplicate-ack.jsonl"
# A trigger on more lines than this names a tool or a repo of the user's work, not one lesson.
MAX_HOLDERS = 5
ID_CHARS = 6
TRIGGER_WEIGHT, ERROR_WEIGHT = 3, 5
ERROR_WORDS = 3
QUOTED_RE = re.compile(r"'[^']*'|\"[^\"]*\"|`[^`]*`")
SOURCE_RE = re.compile(r"^(?:\([^()\s]*\):\d+:|[\w.-]+:)\s+(?:\d+:\s+)*")
FLAG_VALUE_RE = re.compile(r"^(--?[\w-]+=).+")
VALUE_RE = re.compile(r"[/\\*?\[\]{}$~]|^[\w.-]+\.[a-z]\w{0,5}$|\d")
ERROR_CUE_RE = re.compile(
    r"\b(?:no|not|error|errors|fail\w*|fatal|denied|cannot|can't|refused|rejected|invalid|"
    r"unknown|unexpected|missing|must|expects?|illegal|unable|aborted|deprecated|without)\b"
)
# The system's message for any wrong path: two lessons that quote it share nothing yet.
GENERIC_ERROR_RE = re.compile(r"\bno such file or directory\b")
# Words of nearly every line that say nothing about its subject.
FILLER = frozenset(
    "with that this when from into them they then than have has not but only after before while "
    "its their there which use used using run runs one two out off own also still first once "
    "instead unless until all more most other without within so no nor".split()
)
SELF_FILLER = FILLER | frozenset(
    "wants want prefers prefer asks ask expects expect rejects reject likes like decides user "
    "tool kept keep kept write written work".split()
)
Pair = tuple[str, str]


def line_id(letter: str, text: str) -> str:
    """A short name for one line in the prompt: it depends on the text alone, so it survives
    other writes to the file between the prompt and the answer."""
    return letter + digest(text)[:ID_CHARS]


def digest(text: str) -> str:
    return hashlib.sha256(fold.fold(text.rstrip(".")).encode("utf-8")).hexdigest()[:12]


def stems(text: str, preset: str = "none", filler: Collection[str] = FILLER) -> frozenset[str]:
    return ruledup.words(text, preset, filler)


def normalised(piece: str, preset: str = "none") -> str:
    """An error message with its paths, globs, quoted values and numbers as `<v>`, and without
    the program name in front: `zsh: no matches found: <v>`."""
    text = SOURCE_RE.sub("", QUOTED_RE.sub("<v>", fold.fold(piece, preset)).strip())
    words = []
    for word in text.split():
        core = word.strip(".,;:()")
        flag = FLAG_VALUE_RE.match(core)
        if flag:
            word = flag.group(1) + "<v>"
        elif core != "<v>" and VALUE_RE.search(core):
            word = "<v>"
        words.append(word.rstrip(".,;"))
    return " ".join(words)


def error_keys(evidence: str, preset: str = "none") -> list[str]:
    """The normalised error messages quoted in a pitfall's evidence; `Ran 90 tests OK` is none."""
    keys = []
    for piece in evidence.split("; "):
        key = normalised(piece, preset)
        if error_like(key):
            keys.append(key)
    return keys


def error_like(key: str) -> bool:
    """Whether a normalised piece of evidence is an error message that says something."""
    real = [w for w in key.split() if "<v>" not in w and any(c.isalpha() for c in w)]
    return len(real) >= ERROR_WORDS and names_error(key)


def names_error(key: str) -> bool:
    return ERROR_CUE_RE.search(key) is not None and not GENERIC_ERROR_RE.search(key)


def specific_triggers(triggers: Iterable[str]) -> set[str]:
    return {t for t in triggers if topics.is_specific(t)}


def related(line: str, text: str, triggers: list[str], evidence: str, preset: str = "none") -> bool:
    """Whether the model's "same lesson" for a pitfall line and a new item may be believed: one
    specific trigger or one error in common; or a plain trigger (`zsh`, `kubectl`) together with
    a word of the lesson itself, since a tool name alone joins every lesson about that tool."""
    have = pitfalldup.split(line)
    if have is None:
        return False
    old_text, old_triggers, old_evidence = have
    shared = {fold.fold(t, preset) for t in old_triggers} & {fold.fold(t, preset) for t in triggers}
    if specific_triggers(shared) or set(error_keys(old_evidence, preset)) & set(
        error_keys(evidence, preset)
    ):
        return True
    names = stems(" ".join([*old_triggers, *triggers]), preset)
    return bool(shared and (stems(old_text, preset) & stems(text, preset)) - names)


def same_failure(
    line: str, text: str, triggers: list[str], evidence: str, preset: str = "none"
) -> bool:
    """Whether the engine may merge the two on its own: most words shared, or one error message
    quoted by both and a word of the lesson itself in common, which is no trigger, no word of the
    evidence and no word of any lesson. Neither the same evidence without an error in it (a
    prompt, a result) nor one error with one trigger joins two lessons, and two texts that differ
    in a number, an opposite, a place or a negation (`doubt.differ`) stay two."""
    have = pitfalldup.split(line) if line.startswith("- ") else None
    if have is None:
        return False
    old_text, old_triggers, old_evidence = have
    if pitfalldup.near_text(old_text, text, preset):
        return not doubt.differ(old_text, text, preset)
    old, new = (
        "; ".join(p for p in proof.split("; ") if names_error(normalised(p, preset)))
        for proof in (old_evidence, evidence)
    )
    if not pitfalldup.same_error(old, new, preset):
        return False
    named = stems(" ".join([*old_triggers, *triggers, old_evidence, evidence]), preset)
    cues = ERROR_CUE_RE.findall(fold.fold(f"{old_text} {text}", preset))
    common = stems(" ".join([*cues, *topics.GENERIC_TRIGGERS]), preset)
    lesson = (stems(old_text, preset) & stems(text, preset)) - named - common
    return bool(lesson) and not doubt.differ(old_text, text, preset)


def same_lines(x: str, y: str, preset: str = "none") -> bool:
    """`same_failure` for two lines of the file: the engine's own rule, so that no list calls two
    lessons copies that a session end would keep apart."""
    parts = pitfalldup.split(y) if y.startswith("- ") else None
    return parts is not None and same_failure(x, *parts, preset)


def pairs(text: str, preset: str = "none") -> list[tuple[int, int]]:
    """1-based file line numbers of every near-duplicate pair among the pitfall lines."""
    rows = [(n, row) for n, row in enumerate(text.splitlines(), 1) if row.startswith("- ")]
    return [
        (a, b)
        for i, (a, x) in enumerate(rows)
        for b, y in rows[i + 1 :]
        if same_lines(x, y, preset)
    ]


def keeper(lines: Sequence[str]) -> tuple[int | None, bool]:
    """(index of the line a merge must keep as it is, whether several have a guard). A pattern was
    written for the text of its line, and a guard may be active: the line with a guard stays, else
    the first with an `error` pattern. With several guards none may go unseen."""
    fields = [pitfallfmt.parse(line) for line in lines]
    guarded = [i for i, f in enumerate(fields) if f and patterns.usable(f.guard)]
    held = guarded or [i for i, f in enumerate(fields) if f and patterns.usable(f.error)]
    return (held[0] if held else None), len(guarded) > 1


def merge_command(ref: str, was: str, lines: Sequence[str]) -> str:
    """The command that makes one lesson of the lines, ready to run; with a pattern on one of them
    it keeps that line. `ref`: the quoted `<file>:<a>,<b>`; `was`: its `--was` arguments."""
    index, several = keeper(lines)
    if several:
        return "several have a guard: keep the line that `juno guard list` shows as active"
    text = '"<one new line>"' if index is None else shlex.quote(lines[index])
    return f"juno fix --merge {ref} {was} --evidence E {text}"


def find(
    lines: Sequence[str],
    text: str,
    triggers: list[str],
    evidence: str,
    preset: str = "none",
    skip: Collection[int] = (),
) -> int | None:
    """The first line that describes the same failure; `skip`: lines said to be another lesson."""
    for index, row in enumerate(lines):
        if index not in skip and same_failure(row, text, triggers, evidence, preset):
            return index
    return None


def related_self(old: str, new: str, preset: str = "none") -> bool:
    """The same for two self lines: a word in common that is about the subject, and no opposite
    words (`selfmodel.opposed`)."""
    shared = stems(old, preset, SELF_FILLER) & stems(new, preset, SELF_FILLER)
    return bool(shared) and not selfmodel.opposed(old, new, preset)


def pair_key(a: str, b: str) -> Pair:
    """The two texts of a pair, in one order, for the "not a duplicate" record."""
    first, second = sorted((digest(a), digest(b)))
    return first, second


def closest(rows: list[str], query: str, limit: int, preset: str = "none") -> dict[str, int]:
    """Id to row index of the pitfall lines the session-end prompt shows, within `limit`
    characters, best first: the lines that share a trigger, an error or the most words with
    `query` (the segment digest), then the newest. The whole file is far longer than the room, so
    without the ranking the model saw only its first lines and wrote the rest again."""
    wanted = pitfalldup.words(query, preset)
    folded = topics.search_text(query, preset)
    errors = "\n".join(normalised(line, preset) for line in query.splitlines())
    scored: list[tuple[int, int]] = []
    for index, row in enumerate(rows):
        if not row.startswith("- "):
            continue
        score = len(pitfalldup.words(shown(row), preset) & wanted)
        parts = pitfalldup.split(row)
        if parts is not None:
            hits = [t for t in specific_triggers(parts[1]) if topics.pattern(t).search(folded)]
            score += TRIGGER_WEIGHT * len(hits)
            score += ERROR_WEIGHT * any(key in errors for key in error_keys(parts[2], preset))
        scored.append((-score, -index))
    kept: dict[str, int] = {}
    used = 0
    for _, back in sorted(scored):
        name = line_id("p", text_of(rows[-back]))
        size = len(prompt_line(name, rows[-back])) + 1
        if used + size <= limit:
            kept.setdefault(name, -back)
            used += size
    return kept


def closest_self(
    files: Mapping[str, str], query: str, limit: int, preset: str = "none"
) -> dict[str, tuple[str, str]]:
    """Id to (file, text) of the active self lines the prompt shows, within `limit` characters:
    those that share a word of their subject with the digest first, then the best supported and
    the newest."""
    wanted = stems(query, preset, SELF_FILLER)
    rows = [
        (len(stems(entry.text, preset, SELF_FILLER) & wanted), entry.seen, entry.last, name, entry)
        for name, text in files.items()
        for entry in (selfmodel.parse(x) for x in text.splitlines() if x.startswith("- "))
        if not entry.superseded
    ]
    kept: dict[str, tuple[str, str]] = {}
    used = 0
    for *_, name, entry in sorted(rows, key=lambda row: row[:3], reverse=True):
        key = line_id("s", entry.text)
        size = len(self_line(key, name, entry.text)) + 1
        if key not in kept and used + size <= limit:
            kept[key] = (name, entry.text)
            used += size
    return kept


def self_line(key: str, name: str, text: str) -> str:
    return f"- [{key}] {name}: {text}"


def shown(row: str) -> str:
    """A pitfall line for the prompt: text and triggers, without evidence, segment and date. An
    older or hand-written line is shown as it is."""
    parts = pitfalldup.split(row)
    if parts is None:
        return row.rstrip().removeprefix("- ")
    return parts[0] + (f" · triggers: {', '.join(parts[1])}" if parts[1] else "")


def prompt_line(name: str, row: str) -> str:
    return f"- [{name}] {shown(row)}"


def clean_id(value: str) -> str:
    """The id as the model may give it back: `p1a2b3c` or `[p1a2b3c]`."""
    return value.strip().strip("[]").casefold()


def apart(rows: Sequence[str], text: str, acked: Collection[Pair]) -> dict[int, str]:
    """The rows a `--distinct` said are not the same as `text`, by index, with their texts."""
    if not acked:
        return {}
    texts = {i: text_of(row) for i, row in enumerate(rows) if row.startswith("- ")}
    return {i: have for i, have in texts.items() if pair_key(have, text) in acked}


def partner(
    rows: Sequence[str], index: int, acked: Collection[Pair] = (), preset: str = "none"
) -> tuple[int, str] | None:
    """(row, what they share) of the line most like the pitfall at `index` in its groups."""
    own = stems(text_of(rows[index]), preset)
    best: tuple[int, int, str] | None = None
    for sign, numbers in groups(list(enumerate(rows)), acked, preset):
        for other in numbers if index in numbers else []:
            if other == index or pair_key(text_of(rows[index]), text_of(rows[other])) in acked:
                continue
            score = len(own & stems(text_of(rows[other]), preset))
            if best is None or (score, other) > best[:2]:
                best = (score, other, sign)
    return best[1:] if best else None


def text_of(line: str) -> str:
    parts = pitfalldup.split(line) if line.startswith("- ") else None
    return parts[0] if parts else writegate.core_text(line)


def groups(
    items: Sequence[tuple[int, str]], acked: Collection[Pair] = (), preset: str = "none"
) -> list[tuple[str, list[int]]]:
    """(what they share, line numbers) of the pitfall lines that may teach the same lesson. One
    group per shared sign, not a chain of signs: a chain joins half the file through one tool."""
    held: dict[str, list[tuple[int, str]]] = {}
    for number, line in items:
        parts = pitfalldup.split(line) if line.startswith("- ") else None
        if parts is None:
            continue
        text, triggers, evidence = parts
        signs = [f"error: {key}" for key in error_keys(evidence, preset)]
        signs += [f"trigger: {t}" for t in sorted(specific_triggers(triggers))]
        for sign in dict.fromkeys(signs):
            held.setdefault(sign, []).append((number, text))
    found: dict[tuple[int, ...], list[str]] = {}
    for sign, rows in held.items():
        if sign.startswith("trigger:") and len(rows) > MAX_HOLDERS:
            continue
        kept = tuple(
            n
            for n, text in rows
            if any(m != n and pair_key(text, other) not in acked for m, other in rows)
        )
        if len(kept) > 1:
            found.setdefault(kept, []).append(sign)
    whole = [set(numbers) for numbers in found]
    return sorted(
        (
            ("; ".join(signs), list(numbers))
            for numbers, signs in found.items()
            if not any(set(numbers) < other for other in whole)
        ),
        key=lambda group: group[1],
    )


def parse_acks(text: str, file: str | None = None) -> frozenset[Pair]:
    """The pairs recorded as different lessons, of one file or of all."""
    found: set[Pair] = set()
    for raw in jsonl.rows(text):
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        pair = rec.get("pair") if isinstance(rec, dict) else None
        if (
            isinstance(pair, list)
            and len(pair) == 2
            and all(isinstance(p, str) for p in pair)
            and (file is None or rec.get("file") == file)
        ):
            found.add((min(pair), max(pair)))
    return frozenset(found)


def add_acks(text: str, file: str, texts: Sequence[str], fields: Mapping[str, Any]) -> str:
    """The record with every pair of `texts` marked as different lessons."""
    known = set(parse_acks(text, file))
    rows = jsonl.rows(text)
    for i, a in enumerate(texts):
        for b in texts[i + 1 :]:
            pair = pair_key(a, b)
            if pair not in known and pair[0] != pair[1]:
                known.add(pair)
                rows.append(
                    json.dumps(
                        {**fields, "file": file, "pair": list(pair)},
                        ensure_ascii=False,
                        sort_keys=True,
                    )
                )
    return "\n".join(rows) + "\n" if rows else ""
