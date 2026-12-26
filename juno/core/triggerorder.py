"""Whether a sentence the user typed or chose orders one change of a trigger list (#123). Pure.

A rule without its trigger is never shown again, so the orders are a short list of whole sentences
(`FORMS`), and every other sentence is none: one word more ("from the triggers of the other rule",
"is a bad idea") can turn an order into its opposite. Juno then asks with an option that is an
order (`option`), which costs one question."""

import re
from collections.abc import Collection, Sequence

from juno.core import fold, trigshape

STOP_RE = re.compile(r"[.!?;](?=\s|$)")
TAKEN_BACK_RE = re.compile(
    r"\W*(?:no|nope|not|don't|wait|cancel|never|just kidding|forget it|hayir|yok|dur|vazgec|iptal|"
    r"bosver|saka)\b"
)
GONE, COME, KEPT, LEFT, NAME = "\x01", "\x02", "\x03", "\x04", "\x05"
ANY = f"[{GONE}-{LEFT}]"
TOKEN_RE = re.compile(rf"[{GONE}-{NAME}]|[\w']+|[^\w\s]")
QUOTES_RE = re.compile(r"[`\"*\u201c\u201d]")
SUFFIX = r"(?:['\u2019](?:y?[iu\u0131\u00fc]|n[iu\u0131\u00fc]))?"  # "x'i": the object of the verb

_SOME = rf"{ANY}(?: (?:,|and|, and|ve|ile) {ANY})*"
_OLD, _NEW, _ALL = f"(?P<gone>{_SOME})", f"(?P<come>{_SOME})", f"(?P<all>{_SOME})"
_RULE = rf"(?:(?:the|this|that)(?: (?:{ANY}|{NAME}))? (?:rule|topic)|topic {NAME})"
_LIST = rf"(?:the|its|{_RULE}'s) triggers(?: of {_RULE})?"
_PLEASE = rf"(?:(?:ok|okay|yes|please|then|now|also|just|let's|we should|for {_RULE}) (?:, )?)*"
_THANKS = r"(?: (?:, )?(?:please|now|\( recommended \)))?"
_DROP = "(?:remove|drop|delete)"
_LUTFEN = r"(?:(?:tamam|evet|lutfen|simdi|artik) (?:, )?)*(?:bu kuralin )?"
_SAGOL = r"(?: (?:, )?(?:lutfen|\( onerilen \)))?"
_SIL = "(?:kaldir|kaldiralim|cikar|cikaralim|sil|silelim)"
_BUNU = rf"{_OLD} (?:tetikleyicisini|tetikleyicilerini|(?:i )?tetikleyicilerden)"
FORMS = [
    re.compile(before + form + after)
    for before, after, forms in (
        (
            _PLEASE,
            _THANKS,
            (
                rf"set {_LIST} to (?:: )?{_ALL}",
                rf"{_LIST} should be (?:only |just )?{_ALL}",
                rf"make {_ALL} the only triggers?",
                rf"let {_ALL} be the only triggers?(?: there)?",
                rf"(?:only keep|keep only) {_ALL} (?:as|in) (?:the )?triggers",
                rf"add {_NEW} to {_LIST}",
                rf"add the {_NEW} triggers? to {_RULE}",
                rf"{_RULE} should also fire on {_NEW}",
                rf"{_DROP} {_OLD} from {_LIST}(?: and add {_NEW})?",
                rf"{_DROP} the {_OLD} triggers?",
                rf"take {_OLD} out of {_LIST}",
            ),
        ),
        (
            _LUTFEN,
            _SAGOL,
            (
                rf"tetikleyicileri? (?:: )?(?:sadece |yalnizca )?{_ALL} olsun",
                rf"{_NEW} (?:i )?tetikleyicilere ekle",
                rf"tetikleyicilere {_NEW} (?:i )?ekle",
                rf"bu kural {_NEW} yazinca da gelsin",
                rf"{_BUNU} {_SIL}(?: (?:, |ve ){_NEW} (?:i )?ekle)?",
                rf"tetikleyicilerden {_OLD} {_SIL}",
            ),
        ),
    )
    for form in forms
]


def option(new: Sequence[str]) -> str:
    """The order that always counts."""
    return f"Set the triggers to: {', '.join(new)}"


def orders(
    source: str,
    quote: str,
    old: list[str],
    new: list[str],
    left: Collection[str] = (),
    name: str = "",
) -> bool:
    """`source`: a prompt or a chosen option, folded, that holds the folded `quote`; `new`: the
    whole list to be; `left`: what was asked for and is too generic to be taken; `name`: the topic
    itself."""
    said, asked, after = sentence(source, quote)
    if asked or TAKEN_BACK_RE.match(fold.ascii_fold(after).replace("\u2019", "'")):
        return False
    if " ".join(said.split()) == option(new).lower():
        return True  # whatever words the triggers are made of
    marks = {name: NAME} if name else {}
    marks |= dict.fromkeys(left, LEFT) | dict.fromkeys(new, COME) | dict.fromkeys(old, GONE)
    marks |= {t: KEPT for t in new if t in old}
    found: list[str] = []  # the triggers of the sentence, in order
    text = QUOTES_RE.sub("", said)
    if re.search(f"[{GONE}-{NAME}]", text) or not marks:
        return False
    names = "|".join(trigshape.pattern(t).pattern for t in sorted(marks, key=len, reverse=True))

    def mark(match: re.Match[str]) -> str:
        which = marks[match["name"]]
        found.extend([match["name"]] if which != NAME else [])
        return f" {which} "

    text = re.sub(f"(?P<name>{names}){SUFFIX}", mark, text)
    text = " ".join(TOKEN_RE.findall(fold.ascii_fold(text).replace("\u2019", "'")))
    return any((m := form.fullmatch(text)) and says(m, found, old, new, left) for form in FORMS)


def says(
    match: re.Match[str], found: list[str], old: list[str], new: list[str], left: Collection[str]
) -> bool:
    """Whether the triggers in the places of the form are the ones the change is about."""
    parts = {k: v for k, v in match.groupdict().items() if v}
    place = {k: named(match, k, found) - set(left) for k in parts}
    if "all" in place:
        return place["all"] == set(new)
    return place.get("come", set()) == set(new) - set(old) and place.get("gone", set()) == set(
        old
    ) - set(new)


def named(match: re.Match[str], group: str, found: list[str]) -> set[str]:
    start, end = match.span(group)
    first = len(re.findall(ANY, match.string[:start]))
    return set(found[first : first + len(re.findall(ANY, match.string[start:end]))])


def sentence(text: str, quote: str) -> tuple[str, bool, str]:
    """(the whole sentences of the text the quote is a part of, whether they ask, what follows):
    "to: a" out of "to: a, b" says something else."""
    at = text.index(quote)
    start = max((m.end() for m in STOP_RE.finditer(text, 0, at)), default=0)
    stop = STOP_RE.search(text, at + len(quote) - 1)
    end = stop.start() if stop else len(text)
    said = text[start:end]
    return said, "?" in said or (stop is not None and stop[0] == "?"), text[end + 1 :]
