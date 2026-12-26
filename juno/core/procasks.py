"""`asks`: how the user themselves asks for a procedure's flow, in their own language (#132).

Claude Code picks a skill by its description, and the rest of that text is written by a model in
English. A phrase is kept only when it stands in a prompt the user typed (pasted blocks never
count), and it is stored without what does not belong in a description every session reads:
quote marks, ticket keys, paths, numbers, flags and mentions. One with a name, an e-mail address
or a secret is dropped whole, and so is one that says nothing (`bunu yap`).

What is left holds words, apostrophes and hyphens only, so it cannot end the quoted YAML string
or the front matter list it is written in.
"""

import re
from collections.abc import Collection, Mapping, Sequence
from typing import NamedTuple

from juno.core import fold, injection, privacy, procfmt, prompts, skillfmt, topics

MAX_ASKS, CHARS = procfmt.MAX_ASKS, procfmt.ASK_CHARS
WORDS = (2, 6)
QUOTES_RE = re.compile('["`\u201c\u201d\u201e\u201f\u00ab\u00bb\u2033\u300c\u300d\uff02]')
WORD_RE = re.compile(r"[^\W\d_]+(?:['\u2019-][^\W\d_]+)*")
EDGE = ".,;:!?()[]{}<>|*#=+&%$^~\u2026\u2014\u2013'\u2018\u2019-"
# Words that start or steer any work: a phrase of only these, stop words and generic triggers
# names no flow.
GENERAL = frozenset(
    """a again ahead all an and are at can continue do finish for go i in is it me my new next no
    now of ok okay on one or proceed redo start stop that the thing things this to try way we with
    work works yes you
    ayni basla baslat ben bir biz bitir bak bu bunu da de dene devam edelim eder et evet hadi haydi
    hallet hayir hepsi hepsini icin ile isi ki mi misin mu musun ne olur o ona onu onun oyle peki
    sen su sunu soyle tamam tekrar yap yapalim yapar yapin yapsana ve yine""".split()
)


class Limits(NamedTuple):
    """What the config adds to the checks."""

    preset: str = "none"
    stopwords: Collection[str] = ()
    stoplist: Collection[str] = ()  # `[triggers] stoplist`, folded
    names: Collection[str] = ()  # `[privacy] names`
    prefixes: Sequence[str] | None = None


def plain(text: str) -> str:
    return " ".join(QUOTES_RE.sub("", injection.clean(fold.nfc(text))).split())


def typed(phrase: str, sources: Sequence[str]) -> str:
    """The user's own spelling of the phrase, from the first typed prompt that has it, or ""."""
    wanted = [loose(w) for w in plain(phrase).split()]
    if not wanted:
        return ""
    for source in sources:
        for line in prompts.strip_pastes(source).splitlines():
            tokens = plain(line).split()
            said = [loose(t) for t in tokens]
            for i in range(len(tokens) - len(wanted) + 1):
                if said[i : i + len(wanted)] == wanted:
                    return " ".join(tokens[i : i + len(wanted)])
    return ""


def loose(token: str) -> str:
    """A token to compare: any case, without the punctuation around it. Whole tokens only: `jane`
    is not a word of `jane.roe@corp.example`, nor `ABC` of `ABC-12`."""
    return token.strip(EDGE).casefold()


def seen(ask: str, sources: Sequence[str]) -> bool:
    """A typed prompt has the stored phrase, whatever ticket key or number stands inside it."""
    wanted = f" {fold.fold(ask)} "
    return any(
        wanted in f" {fold.fold(' '.join(bare(plain(line))))} "
        for source in sources
        for line in prompts.strip_pastes(source).splitlines()
    )


def named(phrase: str, limits: Limits) -> bool:
    """It holds one of `[privacy] names`, also with a case ending (`Deniz'e`, `denize`)."""
    words = fold.fold(phrase, limits.preset).replace("\u2019", "'").split()
    forms = [{w, w.partition("'")[0], *fold.stems(w, limits.preset)} for w in words]
    for name in limits.names:
        parts = fold.fold(name, limits.preset).split()
        spots = range(len(forms) - len(parts) + 1) if parts else range(0)
        if any(all(p in forms[i + n] for n, p in enumerate(parts)) for i in spots):
            return True
    return False


def bare(phrase: str) -> list[str]:
    """The words left without ticket keys, paths, file names, numbers and flags."""
    found = [t.strip(EDGE) for t in phrase.split() if not t.startswith(("-", "@", "~", "[", "<"))]
    return [t for t in found if WORD_RE.fullmatch(t)]


def says_nothing(words: Sequence[str], limits: Limits) -> bool:
    stop = {fold.fold(w, limits.preset) for w in limits.stopwords}
    return all(
        fold.fold(w, "tr") in GENERAL
        or (folded := fold.fold(w, limits.preset)) in stop
        or topics.stoplisted(folded, limits.stoplist)
        for w in words
    )


def trimmed(words: list[str], limits: Limits) -> list[str]:
    """Without the stop words around it, down to two words: `bunu siteye y\u00fckle` is `siteye
    y\u00fckle`, which the user also says with another word before it."""
    stop = {fold.fold(w, limits.preset) for w in limits.stopwords}
    while len(words) > WORDS[0] and fold.fold(words[0], limits.preset) in stop:
        words = words[1:]
    while len(words) > WORDS[0] and fold.fold(words[-1], limits.preset) in stop:
        words = words[:-1]
    return words


def accept(phrase: object, sources: Sequence[str], limits: Limits) -> str:
    """The phrase as it is stored, or "" when it may not be."""
    found = typed(phrase, sources) if isinstance(phrase, str) else ""
    if not found or "[redacted" in found or privacy.scan(found, limits.prefixes):
        return ""
    if named(found, limits) or injection.find(found):
        return ""
    words = trimmed(bare(found), limits)
    text = " ".join(words)
    if not WORDS[0] <= len(words) <= WORDS[1] or len(text) > CHARS or says_nothing(words, limits):
        return ""
    return text


def accepted(raw: object, sources: Sequence[str], limits: Limits) -> list[str]:
    found = [accept(p, sources, limits) for p in raw] if isinstance(raw, list) else []
    return merged([], [p for p in found if p], {}, limits.preset)


def key(phrase: str) -> str:
    """What the state file counts a phrase under: a hash, never the user's words."""
    return skillfmt.sha(fold.fold(phrase))[:12]


def alike(one: str, two: str, preset: str) -> bool:
    a, b = (f" {fold.fold(p, preset)} " for p in (one, two))
    return a in b or b in a


def merged(
    old: Sequence[str], new: Sequence[str], counts: Mapping[str, int], preset: str = "none"
) -> list[str]:
    """`old` with the new wordings, at most four. When it is full, one new wording a time takes
    the place of the one that matched least often (the oldest of those). A phrase nobody counted
    yet was typed once, when it was learned."""
    out = list(old[:MAX_ASKS])
    for phrase in new:
        if any(alike(phrase, had, preset) for had in out):
            continue
        if len(out) < MAX_ASKS:
            out.append(phrase)
        elif len(old) >= MAX_ASKS:
            out.remove(min(old[:MAX_ASKS], key=lambda p: counts.get(key(p), 1)))
            return [*out, phrase]
    return out
