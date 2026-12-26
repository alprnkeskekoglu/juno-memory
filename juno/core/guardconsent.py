"""Whether the user's own words accept a guard or a script (#128, #133).

A queued item counts as chosen when its id stands in a prompt the user typed or an answer they
chose. For something that will deny commands or run, that is not enough: `<id> · Not now` and
`should I accept <id>?` name it too. So consent is one of two things and nothing else:

- the offered option, `<name> · Accept the guard` or `· Accept the script`, or
- a typed message that holds a word that accepts, names the thing, and has nothing beside it but
  polite words. A script is named by the word for a script, since its procedure's name (`deploy`,
  `page`) is a word of ordinary requests.

A question, a condition, a no and a word this file does not know make a message no consent. What
the user says later takes it back when it names the thing again without accepting it, or holds a
word that stops and names nothing else. When in doubt it is a no: asking costs one question."""

import re
from collections.abc import Sequence
from typing import NamedTuple

from juno.core import fold
from juno.core.ledger import Segment

# The dot is what is left of a Turkish capital I without the preset.
LATIN = str.maketrans("\u0131\u015f\u011f\u00fc\u00f6\u00e7\u2019", "isguoc'", "\u0307")
SUFFIX = r"(?:'(?!s[iu]z)[a-z]{1,4})?"  # a Turkish case ending (not "without"): 1234abcd'yi
GUARD_WORD = r"guard(?:s|'?(?:i|in|ini))?"
SCRIPT_WORD = r"(?:script(?:'?(?:i|in|ini))?|beti(?:k|gi|gin|gini))"


class Said(NamedTuple):
    text: str
    t: float = 0.0
    label: bool = False  # the option's own text, not something the user typed


class Thing(NamedTuple):
    """What the consent is for."""

    names: tuple[str, ...]  # each names this very thing
    option: str  # what the offered option says after the name
    word: str  # a pattern of the words for its kind
    by_word: bool = False  # the name alone is not enough, the word must be there
    alone: float = 0.0  # the word alone is enough in what was said after this time
    others: tuple[str, ...] = ()  # names of others of its kind


def guard(ids: Sequence[str]) -> Thing:
    return Thing(tuple(ids), "accept the guard", GUARD_WORD)


def script(slug: str, others: Sequence[str] = (), alone: float = 0.0) -> Thing:
    """`others`: procedures that have a draft too; `alone`: since when none of them is open."""
    names, rest = spelled([slug]), spelled(others)
    return Thing(names, "accept the script", SCRIPT_WORD, True, alone, rest)


def spelled(slugs: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(x for s in slugs for x in (s, s.replace("-", " "))))


def in_order(seg: Segment, since: float = 0.0) -> list[Said]:
    """What the user typed and chose after `since`, oldest first."""
    said = [Said(text, seg.prompt_t.get(pid, 0.0)) for pid, text in seg.prompts.items()]
    said += [
        Said(text, seg.answer_t.get(key, 0.0), key in seg.labels)
        for key, text in seg.answers.items()
    ]
    return [one for one in sorted(said, key=lambda x: x.t) if not since or one.t > since]


def agreed(said: Sequence[Said], thing: Thing, preset: str = "none") -> list[str]:
    """The texts that accept it, oldest first, without those that were taken back. [] is a no."""
    found: list[str] = []
    for one in said:
        text = plain(one.text, preset)
        if offered(text, thing) or (not one.label and accepts(text, thing, one.t)):
            found.append(text)
        elif found and takes_back(text, thing, one.label):
            found = []
    return found


def plain(text: str, preset: str) -> str:
    return "\n".join(fold.fold(line, preset).translate(LATIN) for line in text.splitlines())


# The offered option.


def offered(text: str, thing: Thing) -> bool:
    said = re.sub(r" ?\((?:recommended|onerilen)\)$", "", " ".join(text.split()))
    name, _, option = said.partition(" \u00b7 ")
    return option == thing.option and name.removeprefix("pitfall-") in thing.names


# A typed message. Its known parts become one character each, and nothing else may be left.

