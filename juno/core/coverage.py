"""How much of what a wording asks about a passage holds (#122).

A wording is a list of units: a topic word, or a ticket key, file path, dotted name or URL as one.
A unit is held by a passage through any of its terms: the word as typed, a typo fix, a Turkish
stem, the English words of the built-in glossary or a synonym of the user glossary. Passages are
ranked by the units they hold, a rare one counting more than a common one: a common word in a
title no longer beats the rare word the question is about."""

import math
from collections.abc import Collection, Mapping, Sequence
from typing import NamedTuple

from juno.core import fold, question, search, trstem


class Unit(NamedTuple):
    word: str  # as typed
    terms: list[str]  # FTS expressions, any of them is a match
    guesses: Sequence[str] = ()  # typo fixes and stems (`"para"*`): a match that counts half
    fixed: bool = False  # a ticket key, path, dotted name or URL: always a rare word
    name: bool = False  # a name: `fixed`, or a word with an ending after an apostrophe


GUESS = 0.5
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


def translations(added: Mapping[str, Sequence[str]], preset: str) -> dict[str, list[str]]:
    """Folded typed word: the words a glossary added for it. A key is a word as typed, maybe with
    an ending after an apostrophe, or a phrase, whose words then all count as translated."""
    out: dict[str, list[str]] = {}
    for key, words in added.items():
        for part in key.replace("\u2019", "'").split():
            out.setdefault(fold.fold(part.split("'")[0], preset), []).extend(words)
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
    added = [translations(english, preset), translations(synonyms, preset)]
    names = question.names(text, preset)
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
        for words in added:
            # A phrase of the built-in glossary is a stem ("zaman asim"), so compare the start.
            found = [ts for key, ts in words.items() if key and folded.startswith(key)]
            terms += [quoted(t) for ts in found for t in ts]
        unit = Unit(token.word, list(dict.fromkeys(terms)), name=token.start in names)
        units.setdefault(folded, unit)
    return list(units.values())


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
