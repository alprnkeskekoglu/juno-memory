"""How much of what a wording asks about a passage holds (#122).

A wording is a list of units: a topic word, or a ticket key, file path, dotted name or URL as one.
A unit is held by a passage through any of its terms: the word as typed, a typo fix, a Turkish
stem, the English words of the built-in glossary or a synonym of the user glossary. Passages are
ranked by the units they hold, a rare one counting more than a common one: a common word in a
title no longer beats the rare word the question is about."""

import math
import re
from collections.abc import Collection, Mapping, Sequence
from itertools import pairwise
from typing import NamedTuple

from juno.core import fold, question, search, trstem


class Unit(NamedTuple):
    word: str  # as typed
    terms: list[str]  # FTS expressions, any of them is a match
    guesses: Sequence[str] = ()  # typo fixes and stems (`"para"*`): a match that counts half
    fixed: bool = False  # a ticket key, path, dotted name or URL: always a rare word
    name: bool = False  # a name: `fixed`, or a word with an ending after an apostrophe
    part: float = 1.0  # of one word for `share`: each half of `channel-demo` counts 1/2


GUESS = 0.5
# The best hit must hold more than this share of the topic words, or it does not answer the
# question. Halfway between the questions and the controls of tests/fixtures/search122/dev.json
# (docs/spec.md 12.1); two words of five are not enough.
ENOUGH = 0.4
UNKNOWN = 1 / 3
JUDGED_FROM = 3  # one of two topic words is already half of the question
HYPHENED_RE = re.compile(r"\w+(?:-\w+)+")
Held = Mapping[int, float]  # position of a unit: 1, or GUESS when only a guess matches


def quoted(words: str) -> str:
    return f'"{" ".join(search.TOKEN_RE.findall(words))}"'


def fixed_terms(text: str) -> list[str]:
    """The whole key, path or name as a phrase; for a path also its last part (`paginate.py`)."""
    if search.URL_RE.match(text):
        words, phrase = search.url_terms(text)
        return [quoted(" ".join(phrase or words))]
    last = text.rstrip("/").rpartition("/")[2]
    return list(dict.fromkeys([quoted(text), quoted(last)] if "." in last else [quoted(text)]))


def translations(
    added: Mapping[str, Sequence[str]], preset: str
) -> list[tuple[str, bool, list[str]]]:
    """(folded word, whether it is only a stem, the words a glossary added for it). A key is a
    word as typed, maybe with an ending after an apostrophe, or a phrase of stems; the words of a
    phrase then all count as translated."""
    out = []
    for key, words in added.items():
        parts = search.TOKEN_RE.findall(fold.fold(key, preset).split("'")[0])
        out += [(part, " " in key, list(words)) for part in parts]
    return out


def plan(
    text: str,
    preset: str,
    english: Mapping[str, Sequence[str]],
    synonyms: Mapping[str, Sequence[str]],
    drop: Collection[str] = (),
) -> list[Unit]:
    """The units of a wording: its words without the asking ones and those in `drop` (folded).
    `english` and `synonyms` are what the two glossaries added, by the word they stand for."""
    asking = {t.start for run in question.runs(text, preset) for t in run.tokens}
    added = translations(english, preset) + translations(synonyms, preset)
    names = question.names(text, preset)
    joined = list(HYPHENED_RE.finditer(text))
    units: dict[str, Unit] = {}
    for token in question.scan(text, preset):
        if token.span:
            whole = text[slice(*token.span)]
            units.setdefault(whole, Unit(whole, fixed_terms(whole), fixed=True, name=True))
            continue
        folded = fold.fold(token.word, preset)
        if token.start in asking or folded in drop:
            continue
        terms = [quoted(token.word)]
        for key, stem, words in added:
            if folded.startswith(key) if stem else folded == key:
                terms += [quoted(w) for w in words]
        unit = Unit(
            token.word,
            list(dict.fromkeys(terms)),
            name=token.start in names,
            part=hyphen_part(joined, token.start),
        )
        units.setdefault(folded, unit)
    return list(units.values())


def hyphen_part(joined: Sequence[re.Match[str]], at: int) -> float:
    """1 over the number of words the hyphens around offset `at` join (`e-posta`: 1/2)."""
    return next((1 / (m.group().count("-") + 1) for m in joined if m.start() <= at < m.end()), 1.0)


def size(units: Sequence[Unit]) -> float:
    """How many words a wording asks about; a hyphenated one is one word."""
    return round(sum(u.part for u in units), 6)


def topic_pairs(text: str, preset: str) -> list[str]:
    """Each two topic words that stand side by side, as a phrase."""
    asking = {t.start for run in question.runs(text, preset) for t in run.tokens}
    tokens = question.scan(text, preset)
    return [
        quoted(f"{a.word} {b.word}")
        for a, b in pairwise(tokens)
        if a.start not in asking and b.start not in asking
    ]


def with_found(
    units: Sequence[Unit], fixes: Mapping[str, Sequence[str]], stems: Mapping[str, Sequence[str]]
) -> list[Unit]:
    """The units with the typo fixes and stems the search found for them, as guesses."""
    return [
        u._replace(
            guesses=[quoted(w) for w in fixes.get(u.word, ())]
            + [trstem.stem_term(w) for w in stems.get(u.word, ())]
        )
        for u in units
    ]


def rarity(total: int, holding: int) -> float:
    """The weight of a unit that `holding` of `total` passages hold; a fixed unit takes 0."""
    return math.log((total + 1) / (holding + 0.5))


def rank_key(units: Sequence[Unit], weights: Sequence[float], held: Held) -> tuple[int, float]:
    """Higher ranks first: the fixed units a passage holds, then the weight of all it holds."""
    fixed = sum(1 for n in held if units[n].fixed)
    return fixed, round(sum(weights[n] * value for n, value in held.items()), 6)


def share(units: Sequence[Unit], held: Held, unsure: Collection[int]) -> float:
    """The share of the topic words a passage holds. A word it lacks counts whole, or UNKNOWN when
    its position is in `unsure`: the passage may be about it under another name."""
    whole = sum(
        u.part * (UNKNOWN if n in unsure and n not in held else 1.0) for n, u in enumerate(units)
    )
    return sum(units[n].part * value for n, value in held.items()) / whole if units else 1.0


def title_parts(title: str, heading: str) -> list[str]:
    """The names a passage goes by: its title, and the parts of its heading path and card line."""
    return [title, *(part for head in heading.split(" > ") for part in head.split(" · "))]


def named_in(text: str, name: str, preset: str) -> bool:
    """Whether a name of two or more words stands in the wording, word by word."""
    words = [search.TOKEN_RE.findall(fold.fold(v, preset)) for v in (text, name)]
    whole, part = words
    return len(part) > 1 and any(
        whole[at : at + len(part)] == part for at in range(len(whole) - len(part) + 1)
    )
