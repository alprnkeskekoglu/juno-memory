"""Whether the user's own words that name a thing accept it (#128, #133).

A queued item counts as chosen when its id stands in a prompt the user typed or an answer they
chose. For a guard, or a script that will run, that is not enough: `<id> · Not now` and `should I
accept <id>?` name it too. So this is a list of what counts as yes, and everything else is no:
beside the id there may only be words that accept, or the lesson itself. When in doubt it counts
as declined: asking again costs one question."""

import re
from collections.abc import Sequence
from typing import NamedTuple

from juno.core import fold
from juno.core.ledger import Segment

FOREIGN_RE = re.compile(r"(?:pitfall-)?(?<![a-z0-9])(?:[0-9a-f]{8}|r[0-9a-f]{6})(?![a-z0-9])")
SUFFIX = r"(?:'[a-z]{1,4}(?![a-z]))?"  # a Turkish case ending: 1234abcd'yi
ACCEPT = frozenset(
    "accept accepted accepting approve approved enable enabled activate activated active allow "
    "yes yep yeah ok okay sure agree agreed confirm confirmed lgtm fine good go ahead turn on "
    "switch use want make take "
    "kabul onay onayla onayliyorum onayladim onaylandi evet tamam olur olsun et edin edelim "
    "ediyorum ettim etsin aktif aktiflestir etkin etkinlestir ac acalim aciyorum acilsin devreye "
    "al alalim girsin kullan kullanalim uygun istiyorum sectim iyi guzel".split()
)
FILLER = frozenset(
    "i we it this that the a an and for me my please now then guard guards pitfall recommended "
    "bu bunu su sunu bir ve icin lutfen simdi ben biz artik kural onerilen tavsiye".split()
)
YES = ACCEPT - frozenset("go ahead turn on switch make take et al".split())
# Words of a lesson that alone say no; they count as the lesson only within a longer quote.
STOP = frozenset(
    "no not never none nor dont don't without off stop skip cancel remove delete forget reject "
    "decline disable keep leave wait later instead ignore avoid drop undo wrong "
    "hayir yok degil olmaz sonra bekle kapat kapali sil kaldir birak vazgec iptal reddet unut "
    "gerek gereksiz yanlis".split()
)
EVERY = frozenset("neither both all none every ikisi ikisini hicbiri hepsi hepsini".split())
QUOTE = 3  # words in a row that make a quote of the lesson
FIRM_QUOTE = 5  # with a word of STOP in it: "do not use" alone is an answer
TOKEN_RE = re.compile(r"\x00|\x01|[^\W_]+(?:'[^\W_]+)*|\u2026|\.{3}|[^\w\s]")
BREAKS = frozenset(".,:;!|()\u00b7\u2013\u2014-\n")
SIGNS = frozenset("\"'`*[]/&+_\u201c\u201d\u2018\u2019\u2026\ufe0f\U0001f44d\u2705\u2713\u2714")
LATIN = str.maketrans("\u0131\u015f\u011f\u00fc\u00f6\u00e7\u2019", "isguoc'")
MINE, OTHER = "\x00", "\x01"


def declined(
    said: Sequence[Sequence[str]], ids: Sequence[str], lesson: str = "", preset: str = "none"
) -> bool:
    """`said`: lists of texts, oldest first; the last text that names an id counts in each. Give
    one list in the order of time when it is known, so that the last word counts. `lesson`: what
    an option may repeat ("<id> \u00b7 Do not use ...") without declining."""
    names = "|".join(re.escape(i) for i in sorted(ids, key=len, reverse=True))
    mine = re.compile(rf"(?<![a-z0-9])(?:pitfall-)?(?:{names}){SUFFIX}(?![a-z0-9])")
    known = words(plain(lesson, preset))
    for texts in said:
        about = [t for t in (plain(text, preset) for text in texts) if mine.search(t)]
        if about and not accepts(mine.sub(f" {MINE} ", about[-1]), known):
            return True
    return False


