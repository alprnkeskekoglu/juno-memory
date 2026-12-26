"""Near-duplicate rules (#86): a new rule that restates a rule of the same file in other words.

Rules are compared on their words, not their characters: the folded text cut into words, the
stopwords (and emphasis words such as `always`) dropped and every word cut to its first
`PREFIX` letters, so `commit` and `committing` or a Turkish word and its suffixed form meet. Two
rules are the same rule when one of these holds:

- their word sets are equal (an emphasis, punctuation or inflection variant);
- the smaller set, of at least three words, is wholly inside the other (a rule restated with a
  few more words); a partial overlap never counts, since one swapped word (`formatter` for
  `linter`, `dev` for `qa`) makes another rule;
- their heads, the instruction before the first `:`, `;`, `(` or ` - `, share at least three
  words and the smaller head is wholly inside the other, and either one rule has no detail after
  its head or the details overlap by `BODY_DICE` (a short and a long copy of one instruction;
  two exceptions to one rule share a head but not their details).

The numbers were tuned on the synthetic pairs in tests/test_ruledup.py (rewordings that must
match, rules that share only a subject word that must not) and checked on a real vault.

Since `always` and `never` are emphasis words, `Never X` is the same rule as `Always X` here; a
pair whose polarity differs (`NEG_RE` finds a negation in one head, or one detail, only) is a
reversal, and the refusal says so instead of "nearly the same" (upstream #1182).
"""

import re
import shlex
from collections.abc import Collection, Iterable
from dataclasses import dataclass

from juno.core import fold
from juno.core.errors import CONFLICT, Refused
from juno.core.vaultfmt import RuleEntry, rule_entries

PREFIX = 5
BODY_DICE = 0.35
HEAD_RE = re.compile(r"[:;(]| - ")
WORD_RE = re.compile(r"\w+")
# Words that add weight but no meaning; dropped with the configured stopwords.
EMPHASIS = frozenset(
    "always never please must really strictly every everywhere each make sure".split()
)
# Short words that carry no meaning of their own; other short words (`dev`, `qa`, `v2`) count.
SHORT = frozenset(
    "a an to in on of at by is it be or as so we me my i you our any all its do us up if per "
    "via the and for are was ve ile bu su o da de ki mi".split()
)
NEG_RE = re.compile(r"\b(?:never|not|no|don't|do not|avoid|stop|without|instead)\b", re.I)


@dataclass(frozen=True)
class Near:
    index: int  # the rule number as `juno rule list` counts it
    entry: RuleEntry
    emphasis: bool  # the new text differs only by emphasis words or punctuation
    reverses: bool = False  # the new text says the opposite (`Never X` against `Always X`)


class NearDuplicate(Refused):
    def __init__(self, message: str, near: Near) -> None:
        super().__init__(message, CONFLICT)
        self.near = near


def words(text: str, preset: str, stopwords: Iterable[str]) -> frozenset[str]:
    stop = {fold.fold(w, preset) for w in stopwords} | EMPHASIS
    found = WORD_RE.findall(fold.fold(text, preset))
    return frozenset(
        w[:PREFIX]
        for w in found
        if w not in stop and (len(w) >= fold.MIN_WORD or (w not in SHORT and w.isalnum()))
    )


def _overlap(a: frozenset[str], b: frozenset[str]) -> tuple[int, float, float]:
    if not a or not b:
        return 0, 0.0, 0.0
    both = len(a & b)
    return both, 2 * both / (len(a) + len(b)), both / min(len(a), len(b))


def _split(text: str) -> tuple[str, str]:
    match = HEAD_RE.search(text)
    return (text[: match.start()], text[match.end() :]) if match else (text, "")


def same_rule(a: str, b: str, preset: str, stopwords: Collection[str]) -> bool:
    wa, wb = words(a, preset, stopwords), words(b, preset, stopwords)
    if wa and wa == wb:
        return True
    both, _, contained = _overlap(wa, wb)
    if both >= 3 and contained == 1.0:
        return True
    (head_a, body_a), (head_b, body_b) = _split(a), _split(b)
    both, _, contained = _overlap(
        words(head_a, preset, stopwords), words(head_b, preset, stopwords)
    )
    if both < 3 or contained < 1.0:
        return False
    detail_a, detail_b = words(body_a, preset, stopwords), words(body_b, preset, stopwords)
    return not detail_a or not detail_b or _overlap(detail_a, detail_b)[1] >= BODY_DICE


