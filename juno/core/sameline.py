"""Do two lines say the same (#8)? The one rule by which the engine replaces, joins or drops a line
without anybody's judgement. A wrong yes loses a fact, a wrong no leaves a second line, so
everything that is not certain is a no.

Two lines are the same when their words are: in the same order, with articles, auxiliaries and
"always" set aside, and with a plural or a verb ending for one word. A tense and "now" count. A
preposition is a word too (`from the bucket`, `to the bucket`), as is a Turkish case ending
(`kovaya`, `kovadan`). Order counts because it says who does what ("the primary writes to the
replica"); only a phrase in front of a comma may stand at the end instead ("In zsh, quote the
glob"). One line may also give a reason that the other leaves out ("because the lockfile drifts"),
if it names no number, time, place, condition or negation. What follows an "or" may be another way
to do it: two lines."""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache

from juno.core import doubt, fold

OPEN = "\"'`([{\u201c\u2018\u00ab"
CLOSE = "\"'`)]}\u201d\u2019\u00bb.,;:!?"
STOPS = frozenset(",;:.!?)")
ALONE_RE = re.compile("^[\u2013\u2014\u00b7,;:.]+$")  # `''`, `--` and `!` are part of a command
NOT = "not"
IGNORED = frozenset(
    "a an the is are am be been being do does please that which "
    "it its this these those their there always".split()
)
IGNORED_TR = frozenset("bir hep lutfen mutlaka da de ki".split())
# Set aside alone, but "not always" is another claim than "not".
AFTER_NOT = frozenset("always hep mutlaka".split())
MODAL = frozenset("must shall should".split())  # after a first `you`, a plain request
ONE_WORD = {"never": NOT, "no": NOT, "shall": "must"}
CONTRACTED = {"can't": ("can", NOT), "cannot": ("can", NOT), "won't": ("will", NOT)}
# Words that open a phrase; it can move only as a whole.
LEADS = frozenset(
    "in to from with without before after during while when whenever if unless until for into onto "
    "over under via through inside outside between across against per since because within".split()
)
JOINS = frozenset("and or but than then so of by as not only".split())
PLACES = frozenset(
    "in to from for into onto over under via through inside outside between across against per "
    "with within since".split()
)  # LEADS that only say where or with what
REASONS = frozenset("because so cunku boylece".split())
QUALIFIERS = LEADS - {"because"} | frozenset(
    "not no nor neither none nothing nobody only once except instead but than till near least most "
    "first last ago today yesterday tomorrow daily nightly weekly monthly hourly night day hour "
    "minute second week weekend month year monday tuesday wednesday thursday friday saturday "
    "sunday morning evening noon midnight staging production prod dev development local remote "
    "live test canary sandbox one two three four five six seven eight nine ten twice half double "
    "all every each any some sometimes usually often may might can could would far long "
    "maybe perhaps probably rarely seldom mostly partly nearly almost "
    "degil yok asla hic ise eger once sonra iken olmadan haric sadece yalniz gece gunduz sabah "
    "aksam bugun yarin dun gun saat dakika hafta ay yil pazartesi sali carsamba persembe cuma "
    "cumartesi pazar iki uc dort bes alti yedi sekiz dokuz on canli uretim yerel uzak "
    "tum her bazi".split()
)
TR_NEGATED_RE = re.compile(r"\w\wm(?:[ae]z|[iu]yor|[ae])")
WHOLE = frozenset("https news setting building".split())  # their ending is no ending
CASES = tuple(
    (name, re.compile(pattern + "$"))
    for name, pattern in (
        ("abl", "(?:(?:s?[iu])?n)?[dt][ae]n"),
        ("loc", "(?:(?:s?[iu])?n)?[dt][ae]"),
        ("dat", "(?:(?:s?[iu])?n[ae]|y?[ae])"),
        ("obj", "s?[iu]n[iu]"),
        ("gen", "n?[iu]n"),
        ("ins", "y?l[ae]"),
        ("acc", "[ysn]?[iu]"),
    )
)
SOFT = {"g": "k", "b": "p", "d": "t"}
VOWEL_RE = re.compile("[aeiouy]")
SHORT_RE = re.compile("[^aeiou]*[aeiouy][^aeiouwxy]")
FRAME = 0.6  # of the words of two lines in the same places: they speak about one thing
Same = Callable[["Word", "Word"], bool]


@dataclass(frozen=True)
class Word:
    text: str  # folded, except a flag: `-r` and `-R` are two
    raw: str  # with its Turkish letters
    forms: frozenset[tuple[str, str]]  # (base, case ending) it may be a form of
    start: bool = False  # after a comma or another stop


def english(word: str) -> set[str]:
    """The word without a plural or verb ending. Not without `-ed`: "used node 20" is over, and
    `is blocked` is not `blocks`."""
    found = {word}
    if not word.isalpha() or not word.isascii() or len(word) < 4 or word in WHOLE:
        return found
    if word.endswith("s") and word[-2] not in "sui":
        found.add(word[:-1])
        found |= {word[:-3] + "y"} if word.endswith("ies") else set()
        found |= {word[:-2]} if re.search("(?:[sxz]|ch|sh)es$", word) else set()
    found |= without(word, "ing")
    return {base for base in found if len(base) > 2}


