"""Whether a sentence the user typed or chose orders one change of a trigger list (#123). Pure.

A rule without its trigger is never shown again, so this is a list of what counts as an order, and
everything else is none: `drop <trigger> from the triggers`, `add <trigger> to the triggers`, or a
verb with the whole new list. The verb opens the sentence (in Turkish it closes it), so that "it
was a mistake to drop <trigger>" is none, and what it takes away is the trigger, not "the rule
about <trigger>". A question, a condition or any negation is no order. When in doubt the answer is
no: Juno then asks with an option that shows the new list, which costs one question."""

import re
from collections.abc import Collection, Sequence

from juno.core import fold, trigshape

ABOUT_RE = re.compile(r"(?:trigger|tetikle)\w*|rules?(?:'s)?|kural\w*")
TRIGGER_RE = re.compile(r"(?:trigger|tetikle)\w*")
STOP_RE = re.compile(r"[.!?;](?=\s|$)")
GONE, OTHER = "\x01", "\x02"
TOKEN_RE = re.compile(r"[\x01\x02]|\w+(?:'\w+)?")
SET = frozenset("set change make let update replace use limit reduce narrow".split())
ADD = frozenset("add include append extend set make let".split())
MODAL = frozenset("should must".split())  # "the triggers should be a, b"
DROP = frozenset("remove drop delete exclude strip cut take".split())
SET_TR = frozenset(
    "ayarla yap yapalim olsun olsunlar olmali degistir degistirelim guncelle kalsin".split()
)
ADD_TR = SET_TR | frozenset("ekle ekleyelim eklensin eklenmeli gelsin gelmeli dahil".split())
DROP_TR = frozenset(
    "kaldir kaldiralim kaldirilsin cikar cikart cikaralim cikarilsin sil silelim silinsin at "
    "atalim".split()
)
BEFORE = frozenset(  # what may stand before an English verb
    "please ok okay yes then now and also so just i we you want to would like let's lets need go "
    "ahead from on the a an this that these those its it my our of for in topic".split()
)
AFTER_TR = frozenset("lutfen artik tamam simdi hemen tesekkurler".split())
OUT = frozenset("out off away".split())
JOINS = frozenset("the and both word words keyword".split())
ENDS = OUT | frozenset("from as in there please now and of too word keyword".split())
JOINS_TR = re.compile(r"(?:tetikle|kelime|sozcu|liste)\w*|kuralin|kuraldan|bu|su|o|ve|ile|lutfen")
# With any of these an order may mean its opposite, or nothing yet.
NOT = frozenset(
    "not no never dont cannot nor neither none if unless until when maybe perhaps might wait "
    "cancel keep leave instead rather "
    "degil hayir asla sakin yok hic eger belki vazgec iptal dokunma birakma".split()
)
NEGATED_TR_RE = re.compile(
    r"(?:ol|yap|et|ekle\w*|kaldir\w*|cikar\w*|sil\w*|degistir\w*|guncelle\w*|gel|kal|at)"
    r"m[ae](?:y\w+|sin\w*|mali\w*|z\w*)?"
)
ASKS_RE = re.compile(
    r"\W*(?:why|what|how|when|which|who|where|should|could|can|would|will|do|does|did|is|are|was|"
    r"were|may|have|has|neden|niye|nicin|nasil|ne|hangi\w*|kim)\b"
)
PARTICLE_RE = re.compile(r"m[iu](?:y[iu][mz]|s[iu]n\w*|d[iu]r)?")
TAKEN_BACK_RE = re.compile(r"\W*(?:no|nope|wait|cancel|never|hayir|yok|dur|vazgec|iptal|bosver)\b")


def named(text: str, triggers: Sequence[str]) -> list[str]:
    return [t for t in triggers if trigshape.pattern(t).search(text)]


