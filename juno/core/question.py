"""The words that only ask: question phrases and function words of a search wording (#122).

"Security Task'ta teknik bölüm nereye yazılıyor" is about a security task, not about `nereye` or
`yazılıyor`, yet a note that quotes a user holds just these words and outranks the right one.
`runs` finds them. They are phrases first ("ne kadar süre", "how long"), so a word that is also a
topic stays where it does not ask (`kök neden`, `long tables`). The search keeps a run that is part
of a title it finds (`Hakkında sayfası`): see `indexquery.asking_only`.

Turkish entries are written folded (`fold.fold`): ASCII letters, dotted i."""

import re
from collections.abc import Sequence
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
    " midir mudur mis miymis"
    " hakkinda hakkindaki dair notlarimda notlarimdaki notlarimizda notumda".split()
)
FUNCTION_TR = frozenset(
    "ve veya ile icin gibi kadar diye ki ama fakat ancak bir bu bunu bunun buna bunda bundan"
    " onu onun ona onda ondan onlar bunlar bize bizi bizim bana beni benim sana seni senin"
    " sizi sizin daha hep cok sey seyi seyler ise"
    " olan olarak olsa zaten artik lutfen".split()
)
# Forms that folded or alone are also a topic, an English word or code (`su` is water, `sunu` a
# presentation, `en` a locale): only the spelling here counts, and only in Turkish-looking text.
# `size`, `biz` and `az` are left out: `image size'ı` looks Turkish too.
UNSURE_TR = frozenset(
    "şu şunu şunun şuna şundan o de da ya her en hem ben sen ne mi mu mis".split()
)
# "neden" after one of these is the noun "cause".
CAUSE_BEFORE = frozenset({"kok", "ana", "asil", "temel", "gercek"})
# Finite forms of verbs that carry no topic of their own: do, be, need ("ne yapmıştık").
LIGHT_TR = re.compile(
    r"(?:yap|yapil|ol|et|ed|edil|gerek)"
    r"(?:[iu]yor|[dt][iu]|m[iu]s|acak|ecek|[iuae]r|mali|meli)\w{0,6}"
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
    " would shall should may might must about any some use uses used using get gets got need"
    " needs want wants know please also just only still again ever already more most very much"
    " many before earlier previously".split()
)
# What follows an apostrophe: an English clitic, or a Turkish chain of plural, possessive, case and
# `-ki` endings on a name (`Task'ta`, `cluster'larını`, `depo'daki`). Folded letters.
TAIL_RE = re.compile(r"(?<=[^\W_])['\u2019]([^\W\d_]+)(?![^\W_])")
CLITIC_RE = re.compile(r"s|t|d|m|re|ve|ll", re.IGNORECASE)
SUFFIXES_RE = re.compile(
    r"(?=.)(?:l[ae]r)?(?:[iu]?m[iu]z|[iu]?n[iu]z|[iu]?m|s?[iu])?"
    r"(?:n?[dt][ae]n?|[ns]?[iu]n|n?[iuae]|y[iuae]|y?l[ae]|n?c[ae])?(?:ki(?:l[ae]r)?(?:n?[iuae])?)?"
)
# A path has a dot or a second slash (`docs/a.md`, `src/render/x`); `input/output` is two words.
PATH_RE = re.compile(r"(?=\S*[^\s/]/[^\s/])(?=\S*(?:/\S*/|\.\w))[^\s'\u2019]+")

FIXED = (search.URL_RE, PATH_RE, search.QUERY_KEY_RE)


class Token(NamedTuple):
    start: int  # offset in the text
    word: str
    span: tuple[int, int] | None  # the dotted name, URL, path or ticket key it is part of


class Run(NamedTuple):
    """Neighbouring asking words, with the topic word on each side ("" at an end)."""

    tokens: tuple[Token, ...]
    left: str
    right: str


def phrase_at(folded: Sequence[str], at: int, phrases: Sequence[tuple[str, ...]]) -> int:
    return max((len(p) for p in phrases if tuple(folded[at : at + len(p)]) == p), default=0)


def flags(tokens: Sequence[Token], turkish: bool, looks: bool) -> tuple[list[bool], bool]:
    """Which tokens only ask, and whether one of them is a question word (not just a function
    word). An all-caps word in a wording that is not all caps is a name (`IT support`). English
    words are compared as typed: folded, `iş` (work) would be `is`."""
    folded = [fold.fold(t.word, "tr" if turkish else "none") for t in tokens]
    folded = ["" if t.span else f for t, f in zip(tokens, folded, strict=True)]
    shout = all(t.word.isupper() for t in tokens)
    out = [False] * len(tokens)
    asked = False
    phrases = ASK_PHRASES_EN + (ASK_PHRASES_TR if turkish else ())
    at = 0
    while at < len(tokens):
        size = phrase_at(folded, at, phrases)
        word, typed = folded[at], tokens[at].word
        plain = "" if tokens[at].span else typed.casefold()
        if size:
            out[at : at + size] = [True] * size
            asked = True
        elif len(typed) > 1 and typed.isupper() and not shout:
            pass
        elif plain in ASK_EN or (turkish and asks_turkish(folded, at, looks)):
            out[at] = asked = True
        elif (
            plain in FUNCTION_EN
            or (turkish and (word in FUNCTION_TR or (looks and plain in UNSURE_TR)))
            or (turkish and LIGHT_TR.fullmatch(word))
            or (turkish and asked and out[at - 1] and CARRIER_TR.fullmatch(word))
        ):
            out[at] = True
        at += size or 1
    return out, asked


def asks_turkish(folded: Sequence[str], at: int, looks: bool) -> bool:
    word = folded[at]
    if word not in ASK_TR or (word in UNSURE_TR and not looks):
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
    for match in TAIL_RE.finditer(text):
        tail = match.group(1)
        head = re.search(r"[^\W_]+$", text[: match.start()])
        if CLITIC_RE.fullmatch(tail):
            out.add(match.start(1))
            if tail.lower() == "t" and head and head.group().lower().endswith("n"):
                out.add(head.start())
        elif (
            fold.turkish(preset)
            and head
            and len(head.group()) > 1
            and SUFFIXES_RE.fullmatch(fold.fold(tail, "tr"))
        ):
            out.add(match.start(1))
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
    marks, asked = flags(tokens, fold.turkish(preset), fold.looks_turkish(text))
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
