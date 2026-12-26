"""Was an injected item of use? (#125)

The session-end run answers one word per item it saw injected: `used`, `not_relevant` or
`contradicted`; no answer is no judgement. An item's counters belong to its text and triggers
(`fingerprint`), so an edit starts them again. The limits are starting values, not measured."""

import hashlib
import re
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

from juno.core import fold, linekey, topics, vaultfmt

USED, NOT_RELEVANT, CONTRADICTED = VERDICTS = ("used", "not_relevant", "contradicted")
SHOWN = "shown"  # a session's mark on an item while it has no judgement
TOPIC_PREFIX = "topic-"
MUTABLE = (topics.PITFALL_PREFIX, topics.KNOWLEDGE_PREFIX)
JUDGED = (*MUTABLE, TOPIC_PREFIX)
HARMFUL = "harmful"
MUTE_NOT_RELEVANT = 20
MUTE_SESSIONS = 5
MAX_ITEMS = 12
ITEM_CHARS = 120
TITLE_CHARS = 40  # of a knowledge title in front of the lines that were shown
READ_CHARS = 40  # of a line that must stand in the list for the judge to have read it
FLAG_DAYS = 90
SIDS_KEPT = 60
# The judge's part of the card prompt stays under a tenth of it (measured in tests): 8% of the
# fixed prompt text (about 11,000 characters with an empty vault) and the digest.
PROMPT_SHARE = 0.08
PROMPT_FIXED = 11000
MIN_LABELS = 50
MIN_PRECISION = 0.9
RUN_PREFIX = "mute-"

# What a user types to label a judgement. "not used" is no verdict: it may mean either of two.
SAID_RE = re.compile(
    r"(?<![a-z0-9])(?:(?P<id>j[0-9a-f]{6})(?![a-z0-9])"
    r"|(?P<unclear>(?:not|never|isn't|wasn't|un)[\s-]*(?:\w+\s+)?(?:used|contradicted)"
    r"|kullanilma\w*|(?:used|relevant|kullanildi|ilgisiz|alakasiz)\s+degil)"
    r"|(?P<not_relevant>(?:not|isn't|wasn't)[\s_-]+relevant|irrelevant|ilgisiz|alakasiz)"
    r"|(?P<used>used|kullanildi)|(?P<contradicted>contradicted|celisti|celisiyor))(?![a-z])"
)
CLAUSE_RE = re.compile(r"[;\n]+|\.(?=\s|$)")

INSTRUCTION = (
    '- "judgements": an object {"<id>": "<word>"} for the "Injected notes" of the vault state, '
    'which hooks showed Claude in this segment. "used": the digest shows a step that follows the '
    'note. "not_relevant": the work had nothing to do with it. "contradicted": a result or a user '
    "correction in the digest shows the note is wrong. Leave out an id the digest does not "
    "settle; no other ids or words."
)
HEAD = "Injected notes (id: text):"


class Item(NamedTuple):
    name: str
    rel: str
    text: str  # one line for a person or the judge
    sha: str


def short_id(name: str) -> str:
    return "n" + hashlib.sha256(name.encode()).hexdigest()[:5]


def content(entry: topics.Entry, body: str) -> str:
    """What an item says, without the bookkeeping Juno itself updates (dates, sources, links)."""
    if len(entry) > 3:
        return str(entry[3])
    if entry[0].startswith(TOPIC_PREFIX):
        return "\n".join(vaultfmt.rule_texts(body))
    fields, text = vaultfmt.parse_frontmatter(body)
    lines = [x.strip() for x in text.splitlines() if x.strip() and not x.startswith("Links:")]
    return "\n".join([str(fields.get("title") or ""), str(fields.get("summary") or ""), *lines])


def fingerprint(entry: topics.Entry, body: str = "") -> str:
    raw = "\n".join([",".join(sorted(entry[2])), content(entry, body)])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def headline(entry: topics.Entry, body: str) -> str:
    lines = [x.lstrip("#- ").strip() for x in content(entry, body).splitlines()]
    return "; ".join(x for x in lines if x)


def shown_text(title: str, lines: Sequence[str]) -> tuple[str, list[str]]:
    """What the judge reads of a knowledge block: a short title and the lines the session saw.
    Also the lines that stand in the list far enough to be read, since its text is cut."""
    head = title if len(title) <= TITLE_CHARS else title[: TITLE_CHARS - 1] + "…"
    text, read = head, []
    for line in lines:
        said = linekey.statement(line) if line.startswith("- ") else line.lstrip("# ")
        if len(text) + 2 + min(len(said), READ_CHARS) <= ITEM_CHARS:
            read.append(line)
        text += f"; {said}"
    return text, read


def room(digest: str) -> int:
    return int(PROMPT_SHARE * (PROMPT_FIXED + len(digest))) - len(INSTRUCTION) - len(HEAD) - 3


def item_lines(items: Sequence[Item], digest: str) -> list[tuple[Item, str]]:
    """The items the prompt lists, each with its line, within the share the judge may take."""
    left = room(digest)
    found: list[tuple[Item, str]] = []
    for item in items[:MAX_ITEMS]:
        text = item.text if len(item.text) <= ITEM_CHARS else item.text[: ITEM_CHARS - 1] + "…"
        line = f"{short_id(item.name)}: {text}"
        if len(line) + 1 > left:
            break
        found.append((item, line))
        left -= len(line) + 1
    return found


