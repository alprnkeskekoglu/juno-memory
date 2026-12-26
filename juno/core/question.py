"""The words that only ask: question phrases and function words of a search wording (#122).

"Security Task'ta teknik bölüm nereye yazılıyor" is about a security task, not about `nereye` or
`yazılıyor`, yet a note that quotes a user holds just these words and outranks the right one.
`runs` finds them. They are phrases first ("ne kadar süre", "how long"), so a word that is also a
topic stays where it does not ask (`kök neden`, `long tables`). The search keeps a run that is part
of a title it finds (`Hakkında sayfası`): see `indexquery.asking_only`.

Turkish entries are written folded (`fold.fold`): ASCII letters, dotted i."""

import re
from collections.abc import Sequence
from itertools import pairwise
from typing import NamedTuple

from juno.core import fold, search

# Longest first at each place; a phrase takes words with it that alone would be a topic.
ASK_PHRASES_TR = tuple(
    tuple(p.split())
    for p in (
        "ne kadar sureyle", "ne kadar suredir", "ne kadar sure", "ne kadar sik", "ne kadar",
        "ne zamandan", "ne zamandir", "ne zaman", "ne icin", "ne diye", "ne sekilde", "ne tur",
        "ne gibi", "hangi gun", "var mi", "var miydi", "yok mu", "yok muydu", "ile ilgili",
        "ne karar verdik", "ne karar vermistik", "ne karar aldik", "ne karar almistik",
        "daha once", "en son", "gecen sefer",
    )
)  # fmt: skip
ASK_TR = frozenset(
    "ne neye neyi neyin neyle nede neden nedendi neydi neymis nedir neler neleri nelerdi nelerden"
    " nerede neredeydi nereden nereye neresi neresine neresinde nerde nerden"
    " nasil nasildi nasildir nicin niye hangi hangisi hangisini hangisine hangisinde hangileri"
    " hangilerini kim kimi kimin kime kimde kimden kimler kimdi kimdir kac kacinci"
    " mi mu miyim miyiz misin misiniz muyum muyuz musun musunuz miydi muydu miydik muyduk"
    " midir mudur mis miymis".split()
)
# Those that are also a name, an English word or code: alone they do not make a text Turkish.
ASK_TR_UNSURE = frozenset("ne nede neden nerde kim kimi kime kimin mi mu mis kac".split())
FUNCTION_TR = frozenset(
    "ve veya ile icin gibi kadar diye ki ama fakat ancak bir bu bunu bunun buna bunda bundan"
    " onu onun ona onda ondan onlar bunlar bize bizi bizim bana beni benim sana seni senin"
    " sizi sizin daha hep cok sey seyi seyler ise"
    " olan olarak olsa zaten artik lutfen"
    " hakkinda hakkindaki dair notlarimda notlarimdaki notlarimizda notumda".split()
)
# Forms that folded or alone are also a topic, an English word or code (`su` is water, `sunu` a
# presentation, `en` a locale): only the spelling here counts, and only in Turkish-looking text.
# `size`, `biz` and `az` are left out: `image size'ı` looks Turkish too.
UNSURE_TR = frozenset(
    "şu şunu şunun şuna şundan o de da ya her en hem ben sen ne mi mu mis".split()
)
# "neden" after one of these is the noun "cause".
CAUSE_BEFORE = frozenset({"kok", "ana", "asil", "temel", "gercek"})
# Forms of verbs that carry no topic of their own: do, make, be, need ("ne yapmıştık", and
# "ev yapımı", home-made, is about whatever is made).
LIGHT_TR = re.compile(
    r"yapim[iu]?|(?:yap|yapil|ol|et|ed|edil|gerek)"
    r"(?:[iu]yor|[dt][iu]|m[iu]s|acak|ecek|[iuae]r|mali|meli)"
    r"(?:g[iu]\w{0,6}|(?:[dt][iu]|m[iu]s|s[ae]|y[dms][iu]s?)?"
    r"(?:m|n|k|[iu]m|[iu]z|s[iu]n|s[iu]n[iu]z|n[iu]z|l[ae]r)?(?:[dt][iu]r)?)"
)
# "Stands", "is found", "is written" only ask right after a question word ("nereye yazılıyor").
CARRIER_TR = re.compile(r"(?:dur|bulun|yaz|yazil)(?:[iu]yor|m[iu]s|acak|ecek)\w{0,6}")