def without(word: str, ending: str) -> set[str]:
    base = word.removesuffix(ending)
    if base == word or not VOWEL_RE.search(base):
        return set()
    # `filing` is of `file`: `fill` would keep both letters, `fil` would double the last
    found = {base + "e"} if SHORT_RE.fullmatch(base) else {base, base + "e"}
    return found | ({base[:-1]} if base[-1:] == base[-2:-1] else set())


def tenseless(word: str) -> set[str]:
    return english(word) | (without(word, "ed") if word.isalpha() else set())


def turkish(word: str) -> set[tuple[str, str]]:
    """The word without a plural or `-meli`, with its case ending named: the case says who does
    what to whom, so another case is another word."""
    base, quote, ending = word.replace("\u2019", "'").partition("'")
    if quote:
        named = [name for name, at in CASES if at.fullmatch(ending)]
        return {(base, named[0])} if named else {(word, "")}
    found = {(word, "")}
    for name, ending_re in CASES:
        stem = ending_re.sub("", word)
        if stem != word:
            found.add((stem, name))
    found |= {(re.sub("m[ae]l[iu]$", "", stem), name) for stem, name in found if not name}
    found |= {(re.sub("l[ae]r$", "", stem), name) for stem, name in found}
    found |= {(stem[:-1] + SOFT[stem[-1]], name) for stem, name in found if stem[-1:] in SOFT}
    return {(stem, name) for stem, name in found if len(stem) > 2 or stem == word}


@lru_cache(maxsize=1024)  # a file is compared line by line, each with all others
def words(text: str, language: str = "") -> tuple[Word, ...]:
    """The words that carry the claim, in order."""
    found: list[Word] = []
    start = negated = False
    for piece in fold.nfc(text).split():
        if ALONE_RE.match(piece):
            start = True
            continue
        bare = piece.lstrip(OPEN).rstrip(CLOSE) or piece
        if bare.startswith("**") or bare.endswith("**"):
            bare = bare.strip("*") or bare
        start = start or piece[0] in "(["
        raw = bare if bare.startswith("-") else fold.tr_lower(bare)
        text_ = raw if bare.startswith("-") else fold.fold(bare, "tr" if language else "none")
        for word in expanded(text_.replace("\u2019", "'"), language):
            aside = word in IGNORED or (bool(language) and word in IGNORED_TR)
            aside = aside and not (found and bare.isupper())  # `plan A`, `ask IT`
            if word in MODAL and [w.text for w in found] == ["you"]:
                found.clear()  # "you must quote it" asks what "quote it" asks
                start = aside = True
            if not aside or (negated and word in AFTER_NOT):
                forms = {(base, "") for base in english(word)}
                forms |= turkish(word) if language else set()
                found.append(Word(word, raw, frozenset(forms), start))
                start = False
            negated = word == NOT
        start = start or piece[-1] in STOPS
    return tuple(found)


def expanded(word: str, language: str) -> tuple[str, ...]:
    if word in CONTRACTED:
        return CONTRACTED[word]
    if word.endswith("n't"):
        return (word[:-3], NOT)
    word = word.removesuffix("'s")
    return (ONE_WORD.get(word, word),)


def matcher(a: str, b: str) -> Same:
    """Whether two words are one. When both lines are written with Turkish letters, the letters
    count: `ön` is not `on`."""
    marked = has_letters(a) and has_letters(b)

    def same(x: Word, y: Word) -> bool:
        for base, _ in x.forms & y.forms:
            size = len(base) if x.raw[: len(base)] == y.raw[: len(base)] else len(base) - 1
            if not marked or x.raw[:size] == y.raw[:size]:
                return True
        return x.text == y.text and (not marked or x.raw == y.raw)

    return same


def asks(text: str) -> bool:
    return text.rstrip(CLOSE.replace("?", "") + " ").endswith("?")


@lru_cache(maxsize=1024)
def has_letters(text: str) -> bool:
    return not fold.TR_LETTERS.isdisjoint(fold.nfc(text))


@lru_cache(maxsize=1024)
def turkish_line(text: str, preset: str) -> bool:
    return fold.stem_preset(text, preset) == "tr"


def language_of(a: str, b: str, preset: str) -> str:
    return "tr" if turkish_line(a, preset) or turkish_line(b, preset) else ""


def equal(a: Sequence[Word], b: Sequence[Word], same: Same) -> bool:
    return len(a) == len(b) and all(map(same, a, b, strict=True))