MINE, OTHER, WORD, YES = "\ue000", "\ue001", "\ue002", "\ue003"
FOREIGN_RE = re.compile(
    rf"(?<![\w-])(?:pitfall-)?(?:[0-9a-f]{{8}}|r[0-9a-f]{{6}}){SUFFIX}(?![\w-])"
)
DO = r"(?:et|edin|ediniz|edelim|ediyorum|ediyoruz|ettim|ettik|edilsin)"
MAKE = r"(?:|in|iniz|elim|iyorum|iyoruz|dim|dik|ilsin)"
YES_RE = re.compile(
    r"(?<![\w'-])(?:accept|approve|confirm|enable|activate"
    rf"|turn(?: (?:{MINE}|{WORD}|the|this|that|it)){{0,4}} on"
    rf"|kabul(?: {DO}|um|umdur|dur)?|aktif {DO}|(?:aktif|etkin)lestir{MAKE}"
    r"|onay(?: ver(?:dim|dik|iyorum|iyoruz)|im|imdir)?"
    r"|onayla(?:yin|yiniz|yalim|dim|dik|nsin)?|onayliyoru[mz])(?![\w'-])"
)
POLITE_RE = re.compile(
    r"\b(?:thank you|thanks a lot|go ahead|of course|(?:cok )?tesekkur(?:ler| ederi[mz])"
    r"|rica ederi[mz])\b"
)
POLITE = frozenset(
    "i we it this that the a and for of me my is now then please pls thanks yes yep yeah ok okay "
    "sure fine good great perfect let's lets looks look lgtm pitfall procedure recommended "
    "bu bunu su sunu onu ve icin ben biz evet tamam tamamdir peki olur lutfen simdi hemen cok iyi "
    "guzel uygun uygundur sagol sagolun kural numarali prosedur prosedurun prosedurunun "
    "onerilen".split()
)
LISTED = frozenset({MINE, OTHER, WORD, ",", "and", "ve", "the"})  # between two names
BY_LIST = LISTED | {YES, ".", "i", "ok", "yes", "evet", "tamam", "please", "lutfen"}  # around them
SIGNS = frozenset(".,:;!\"'`*-\u00b7\u2013\u2014\u201c\u201d\ufe0f\U0001f44d\u2705\u2713\u2714")
TOKEN_RE = re.compile(r"[\ue000-\ue003]|[^\W_]+(?:'[^\W_]+)*|[^\w\s]|_")
# `:(`, a word crossed out by `!`, a sentence that trails off, a pasted block
ODD_RE = re.compile(r"[:;=]['-]?\(|!(?=[^\W_])|\.\s*\.|```|[\ue000-\ue003]")


def one_of(names: Sequence[str]) -> str:
    return "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) or r"(?!)"


def marked(text: str, thing: Thing) -> str:
    """The text with the names in it marked."""
    text = re.sub(rf"(?<![\w-])(?:pitfall-)?(?:{one_of(thing.names)}){SUFFIX}(?![\w-])", MINE, text)
    return FOREIGN_RE.sub(OTHER, text)


def accepts(text: str, thing: Thing, t: float = 0.0) -> bool:
    if ODD_RE.search(text):
        return False
    text = re.sub(rf"(?<![\w-]){thing.word}(?![\w'-])", WORD, marked(text, thing))
    text = " ".join(POLITE_RE.sub(" ", re.sub(r"\(([^()]*)\)", r" \1 ", text)).split())
    named = (
        MINE in text if not thing.by_word else WORD in text and (MINE in text or t > thing.alone)
    )
    text = YES_RE.sub(YES, text)
    if not named or YES not in text:
        return False
    tokens = TOKEN_RE.findall(text)
    if OTHER in text:  # `accept A and B`: one word that accepts and one list of names
        at = [n for n, token in enumerate(tokens) if token in (MINE, OTHER, WORD)]
        between = tokens[at[0] : at[-1]]
        return text.count(YES) == 1 and LISTED.issuperset(between) and BY_LIST.issuperset(tokens)
    return all(x in (MINE, OTHER, WORD, YES) or x in POLITE or x in SIGNS for x in tokens)


# What was said later.

STOP_RE = re.compile(
    r"(?<![\w'])(?:no|nope|nah|not|never|nevermind|nvm|none|neither|nor|dont|doesnt|cant|cannot|wont"
    r"|\w+n't|without|stop|hold|wait|later|cancel\w*|skip|reject\w*|declin\w+|refuse\w*|disable\w*"
    r"|remove\w*|delete\w*|undo|revert\w*|withdr[ae]w\w*|drop|forget|leave|keep|off|instead|ignore"
    r"|avoid|wrong|abort\w*|pause|rather|mistake|reconsider|postpone|unsure"
    r"|chang\w+ my mind|second thoughts?|tak(?:e|ing) (?:it|that|this) back"
    r"|hayir|yo|yok|degil\w*|olmaz|olmasin|vazgec\w*|caydim|iptal\w*|redd\w+|ret|dur|durun|dursun"
    r"|durdur\w*|bekle\w*|sonra|henuz|simdilik|ertele\w*|kapat\w*|kapali|sil|silin|kaldir\w*|birak\w*"
    r"|unut\w*|gerek|gereksiz|gerekmez|yanlis\w*|istem\w+|kalsin|geri al\w*|fikrim\w* degis\w*"
    r"|(?:et|edil|yap|yapil|onayla|ac|acil|kullan|al|calistir|baslat|ol|gir|kabul)"
    r"m(?:[ae](?!k\b)|[iu]yo)\w*)(?![\w'])"
    r"|[\U0001f44e\u274c\u270b\U0001f6d1\u26d4\U0001f6ab]"
)


def takes_back(text: str, thing: Thing, label: bool = False) -> bool:
    """It names the thing (and does not accept it), or stops and names nothing else."""
    text = marked(text, thing)
    word = re.search(rf"(?<![\w-]){thing.word}(?![\w'-])", text) is not None
    other = OTHER in text
    if (word or label) and re.search(rf"(?<![\w-])(?:{one_of(thing.others)})(?![\w-])", text):
        other = True  # alone, such a name is a word of an ordinary sentence
    if MINE in text and (label or word or not thing.by_word):
        return True
    if thing.by_word and word and not other:
        return True
    return STOP_RE.search(text) is not None and (MINE in text or not other)