ASK_PHRASES_EN = tuple(
    tuple(p.split())
    for p in (
        "how long", "how many", "how much", "how often", "how far", "how come",
        "what kind of", "what sort of", "what happens", "what happened", "what about",
        "did we decide", "had we decided", "have we decided", "we decided",
        "remind me", "last time",
    )
)  # fmt: skip
ASK_EN = frozenset("what whats which who whom whose when where why how".split())
FUNCTION_EN = frozenset(
    "a an the and or of to in on at by for from with as is are was were be been being am"
    " do does did done doing has have had having i we you he she it they me us him them my our"
    " your their his her its this that these those there here than then if so can could will"
    " would shall should might must about any some use uses used using get gets got need"
    " needs want wants know please also just only still again ever already more most very much"
    " many before earlier previously".split()
)
# English words that Turkish, German or Spanish text does not hold by chance.
ENGLISH = ASK_EN | (
    FUNCTION_EN - frozenset("a an am in on at as so me us he his was be do has its".split())
)
# What follows an apostrophe: an English clitic, or a Turkish chain of plural, possessive, case and
# `-ki` endings on a name (`Task'ta`, `cluster'larını`, `depo'daki`). Folded letters.
WORD_RE = re.compile(r"[^\W_]+")
APOSTROPHES = "'\u2019"
CLITIC_RE = re.compile(r"s|t|d|m|re|ve|ll", re.IGNORECASE)
SUFFIXES_RE = re.compile(
    r"(?=.)(?:l[ae]r)?(?:[iu]?m[iu]z|[iu]?n[iu]z|[iu]?m|s?[iu])?"
    r"(?:n?[dt][ae]n?|[ns]?[iu]n|n?[iuae]|y[iuae]|y?l[ae]|n?c[ae])?(?:ki(?:l[ae]r)?(?:n?[iuae])?)?"
)
# A path has a dot or a second slash (`docs/a.md`, `src/render/x`); `input/output` is two words.
# It starts only where a piece of text does and never looks past its end: tried at every letter,
# one long line without spaces takes minutes, and the prompt hook has three seconds.
PIECE = r"[^\s'\u2019]"
PATH_RE = re.compile(
    rf"(?<!{PIECE})(?={PIECE}*[^\s/'\u2019]/[^\s/'\u2019])(?={PIECE}*(?:/{PIECE}*/|\.\w)){PIECE}+"
)

SENTENCE_END_RE = re.compile(r"[.?!:;\n\"\u201c]")
# Standards whose names only look like a ticket key (`UTF-8`). Short on purpose: a word in it can
# be no project key.
NO_KEY = (
    "utf ucs iso iec ieee ansi rfc ecma sha md crc aes rsa hmac http https tls ssl ipv usb hdmi"
    " cp arm gpt"
).split()
KEY_RE = re.compile(
    rf"(?<![A-Za-z0-9])(?!(?:{'|'.join(NO_KEY)})-)" + search.QUERY_KEY_RE.pattern, re.IGNORECASE
)

FIXED = (search.URL_RE, PATH_RE, KEY_RE)


class Token(NamedTuple):
    start: int  # offset in the text
    word: str
    span: tuple[int, int] | None  # the dotted name, URL, path or ticket key it is part of


class Run(NamedTuple):
    """Neighbouring asking words, with the topic word on each side ("" at an end)."""

    tokens: tuple[Token, ...]
    left: str
    right: str


def by_first(phrases: Sequence[tuple[str, ...]]) -> dict[str, list[tuple[str, ...]]]:
    out: dict[str, list[tuple[str, ...]]] = {}
    for phrase in phrases:
        out.setdefault(phrase[0], []).append(phrase)
    return out


PHRASES_TR, PHRASES_EN = by_first(ASK_PHRASES_TR), by_first(ASK_PHRASES_EN)


def phrase_at(folded: Sequence[str], at: int, phrases: dict[str, list[tuple[str, ...]]]) -> int:
    """The length of the longest phrase that starts at this word, 0 for none."""
    fits = (len(p) for p in phrases.get(folded[at], ()) if tuple(folded[at : at + len(p)]) == p)
    return max(fits, default=0)


def turkish(tokens: Sequence[Token], text: str) -> bool:
    """Whether a wording is Turkish: it looks so (`fold.looks_turkish`), or it holds a question
    word or phrase that no other language has (`neydi`, typed without Turkish letters)."""
    if fold.looks_turkish(text):
        return True
    folded = ["" if t.span else fold.fold(t.word, "tr") for t in tokens]
    return any(
        (w in ASK_TR and w not in ASK_TR_UNSURE) or phrase_at(folded, at, PHRASES_TR)
        for at, w in enumerate(folded)
    )


def is_turkish(text: str, preset: str) -> bool:
    return fold.turkish(preset) and turkish(scan(text, preset), text)


def known(text: str, preset: str) -> bool:
    """Whether the asking words of this wording can be told from its topic: it is Turkish under a
    Turkish preset, or English. In any other language `the` and `where` count as topic words, so
    how much of the question a note covers cannot be judged."""
    tokens = scan(text, preset)
    if turkish(tokens, text):
        return fold.turkish(preset)
    return text.isascii() and any(t.word.casefold() in ENGLISH for t in tokens if not t.span)


def named(tokens: Sequence[Token], text: str) -> set[int]:
    """Positions of the words that are names by their capital: `Kim` in "what did Kim say". The
    first word of a sentence and a wording in title case say nothing."""
    upper = {n for n, t in enumerate(tokens) if len(t.word) > 1 and t.word[0].isupper()}
    if len(upper) == len(tokens) > 1:
        return set()
    shout = {n for n in upper if tokens[n].word.isupper()}  # `IT support`
    starts = {n for n in upper if not n or SENTENCE_END_RE.search(gap(tokens, n, text))} - shout
    return upper - starts