def moved(a: Sequence[Word], b: Sequence[Word], same: Same) -> bool:
    """`a` opens with a phrase and a comma, `b` ends with that phrase. What stands between must be
    one plain clause, or the phrase could belong to another part of it there."""
    if not a or a[0].text not in LEADS:
        return False
    if a[0].text in ("because", "since") and any(w.text == NOT for w in a):
        return False  # at the end the reason may be what is denied
    for at in range(2, len(a)):
        rest = a[at:]
        plain = not any(w.start for w in rest[1:]) and not any(
            w.text in LEADS | JOINS - {NOT} for w in rest
        )
        if rest[0].start and plain and equal([*rest, *a[:at]], b, same):
            return True
    return False


def limits(word: Word) -> bool:
    """A negation, condition, number, time or place."""
    return word.text in QUALIFIERS or any(c.isdigit() for c in word.text)


def gives_reason(tail: Sequence[Word], claim: Sequence[Word], language: str) -> bool:
    """Whether the words one line adds are a reason and nothing that limits the claim."""
    first = tail[0]
    if first.text not in REASONS:
        return False
    if not first.start and any(w.text == NOT for w in claim):
        return False  # "not X because Y" may deny the reason
    return len(tail) > 1 and not any(
        limits(w)
        or (language and (TR_NEGATED_RE.search(w.text) or {"loc"} & {n for _, n in w.forms}))
        for w in tail[1:]
    )


def compare(old: str, new: str, preset: str = "none") -> str:
    """`equal`, `old` or `new` (the one that also gives the reason), or empty: two facts."""
    if old.split() == new.split():
        return "equal"
    if asks(old) != asks(new):
        return ""
    language = language_of(old, new, preset)
    same = matcher(old, new)
    a, b = words(old, language), words(new, language)
    if not a or not b:
        return ""
    if equal(a, b, same) or moved(a, b, same) or moved(b, a, same):
        return "equal"
    for longer, shorter, name in ((a, b, "old"), (b, a, "new")):
        size = len(shorter)
        if len(longer) > size and equal(longer[:size], shorter, same):
            return name if gives_reason(longer[size:], shorter, language) else ""
    return ""


def covers(old: str, new: str, preset: str = "none") -> bool:
    """Whether `old` already says all that `new` says."""
    return compare(old, new, preset) in ("equal", "old")


def slots(a: str, b: str, preset: str) -> list[tuple[list[Word], list[Word]]] | None:
    """Where two lines of one frame differ: the words of `a` and of `b` in each such place. None
    when they share no frame."""
    import difflib  # late: hooks load this module

    language = language_of(a, b, preset)
    same = matcher(a, b)
    one, two = list(words(a, language)), list(words(b, language))
    kinds: list[Word] = []

    def kind(word: Word) -> int:
        at = next((i for i, k in enumerate(kinds) if same(k, word)), len(kinds))
        if at == len(kinds):
            kinds.append(word)
        return at

    x, y = [kind(w) for w in one], [kind(w) for w in two]
    found = difflib.SequenceMatcher(None, x, y, autojunk=False)
    if sorted(x) != sorted(y) and found.ratio() < FRAME:
        return None
    return [(one[i:j], two[k:m]) for op, i, j, k, m in found.get_opcodes() if op != "equal"]


def framed(a: str, b: str, preset: str = "none") -> bool:
    """Whether two lines say things of one frame: they have something in common."""
    return slots(a, b, preset) is not None


def contradicts(a: str, b: str, preset: str = "none") -> bool:
    """Whether two lines of one frame clearly say two things, whoever calls them one lesson: the
    same words in another order, a number, place, opposite or negation (`doubt.differ`), a limit
    only one has, or another word in just one place (`reads`, `writes`). With other words in two
    places or more it may be a rewording, and lines without a common frame are not alike enough to
    contradict: that is the judgement of the one who called them the same."""
    if compare(a, b, preset):
        return False
    found = slots(a, b, preset)
    if found is None:
        return False
    if doubt.differ(a, b, preset):
        return True
    left, right = ([w for part in side for w in part] for side in zip(*found, strict=True))
    if hard_limits(left) != hard_limits(right) or same_words(left, right, matcher(a, b)):
        return True
    # `grant ... to` and `revoke ... from`: the preposition goes with the verb, it is no other place
    changed = [[*x, *y] for x, y in found if x and y]
    return bool(changed) and sum(any(w.text not in PLACES for w in slot) for slot in changed) < 2


def same_words(a: Sequence[Word], b: Sequence[Word], same: Same) -> bool:
    """The same words in whatever order: here, swapped roles. A tense does not matter for that:
    "fails although it succeeded", "succeeds although it failed"."""
    rest = list(b)
    for word in a:
        base = tenseless(word.text)
        at = next(
            (i for i, x in enumerate(rest) if same(word, x) or tenseless(x.text) & base), None
        )
        if at is None:
            return False
        del rest[at]
    return not rest


def hard_limits(found: Sequence[Word]) -> set[str]:
    """The limits among the words; a preposition alone (`in`, `for`) is none."""
    return {w.text for w in found if limits(w) and w.text not in PLACES}
