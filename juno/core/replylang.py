"""Is a reply in the language the user reads? A mechanical check for the Stop hook.

A rule such as "always answer in Turkish" fades once a session fills with English tool output
and subagent reports, even when it is re-sent every prompt. The Stop hook therefore checks the
reply itself: only prose the user reads counts (code, paths, links, quotes and drafted text are
removed first), and a reply is flagged only when it is clearly in English. False negatives are
preferred to false positives: short replies, mixed replies and an English draft framed in
Turkish are not flagged.

Pure and deterministic; a 4,000-character reply takes well under a millisecond.
"""

import json
import re
from collections.abc import Sequence

from juno.core import fold

# Languages the check can expect, by `[language] reply` value. Only Turkish is detected so far.
LANGUAGES = {"tr": "Turkish"}
VAULT = "en"  # the language vault text is written in (core.md)
AUTO, OFF = "auto", "off"
SETTINGS = (AUTO, OFF, *LANGUAGES)
# `auto` expects a language only under a preset that is that language (`multi` is any).
PRESET_LANGUAGE = {"tr": "tr"}

LIMIT = 6000  # characters read from the start of each text block
TURN_LIMIT = 16000  # characters read from a turn, newest blocks first
ENGLISH_MIN = 3  # English function words that make the prompts of a session clearly English
MIN_WORDS = 25  # prose words before a reply is judged at all
EN_SHARE = 0.2  # English function words per prose word, at least
TR_PER_EN = 0.25  # Turkish evidence per English function word, at most
# Terse English reports (bullets, tables) carry fewer function words: they count when there is
# next to no Turkish evidence at all.
TERSE_EN_SHARE = 0.1
TERSE_TR_SHARE = 0.05

FENCE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,}).*?(?:^[ \t]*\1[ \t]*$|\Z)", re.M | re.S)
INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
QUOTE_LINE_RE = re.compile(r"^[ \t]*>.*$", re.M)
QUOTED_RE = re.compile(r'"[^"\n]*"|“[^”\n]*”')
TABLE_RE = re.compile(r"^[ \t]*\|.*$", re.M)
APOSTROPHE = "\u2019"  # typographic apostrophe, read as '
EDGE = "\"'\u2018\u2019“”()[]{}<>*_.,;:!?…"

# Words that are Turkish and not English or code. `var`, `ben`, `ama`, `once`, `o`, `a` are
# left out on purpose; words with a Turkish letter count by the letter.
TR_WORDS = frozenset(
    "ve bir bu ile gibi daha sonra kadar olarak olan ise yani veya ancak bunu buna bunda bundan"
    " bunlar bunun onu ona onun onlar tamam evet yok ne neden hangi nerede zaten hem ya da de"
    " mi mu sadece yine bile diye artik simdi icin degil nasil".split()
)
# English function words that are not also Turkish or code words (no `a`, `an`, `in`, `on`,
# `at`, `o`, `var`, and no `her`, which is Turkish "every").
EN_WORDS = frozenset(
    "the and or but if then so is are was were be been being have has had do does did will"
    " would can could should may might must not it its this that these those there here what"
    " which who when where why how with without from into of to by for as about than also just"
    " only all any some each every other such more most very i you we they he she him them"
    " our your my me us their i'm it's don't doesn't isn't can't won't i'll i've you're we're"
    " that's there's let's i'd".split()
)
# A reply that frames a draft for an outward artifact names it in Turkish (a commit "mesaj",
# a PR "aciklama", a "taslak"); the draft itself is English on purpose.
DRAFT_CUE_RE = re.compile(r"\b(?:taslak|mesaj|açıklama|metin|metn)\w*", re.I)  # noqa: RUF001
DRAFT_TR_MIN = 3  # Turkish evidence words a reply with a draft cue needs to pass


def expected(setting: str, preset: str) -> str:
    """The language replies are checked for ('' for none): an explicit language, or with `auto`
    the preset's own language (`tr`); `none`, `multi` and `off` check nothing."""
    if setting in LANGUAGES:
        return setting
    if setting == AUTO:
        return PRESET_LANGUAGE.get(preset, "")
    return ""


def clearly_english(prompts: Sequence[str]) -> bool:
    """Whether the typed prompts are clearly English; a few short ones ("ok", "devam") are not."""
    if any(fold.looks_turkish(text) for text in prompts):
        return False
    _, tr, en = counts(prose("\n".join(prompts)))
    return en >= ENGLISH_MIN and not tr


def spoken(setting: str, preset: str, prompts: Sequence[str]) -> str:
    """The language the user talks to Claude in, when it is not English ('' otherwise): the one
    the config names unless the prompts are clearly English, else under `multi` Turkish when most
    of them look Turkish. Vault text is always English (core.md), so '' also means: the same as
    the vault."""
    named = setting if setting in LANGUAGES else PRESET_LANGUAGE.get(preset, "")
    if named or preset != "multi":
        return "" if clearly_english(prompts) else named
    turkish = sum(fold.looks_turkish(text) for text in prompts)
    return "tr" if turkish * 2 > len(prompts) else ""


def name(lang: str) -> str:
    return LANGUAGES.get(lang, lang)