def emphasis_only(a: str, b: str, preset: str) -> bool:
    """The same words in the same order once emphasis words and punctuation are dropped, and the
    same polarity: `Always X` against `X`, never `Never X` against `Always X`."""

    def plain(text: str) -> list[str]:
        return [w for w in WORD_RE.findall(fold.fold(text, preset)) if w not in EMPHASIS]

    return plain(a) == plain(b) and negative(a) == negative(b)


def negative(text: str) -> bool:
    return NEG_RE.search(text) is not None


def flipped(old: str, new: str) -> bool:
    """The polarity differs: in the heads, or in the details when both rules have one (so a
    `no emoji` in the detail of one rule alone does not flip it)."""
    (head_a, body_a), (head_b, body_b) = _split(old), _split(new)
    if negative(head_a) != negative(head_b):
        return True
    return bool(body_a.strip() and body_b.strip()) and negative(body_a) != negative(body_b)


def reverses(old: str, new: str, preset: str, stopwords: Collection[str]) -> bool:
    """`new` restates `old` with the opposite polarity: `Never X` for `Always X`, `Don't X` for
    `Do X`."""
    return flipped(old, new) and same_rule(old, new, preset, stopwords)


def find(
    entries: list[RuleEntry],
    rule: str,
    preset: str,
    stopwords: Collection[str],
    skip: int = 0,
    distinct: bool = False,
) -> Near | None:
    """The first rule of the file that `rule` restates; `skip` (a rule number) is left out.
    `distinct`: only one that it reverses, since those two cannot both hold."""
    for index, entry in enumerate(entries, 1):
        if index != skip and entry.text and same_rule(entry.text, rule, preset, stopwords):
            emphasis = emphasis_only(entry.text, rule, preset)
            near = Near(index, entry, emphasis, flipped(entry.text, rule))
            if near.reverses or not distinct:
                return near
    return None


def refusal(scope: str, relpath: str, near: Near, rule: str, skip: int = 0) -> NearDuplicate:
    """`skip`: the number of the rule that `rule` was to replace, with `rule change`."""
    n = near.index
    first = f"remove rule {skip} with `juno rule remove` and " if skip else ""
    anyway = (
        f"; if both rules hold, {first}run `juno rule add --distinct --scope {scope} --quote "
        f'"<your words>" {shlex.quote(rule)}`'
    )
    if near.reverses:
        return NearDuplicate(
            f"the new rule reverses rule {n} of {relpath} (line {near.entry.number}): "
            f'"{near.entry.text}"; to replace it, run `juno rule change --scope {scope} --quote '
            f'"<your words>" {n} {shlex.quote(rule)}`',
            near,
        )
    message = (
        f"rule {n} of {relpath} (line {near.entry.number}) already says nearly the same: "
        f'"{near.entry.text}"; to reword it, run `juno rule change --scope {scope} --quote '
        f'"<your words>" {n} "<new text>"`'
    )
    if near.emphasis and not near.entry.pinned:
        message += (
            f"; the new text only adds emphasis, so to keep the rule in every prompt run "
            f'`juno rule pin --scope {scope} --quote "<your words>" {n}`'
        )
    return NearDuplicate(message + anyway, near)


def alike(text: str, rule: str, preset: str, stopwords: Collection[str]) -> list[str]:
    """The rules of the file that `rule` seems to restate."""
    found = [e.text for e in rule_entries(text) if e.text]
    return [x for x in found if same_rule(x, rule, preset, stopwords)]


def pairs(text: str, preset: str, stopwords: Collection[str]) -> list[tuple[int, int]]:
    """(earlier, later) rule numbers of every pair of rules in one file that say the same."""
    texts = [(i, e.text) for i, e in enumerate(rule_entries(text), 1) if e.text]
    return [
        (i, j)
        for k, (i, a) in enumerate(texts)
        for j, b in texts[k + 1 :]
        if same_rule(a, b, preset, stopwords)
    ]