def in_order(seg: Segment, since: float = 0.0) -> list[str]:
    """What the user typed and chose after `since`, oldest first."""
    said = [(seg.prompt_t.get(pid, 0.0), text) for pid, text in seg.prompts.items()]
    said += [(seg.answer_t.get(key, 0.0), text) for key, text in seg.answers.items()]
    return [text for t, text in sorted(said, key=lambda x: x[0]) if not since or t > since]


def plain(text: str, preset: str) -> str:
    return "\n".join(fold.fold(line, preset).translate(LATIN) for line in text.splitlines())


def words(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall(text) if t[0].isalnum()]


class Part(NamedTuple):
    tokens: list[str]
    quoted: list[bool]  # the token stands in a quote of the lesson

    def clean(self, known: Sequence[str]) -> bool:
        left = [t for t, q in zip(self.tokens, self.quoted, strict=True) if not q]
        plainly = [t for t in left if t not in (MINE, OTHER) and t not in SIGNS]
        if all(t in ACCEPT or t in FILLER for t in plainly):
            return True
        return MINE not in self.tokens and retells(plainly, known)


def accepts(text: str, known: Sequence[str]) -> bool:
    parts = split(FOREIGN_RE.sub(f" {OTHER} ", text), known)
    bare = False  # the id stands alone: what is said of another one could be meant for it
    for part in parts:
        if MINE in part.tokens:
            bare = bare or not YES.intersection(part.tokens)
        elif OTHER in part.tokens:
            continue
        if not part.clean(known):
            return False
    others = [p for p in parts if OTHER in p.tokens and MINE not in p.tokens]
    if any(EVERY.intersection(p.tokens) for p in others):
        return False
    return not bare or all(p.clean(known) for p in others)


def split(text: str, known: Sequence[str]) -> list[Part]:
    tokens = TOKEN_RE.findall(re.sub(r"\n", " ; ", text))
    quoted = quotes(tokens, known)
    parts = [Part([], [])]
    for token, inside in zip(tokens, quoted, strict=True):
        if token in BREAKS and not inside:
            parts.append(Part([], []))
        elif token not in BREAKS:
            parts[-1].tokens.append(token)
            parts[-1].quoted.append(inside)
    return [p for p in parts if p.tokens]


def quotes(tokens: Sequence[str], known: Sequence[str]) -> list[bool]:
    """Which tokens stand in a run of words that the lesson has in the same order. The last word
    of a shortened label may be cut off."""
    at = [n for n, t in enumerate(tokens) if t[0].isalnum() or t in (MINE, OTHER)]
    said = [tokens[n] for n in at]
    inside = [False] * len(tokens)
    start = 0
    while start < len(said):
        size = max((run(said, start, known, k) for k in range(len(known))), default=0)
        if start + size < len(said) and size:
            cut = at[start + size]
            whole = any(
                known[k + size].startswith(said[start + size])
                for k in range(len(known) - size)
                if run(said, start, known, k) == size
            )
            size += whole and cut + 1 < len(tokens) and tokens[cut + 1] in ("\u2026", "...")
        firm = STOP.intersection(said[start : start + size])
        if size >= min(FIRM_QUOTE if firm else QUOTE, max(len(known), 1)):
            for n in range(at[start], at[start + size - 1] + 1):
                inside[n] = True
            start += size
        else:
            start += 1
    return inside


def run(said: Sequence[str], start: int, known: Sequence[str], k: int) -> int:
    size = 0
    while (
        start + size < len(said) and k + size < len(known) and said[start + size] == known[k + size]
    ):
        size += 1
    return size


def retells(tokens: Sequence[str], known: Sequence[str]) -> bool:
    """A label in the lesson's own words, in another order or form: `Quote globs`."""
    told = [t for t in tokens if t not in FILLER]
    if len(set(told)) < 2 or not all(t[0].isalnum() for t in told) or STOP.intersection(told):
        return False
    return all(any(alike(t, k) for k in known) for t in told)


def alike(one: str, two: str) -> bool:
    short, long = sorted((one, two), key=len)
    return one == two or (len(short) >= 4 and long.startswith(short[: max(4, len(short) - 1)]))