def fresh(sha: str, rel: str) -> dict[str, Any]:
    return {"sha": sha, "rel": rel, "shown": 0, **dict.fromkeys(VERDICTS, 0), "sids": {}}


def judged(entry: Mapping[str, Any]) -> int:
    return sum(int(entry.get(v) or 0) for v in VERDICTS)


def note(entry: dict[str, Any], sid8: str, verdict: str, now: float, asked: bool = True) -> bool:
    """Count one session for an item, once: later runs of the same session change nothing.
    `verdict` is "" for an item without a judgement. An item the prompt had no room for (`asked`
    false) is noted but not counted: the limits are over sessions the judge was asked about.
    True when a judgement counted."""
    sids = entry["sids"]
    if sid8 in sids:
        return False
    entry["shown"] += asked
    entry["t"] = now
    sids[sid8] = verdict or SHOWN
    for old in list(sids)[:-SIDS_KEPT]:
        del sids[old]
    if verdict:
        entry[verdict] += 1
    return bool(verdict)


def mute_reason(entry: Mapping[str, Any]) -> str:
    """Why an item should not be shown any more, or "" (the two limits of #125)."""
    if int(entry.get("shown") or 0) < MUTE_SESSIONS:
        return ""
    if int(entry.get(CONTRADICTED) or 0) > int(entry.get(USED) or 0):
        return HARMFUL
    if int(entry.get(NOT_RELEVANT) or 0) >= MUTE_NOT_RELEVANT and not entry.get(USED):
        return NOT_RELEVANT
    return ""


def mutable(name: str) -> bool:
    """A rule topic is never muted, whatever its counts say."""
    return name.startswith(MUTABLE)


def counts(entry: Mapping[str, Any]) -> str:
    return (
        f"shown in {entry.get('shown') or 0} sessions: {entry.get(USED) or 0} used, "
        f"{entry.get(NOT_RELEVANT) or 0} not relevant, {entry.get(CONTRADICTED) or 0} contradicted"
    )


def judgement_id(sid8: str, name: str) -> str:
    return "j" + hashlib.sha256(f"{sid8}:{name}".encode()).hexdigest()[:6]


def typed_labels(text: str) -> dict[str, str]:
    """Judgement id -> the verdict a typed text gives it. The word must stand with the id: after
    it (`j1 used, j2 and j3 not relevant`) or, when the clause starts with the word, before it
    (`used: j1, j2`). A clause that leaves a word without an id, or an id without a word,
    says nothing: it can be read in two ways. The last word on an id counts."""
    found: dict[str, str] = {}
    for clause in CLAUSE_RE.split(fold.nfc(text)):
        said = [(str(m.lastgroup), m["id"]) for m in SAID_RE.finditer(fold.fold(clause, "tr"))]
        if not said:
            continue
        words = [kind for kind, _ in said if kind != "id"]
        if said[0][0] != "id":
            said.reverse()
        pairs: dict[str, str] = {}
        waiting: list[str] = []
        used = 0
        for kind, item_id in said:
            if kind == "id":
                waiting.append(item_id)
            elif waiting:
                pairs |= dict.fromkeys(waiting, kind)
                waiting = []
                used += 1
        if used == len(words) and not waiting:
            found |= pairs
    return {i: word for i, word in found.items() if word in VERDICTS}


def precision(labels: Mapping[str, Mapping[str, Any]], verdict: str) -> tuple[int, int]:
    """(right, labelled): the labelled judgements that said `verdict`, and those the user agreed
    with."""
    said = [x for x in labels.values() if x.get("judge") == verdict]
    return sum(x.get("label") == verdict for x in said), len(said)


def trusted(labels: Mapping[str, Mapping[str, Any]]) -> bool:
    """The judge may mute: at least MIN_LABELS of its `not_relevant` answers were labelled and
    MIN_PRECISION of them were right."""
    right, total = precision(labels, NOT_RELEVANT)
    return total >= MIN_LABELS and right / total >= MIN_PRECISION


def precision_line(labels: Mapping[str, Mapping[str, Any]]) -> str:
    parts = []
    for verdict in VERDICTS:
        right, total = precision(labels, verdict)
        share = f" ({right / total:.2f})" if total else ""
        parts.append(f"{verdict} {right} of {total}{share}")
    return (
        f"judge precision over {len(labels)} labels: {', '.join(parts)}; muting needs "
        f"{MIN_PRECISION} on at least {MIN_LABELS} labelled {NOT_RELEVANT} answers"
    )


def narrower(triggers: Sequence[str], loud: str) -> str:
    """The trigger line proposed for a rule topic that fires in the wrong places."""
    rest = [t for t in triggers if t != loud]
    if loud and rest:
        return f"triggers: {', '.join(rest)} (without `{loud}`, its most frequent trigger)"
    return f"a more specific trigger than `{loud or ', '.join(triggers)}`"