def gap(tokens: Sequence[Token], at: int, text: str) -> str:
    before = tokens[at - 1]
    return text[before.start + len(before.word) : tokens[at].start]


def flags(tokens: Sequence[Token], text: str, preset: str) -> tuple[list[bool], bool]:
    """Which tokens only ask, and whether one of them is a question word (not just a function
    word). A capitalised word inside a sentence is a name (`Kim`, `IT support`). The Turkish lists
    count only in a Turkish wording: `Kim` and `Edirne` are names in an English one. English words
    are compared as typed: folded, `iş` (work) would be `is`."""
    looks = turkish(tokens, text)
    turk = looks and fold.turkish(preset)
    folded = [fold.fold(t.word, "tr" if turk else "none") for t in tokens]
    folded = ["" if t.span else f for t, f in zip(tokens, folded, strict=True)]
    names_in = named(tokens, text)
    out = [False] * len(tokens)
    asked = False
    at = 0
    while at < len(tokens):
        size = phrase_at(folded, at, PHRASES_EN)
        size = max(size, phrase_at(folded, at, PHRASES_TR)) if turk else size
        word = folded[at]
        plain = "" if tokens[at].span else tokens[at].word.casefold()
        if size:
            out[at : at + size] = [True] * size
            asked = True
        elif at in names_in:
            pass
        elif plain in ASK_EN or (turk and asks_turkish(folded, at)):
            out[at] = asked = True
        elif plain in FUNCTION_EN or (
            turk
            and (
                word in FUNCTION_TR
                or plain in UNSURE_TR
                or LIGHT_TR.fullmatch(word)
                or (asked and out[at - 1] and CARRIER_TR.fullmatch(word))
            )
        ):
            out[at] = True
        at += size or 1
    return out, asked


def asks_turkish(folded: Sequence[str], at: int) -> bool:
    word = folded[at]
    if word not in ASK_TR:
        return False
    return not (word == "neden" and at and folded[at - 1] in CAUSE_BEFORE)


def scan(text: str, preset: str) -> list[Token]:
    """The words of a wording as `search.query_terms` reads them, without the endings after an
    apostrophe (`tails`); a dotted name or URL is one word."""
    folded = search.fold_text(text, preset)
    spans = [m.span() for pat in FIXED for m in pat.finditer(folded)]
    ends = tails(text, preset)
    return [
        Token(
            m.start(),
            m.group(),
            next((s for s in spans if s[0] <= m.start() < s[1]), None)
            or (m.span() if m.group("url") or m.group("dotted") else None),
        )
        for m in search.TERM_RE.finditer(folded)
        if m.start() not in ends
    ]


def tails(text: str, preset: str) -> set[int]:
    """Offsets of the word pieces an apostrophe cuts off that are no words: the English clitic
    (with the `don` of `don't`) and, under the Turkish presets, the endings of a name."""
    out: set[int] = set()
    words = list(WORD_RE.finditer(text))
    for head, match in pairwise(words):
        at, tail = match.start(), match.group()
        if head.end() != at - 1 or text[at - 1] not in APOSTROPHES or not tail.isalpha():
            continue
        if CLITIC_RE.fullmatch(tail):
            out.add(at)
            if tail.lower() == "t" and head.group().lower().endswith("n"):
                out.add(head.start())
        elif (
            fold.turkish(preset)
            and len(head.group()) > 1
            and SUFFIXES_RE.fullmatch(fold.fold(tail, "tr"))
        ):
            out.add(at)
    return out


def names(text: str, preset: str) -> set[int]:
    """Offsets of the words used as a name: with a Turkish ending after an apostrophe, and a
    capitalised word right before one (`Security Task'ta`)."""
    ends = {at - 1 for at in tails(text, preset)}
    out: set[int] = set()
    after = False
    for token in reversed(scan(text, preset)):
        after = token.start + len(token.word) in ends or (after and token.word[:1].isupper())
        if after:
            out.add(token.start)
    return out


def runs(text: str, preset: str) -> list[Run]:
    """The runs of asking words in `text`. None when all its words are mere function words
    ("to do"): then they are what is searched. A wording of question words alone ("neydi") is
    one run and leaves nothing to search."""
    tokens = scan(text, preset)
    marks, asked = flags(tokens, text, preset)
    if all(marks) and not asked:
        return []
    out: list[Run] = []
    at = 0
    while at < len(tokens):
        end = at
        while end < len(tokens) and marks[end]:
            end += 1
        if end > at:
            left = tokens[at - 1].word if at else ""
            right = tokens[end].word if end < len(tokens) else ""
            out.append(Run(tuple(tokens[at:end]), left, right))
        at = end + 1
    return out


def topic(text: str, preset: str) -> str:
    """`text` without its asking words, for a word list that translates the topic of a question."""
    chars = list(text)
    for token in (t for run in runs(text, preset) for t in run.tokens):
        chars[token.start : token.start + len(token.word)] = " " * len(token.word)
    return " ".join("".join(chars).split())
