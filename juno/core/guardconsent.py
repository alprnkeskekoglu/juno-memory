"""Whether the user's own words that name a guard decline it (#128).

A queued item counts as chosen when its id stands in a prompt the user typed or an answer they
chose. For a guard that is not enough: `juno guard off <id>` and "No, keep <id> off" name it too.
What the user last typed and what they last chose about it must both not decline it. When in
doubt it counts as declined: asking again costs one question."""

import re
from collections.abc import Sequence

from juno.core import fold

PART_RE = re.compile(r"\s[\u00b7|\u2013\u2014-]\s|[:,;.!\n()]|(?<=\?)")
ID_LIKE_RE = re.compile(r"(?<![a-z0-9])(?:[0-9a-f]{8}|r[0-9a-f]{6})(?![a-z0-9])")
WORD_RE = re.compile(r"\w{3,}")
LESSON_SHARE = 0.6
NO = r"(?:no|nope|never|none|not|hayir|yok)"
OFF = (
    r"(?:off|disabled?|disabling|reject(?:ed)?|declined?|refused?|removed?|stop|skip|cancel"
    r"|kapat\w*|kapali|reddet\w*|istemiyorum|istemem|iptal|vazgec\w*|hayir)"
)
ACCEPT = r"(?:enable|accept|activate|turn|use|want|allow|approve)"
NEGATION = r"\b(?:do not|don't|dont|never|not|no need to|won't)\s+(?:\w+\s+){0,3}?"
NEGATED_TR = r"\b(?:kabul etme|onaylama|acma|etkinlestirme|aktif etme|aktiflestirme|kullanma)\b"
NO_START_RE = re.compile(rf"\W*{NO}\b")
ONLY_NO_RE = re.compile(rf"\W*(?:{NO}|{OFF})\W*")
DECLINE_RE = re.compile(
    rf"\b{OFF}\b|\bguard\s+(?:replay|measure|list)\b|\b(?:leave|keep)\b.*\bcandidate\b"
    rf"|{NEGATION}{ACCEPT}\b|{NEGATED_TR}"
)
NOT_IT_RE = re.compile(rf"{NEGATION}{ACCEPT}\s+(?:it|this|that|the guard)\b|{NEGATED_TR}")
ASKS_RE = re.compile(r"\W*(?:why|what|how|when|which|neden|niye|nicin|nasil|ne)\b")
LATIN = str.maketrans("\u0131\u015f\u011f\u00fc\u00f6\u00e7\u2019", "isguoc'")


def declined(
    said: Sequence[Sequence[str]], ids: Sequence[str], lesson: str = "", preset: str = "none"
) -> bool:
    """`said`: lists of texts, oldest first, such as the prompts and the answers. `lesson`: the
    pitfall's text, which an option may repeat ("<id> \u00b7 Do not use ...") without declining."""
    word = re.compile(r"(?<![a-z0-9])(?:" + "|".join(map(re.escape, ids)) + r")(?![a-z0-9])")
    known = set(WORD_RE.findall(plain(lesson, preset)))
    for texts in said:
        about = [t for t in (plain(text, preset) for text in texts) if word.search(t)]
        if about and declines(about[-1], word, known):
            return True
    return False


def plain(text: str, preset: str) -> str:
    return "\n".join(fold.fold(line, preset).translate(LATIN) for line in text.splitlines())


def repeats(part: str, known: set[str]) -> bool:
    words = set(WORD_RE.findall(part))
    return bool(words) and len(words & known) >= LESSON_SHARE * len(words)


def declines(text: str, word: re.Pattern[str], known: set[str]) -> bool:
    parts = [p.strip() for p in PART_RE.split(text) if p and p.strip()]
    parts = [p for p in parts if word.search(p) or not repeats(p, known)]
    alone = all(word.fullmatch(found) for found in ID_LIKE_RE.findall(text))
    if alone and parts and NO_START_RE.match(parts[0]):
        return True
    mine = False  # in what follows the id, up to the next guard's
    for part in parts:
        if word.search(part):
            mine = True
            if NO_START_RE.match(part) or DECLINE_RE.search(part) or asks(part):
                return True
        elif ID_LIKE_RE.search(part):
            mine = False
        elif (mine or alone) and (NOT_IT_RE.search(part) or (mine and ONLY_NO_RE.fullmatch(part))):
            return True
    return False


def asks(part: str) -> bool:
    return part.endswith("?") and ASKS_RE.match(part) is not None
