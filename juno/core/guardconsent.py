"""Whether the user's own words accept a guard or a script (#128, #133).

A queued item counts as chosen when its id stands in a prompt the user typed or an answer they
chose. For something that will deny commands or run, that is not enough: `<id> · Not now` and
`should I accept <id>?` name it too. So consent is one of two things and nothing else:

- the offered option, `<name> · Accept the guard` or `· Accept the script`, or
- a typed message that holds a word that accepts, names the thing, and has nothing beside it but
  polite words. A script is named by the word for a script, since its procedure's name (`deploy`,
  `page`) is a word of ordinary requests.

And it is consent only while it is the user's latest word: the newest prompt, or an answer given
since that prompt. Whatever the user types next ends it, so nobody has to guess which words mean
stop. Of the answers only those to a question about the thing count; one that is not the offered
option, or a note that says more than thanks, ends it. When in doubt it is a no: asking costs one
question. The words serve once: after an acceptance, or `off` and `--remove`, they are used up."""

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
GUARD_OPTIONS = ("accept the guard", "guard'i kabul et", "guardi kabul et")
SCRIPT_OPTIONS = ("accept the script", "betigi kabul et", "scripti kabul et", "script'i kabul et")


class Said(NamedTuple):
    text: str
    t: float = 0.0
    label: bool = False  # the option's own text, not something the user typed
    ask: tuple[str, int] | None = None  # which question it answers; None for a prompt
    asked: str = ""  # the options and the text of that question
    cut: bool = False  # something pasted stood beside it and is not in `text`


class Thing(NamedTuple):
    """What the consent is for."""

    names: tuple[str, ...]  # each names this very thing
    options: tuple[str, ...]  # what the offered option says after the name
    word: str  # a pattern of the words for its kind
    by_word: bool = False  # the name alone is not enough, the word must be there
    alone: float = 0.0  # the word alone is enough in what was said after this time


def guard(ids: Sequence[str]) -> Thing:
    return Thing(tuple(ids), GUARD_OPTIONS, GUARD_WORD)


def script(slug: str, alone: float = 0.0) -> Thing:
    """`alone`: since when no other procedure has a draft."""
    names = tuple(dict.fromkeys((slug, slug.replace("-", " "))))
    return Thing(names, SCRIPT_OPTIONS, SCRIPT_WORD, True, alone)


def in_order(seg: Segment) -> list[Said]:
    """What the user typed and chose, oldest first."""
    said = [
        Said(text, seg.prompt_t.get(pid, 0.0), cut=pid in seg.cut)
        for pid, text in seg.prompts.items()
    ]
    # a command (`/compact`) is typed too, though the ledger may keep no prompt for it
    said += [Said("", call.t) for call in seg.skills if call.user]
    left = dict(seg.asked)
    for key, text in seg.answers.items():
        ask = (key[0], seg.answer_q.get(key, 0))
        left.pop(ask, None)
        asked, cut, _ = seg.asked.get(ask, ("", False, 0.0))
        said.append(Said(text, seg.answer_t.get(key, 0.0), key in seg.labels, ask, asked, cut))
    # nothing of the answer was kept: it was a paste
    said += [Said("", t, False, ask, asked, True) for ask, (asked, _, t) in left.items()]
    return sorted(said, key=lambda one: one.t)


def agreed(
    said: Sequence[Said], thing: Thing, preset: str = "none", since: float = 0.0
) -> str | None:
    """The words that accept the thing now, folded, or None. `said`: oldest first. `since`: when it
    was shown, or when the user's words last served for it; older ones do not count."""
    start = max((n for n, one in enumerate(said) if one.ask is None and not one.label), default=-1)
    found = None
    if start >= 0 and said[start].t > since and not said[start].cut:
        text = plain(said[start].text, preset)
        found = text if offered(text, thing) or accepts(text, thing, said[start].t) else None
    answers: dict[tuple[str, int] | None, list[Said]] = {}
    for one in said[start + 1 :]:
        answers.setdefault(one.ask, []).append(one._replace(text=plain(one.text, preset)))
    for answer in answers.values():
        if about(answer, thing, preset):
            found = accepting(answer, thing) if answer[0].t > since else None
    return found


def plain(text: str, preset: str) -> str:
    return "\n".join(fold.fold(line, preset).translate(LATIN) for line in text.splitlines())


# An answer. An option is `<name> · <what it does>`.

OPTION_RE = re.compile(r"(?:pitfall-)?([\w-]{1,80}) +· +(.*)")
MARK_RE = re.compile(r" ?\((?:recommended|onerilen)\)$")


def option(line: str) -> tuple[str, str]:
    """(name, what it does), or two empty strings."""
    found = OPTION_RE.fullmatch(MARK_RE.sub("", " ".join(line.split())))
    return (found[1], found[2]) if found else ("", "")


def offered(text: str, thing: Thing) -> bool:
    name, what = option(text)
    return name in thing.names and what in thing.options


def about(answer: Sequence[Said], thing: Thing, preset: str) -> bool:
    """The question was about the thing, or its answer names it."""
    asked = plain(answer[0].asked, preset)
    every = "\n".join([asked, *(one.text for one in answer)])
    names = {name for name, _ in map(option, every.split("\n")) if name}
    if not names.isdisjoint(thing.names):
        return True
    text = marked(every, thing)
    if MINE in text:
        return WORD in text or not thing.by_word
    return thing.by_word and not names and WORD in marked(asked, thing)


def accepting(answer: Sequence[Said], thing: Thing) -> str | None:
    """The offered option was chosen, or an acceptance typed, and nothing else was said."""
    found = None
    for one in answer:
        if one.cut:
            return None
        if offered(one.text, thing) if one.label else accepts(one.text, thing, one.t):
            found = one.text
        elif one.label and option(one.text)[0] not in ("", *thing.names):
            continue  # another one, offered in the same question
        elif one.label or not polite(one.text):
            return None
    return found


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
    "i we it this that the a and for of me my is now please pls thanks yes yep yeah ok okay "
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
    """The text with the names and the words for the kind in it marked."""
    text = re.sub(rf"(?<![\w-])(?:pitfall-)?(?:{one_of(thing.names)}){SUFFIX}(?![\w-])", MINE, text)
    return re.sub(rf"(?<![\w-]){thing.word}(?![\w'-])", WORD, FOREIGN_RE.sub(OTHER, text))


def tokens_of(text: str) -> list[str]:
    """The words and signs of a marked text, without the polite phrases."""
    text = " ".join(POLITE_RE.sub(" ", re.sub(r"\(([^()]*)\)", r" \1 ", text)).split())
    return TOKEN_RE.findall(YES_RE.sub(YES, text))


def polite(text: str) -> bool:
    """Nothing but thanks: it changes nothing about an answer it stands beside."""
    return not ODD_RE.search(text) and all(x in POLITE or x in SIGNS for x in tokens_of(text))


def accepts(text: str, thing: Thing, t: float) -> bool:
    if ODD_RE.search(text):
        return False
    text = marked(text, thing)
    named = WORD in text and (MINE in text or t > thing.alone) if thing.by_word else MINE in text
    tokens = tokens_of(text) if named else []
    if YES not in tokens:
        return False
    if OTHER in text:  # `accept A and B`: one word that accepts and one list of names
        at = [n for n, token in enumerate(tokens) if token in (MINE, OTHER, WORD)]
        between = tokens[at[0] : at[-1]]
        return tokens.count(YES) == 1 and LISTED.issuperset(between) and BY_LIST.issuperset(tokens)
    return all(x in (MINE, OTHER, WORD, YES) or x in POLITE or x in SIGNS for x in tokens)