def table_row(match: re.Match[str]) -> str:
    """A table row is dropped when inline code is most of it, kept as prose otherwise."""
    row = match.group(0)
    code = sum(len(c) for c in INLINE_CODE_RE.findall(row))
    rest = len(re.sub(r"[\s|:-]", "", INLINE_CODE_RE.sub("", row)))
    return "" if code >= rest else row


def prose(message: str) -> str:
    """The reply without fenced code, blockquote lines, code-heavy table rows, inline code and
    quoted spans: what is left is read word by word by `words`."""
    text = FENCE_RE.sub(" ", fold.nfc(message))
    text = QUOTE_LINE_RE.sub(" ", text)
    text = TABLE_RE.sub(table_row, text)
    return QUOTED_RE.sub(" ", INLINE_CODE_RE.sub(" ", text))


def words(message: str, stripped: bool = False) -> list[str]:
    """Prose words: a token is skipped when it is a link, a path or file name, an identifier
    (digits, `_`, dots, inner capitals), a flag or an @mention."""
    out: list[str] = []
    for token in (message if stripped else prose(message)).split():
        if token[0] in "@-#$" or "/" in token or "\\" in token:
            continue
        word = token.strip(EDGE).replace(APOSTROPHE, "'")
        if not word.isalpha() and not word.replace("'", "").replace("-", "").isalpha():
            continue
        if not word.islower():
            stem = word.split("'")[0]
            if stem[1:] != stem[1:].lower() and stem != stem.upper():
                continue  # camelCase, PascalCase
        out.append(word)
    return out


def counts(text: str) -> tuple[int, int, int]:
    """(prose words, Turkish evidence words, English function words) of text `prose` made."""
    found = words(text, stripped=True)
    tr = en = 0
    letters = fold.TR_LETTERS
    for word in found:
        lower = word.lower()
        if lower in EN_WORDS:
            en += 1
        elif (
            lower in TR_WORDS
            or not letters.isdisjoint(word)
            or ("'" in word and fold.TR_SUFFIX_RE.search(word))
        ):
            tr += 1
    return len(found), tr, en


def turn_texts(lines: Sequence[str]) -> list[str] | None:
    """The main-chain assistant text blocks after the last entry that started a model turn
    (`starts_turn`), oldest first; None when the tail holds no such entry. Read from the end,
    so only the current turn is parsed and a later Stop never judges an earlier turn again."""
    found: list[str] = []
    for line in reversed(lines):
        if '"assistant"' not in line and '"user"' not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("isSidechain") or entry.get("isMeta"):
            continue
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if entry.get("type") == "user":
            if starts_turn(content):
                found.reverse()
                return found
        elif entry.get("type") == "assistant" and isinstance(content, list):
            found += [
                b["text"]
                for b in reversed(content)
                if isinstance(b, dict)
                and b.get("type") == "text"
                and isinstance(b.get("text"), str)
            ]
    return None


def starts_turn(content: object) -> bool:
    """A main-chain user entry that starts a model turn: a typed prompt, a subagent hand-back, a
    task notification or another injected message; never a tool result."""
    if isinstance(content, list):
        return any(not (isinstance(b, dict) and b.get("type") == "tool_result") for b in content)
    return content is not None


def turn_blocks(message: str, earlier: Sequence[str] = ()) -> list[str]:
    """The turn's text blocks, newest first up to TURN_LIMIT characters; a block equal to the
    final reply is not counted twice."""
    reply = message.strip()
    texts = [t for t in earlier if t.strip() != reply] + [message]
    out: list[str] = []
    budget = TURN_LIMIT
    for text in reversed(texts):
        if budget <= 0:
            break
        out.append(text[: min(budget, LIMIT)])
        budget -= len(text)
    return out


def english(total: int, tr: int, en: int, text: str) -> bool:
    """The one-block rule: English dominates and Turkish evidence is near zero, unless the
    block frames a draft in Turkish."""
    found = (en >= EN_SHARE * total and tr <= TR_PER_EN * en) or (
        en >= TERSE_EN_SHARE * total and tr <= TERSE_TR_SHARE * total
    )
    return found and not draft(tr, text)


def drifted(message: str, lang: str, earlier: Sequence[str] = ()) -> bool | None:
    """True when the turn's replies hold 25+ prose words in blocks that are not in `lang`,
    False when they do not, None when the turn has too little prose to judge or `lang` is not
    one the check knows.

    Each block is judged on its own, since the user reads every one: a block of 25+ words by
    the one-block rule, a shorter one when English function words outnumber the Turkish
    evidence. A long Turkish summary therefore does not excuse English progress notes."""
    if lang != "tr":
        return None
    seen = wrong = 0
    for block in turn_blocks(message, earlier):
        text = prose(block)
        total, tr, en = counts(text)
        seen += total
        long = total >= MIN_WORDS
        if english(total, tr, en, text) if long else en > tr and not draft(tr, text):
            wrong += total
            if wrong >= MIN_WORDS:
                return True
    return None if seen < MIN_WORDS else False


def draft(tr: int, text: str) -> bool:
    return tr >= DRAFT_TR_MIN and bool(DRAFT_CUE_RE.search(text))


NOTE = (
    "Juno: your previous reply was not in {name}, the reply language set for this user "
    "([language] reply). Answer in {name} unless the user asked for another language; code, "
    "commands and text drafted for commits, PRs or tickets may stay in English."
)


def note(lang: str) -> str:
    return NOTE.format(name=name(lang))