def orders(source: str, quote: str, old: list[str], new: list[str], whole: bool) -> bool:
    """`source`: a prompt or a chosen option, folded, that holds the folded `quote`; `whole`: `new`
    is the whole list to be, else `old` with some more."""
    said, asked, after = sentence(source, quote)
    come, gone = [t for t in new if t not in old], [t for t in old if t not in new]
    text = said
    for trigger in sorted({*old, *new}, key=len, reverse=True):  # its words are none of the order
        mark = f" {GONE if trigger in gone else OTHER} "
        text = re.sub(trigshape.pattern(trigger).pattern + r"(?:'\w+)?", mark, text)
    words = TOKEN_RE.findall(text := fold.ascii_fold(text).replace("\u2019", "'"))
    if asked or ASKS_RE.match(text) or TAKEN_BACK_RE.match(fold.ascii_fold(after)):
        return False
    if any(refuses(w) for w in words) or not any(ABOUT_RE.fullmatch(w) for w in words):
        return False
    if gone and not any(TRIGGER_RE.fullmatch(w) for w in words):
        return False  # "the business rule for billing-api"
    if not whole:
        return bool(named(said, come)) and says(words, ADD | MODAL, ADD_TR)
    if named(said, new) == new and not named(said, gone):
        return says(words, (SET if gone else SET | ADD) | MODAL, SET_TR if gone else ADD_TR)
    if named(said, [*come, *gone]) != [*come, *gone]:
        return False
    # Only what changes is named: "drop a, keep b" could be read either way. "The b rule" is b's.
    if any(
        re.search(trigshape.pattern(t).pattern + r"(?! (?:rule|kural))", said)
        for t in new
        if t in old
    ):
        return False
    if not gone:
        return says(words, ADD | MODAL, ADD_TR)
    return drops(words, bool(come))


def says(words: list[str], verbs: Collection[str], turkish: Collection[str]) -> bool:
    """Whether one of the verbs opens the sentence, or a Turkish one closes it."""
    at = next((i for i, w in enumerate(words) if w in verbs), len(words))
    if at < len(words) and all(polite(w) for w in words[:at]):
        return True
    last = next((i for i in reversed(range(len(words))) if words[i] in turkish), -1)
    return last >= 0 and all(w in AFTER_TR for w in words[last + 1 :])


def polite(word: str) -> bool:
    return word in BEFORE or word in MODAL or word == OTHER or bool(ABOUT_RE.fullmatch(word))


def drops(words: list[str], more: bool) -> bool:
    """Whether the sentence takes the triggers marked GONE away, and nothing else with them;
    `more`: it adds others too."""
    first = words.index(GONE)
    last = len(words) - 1 - words[::-1].index(GONE)
    verb = next((i for i in reversed(range(first)) if words[i] in DROP), -1)
    if verb >= 0:
        start = says(words, (DROP | ADD | SET) if more else DROP, ())
        inner = [w for w in words[verb + 1 : last] if w not in (GONE, OTHER)]
        end = words[last + 1 : last + 2]
        joined = all(w in JOINS or w in OUT or TRIGGER_RE.fullmatch(w) for w in inner)
        ended = not end or end[0] in ENDS or bool(TRIGGER_RE.fullmatch(end[0]))
        out = words[verb] != "take" or bool(OUT.intersection(words[verb:]))
        return start and joined and ended and out
    if not says(words, (), DROP_TR | ADD_TR if more else DROP_TR):
        return False
    verb = next((i for i in range(last, len(words)) if words[i] in DROP_TR), -1)
    return verb >= 0 and all(
        w in (GONE, OTHER) or bool(JOINS_TR.fullmatch(w)) for w in words[last + 1 : verb]
    )


def refuses(word: str) -> bool:
    return (
        word in NOT
        or word.endswith("n't")
        or bool(NEGATED_TR_RE.fullmatch(word))
        or bool(PARTICLE_RE.fullmatch(word))
    )


def sentence(text: str, quote: str) -> tuple[str, bool, str]:
    """(the whole sentences of the text the quote is a part of, whether they ask, what follows):
    "to: a" out of "to: a, b" says something else."""
    at = text.index(quote)
    start = max((m.end() for m in STOP_RE.finditer(text, 0, at)), default=0)
    stop = STOP_RE.search(text, at + len(quote) - 1)
    end = stop.start() if stop else len(text)
    said = text[start:end]
    return said, "?" in said or (stop is not None and stop[0] == "?"), text[end + 1 :]
