"""Doctor check: global rules that name one repo or one topic and could load only there.

Every session carries core.md and the global rules, so a rule that belongs to one repo or topic
costs room in every session; repo and topic rule files load only where they apply. A global rule
whose text names exactly one known repo, or the trigger words of exactly one topic rule file, is
listed with the `juno rule move` that scopes it. The check only lists: moving a rule takes the
user's own words, so nothing is moved for them.
"""

import re
from collections.abc import Iterable, Mapping

from juno.core.vaultfmt import rule_entries

Check = tuple[str, str, str]
SHOWN = 5
WORD_RE = re.compile(r"[\w-]+")
# A rule about Juno itself ("keep Juno notes short") is global even when a repo is named juno.
OWN_NAMES = frozenset({"juno"})


def _words(text: str) -> str:
    return " " + " ".join(WORD_RE.findall(text.lower())) + " "


def _names(words: str, name: str) -> bool:
    phrase = " ".join(WORD_RE.findall(name.lower()))
    return bool(phrase) and f" {phrase} " in words


def _topic_named(words: str, triggers: list[str]) -> bool:
    """Two different triggers, or one of several words: one plain word such as `deploy` also
    appears in rules that hold everywhere."""
    hits = [t for t in triggers if _names(words, t)]
    return len(hits) >= 2 or any(len(WORD_RE.findall(t)) > 1 for t in hits)


def scope_for(text: str, repos: Iterable[str], topics: Mapping[str, list[str]]) -> str | None:
    """`repo:<name>` or `topic:<slug>` when the rule names exactly one of them, else None."""
    words = _words(text)
    named = sorted({r for r in repos if r.lower() not in OWN_NAMES and _names(words, r)})
    if named:
        return f"repo:{named[0]}" if len(named) == 1 else None
    hits = sorted({slug for slug, triggers in topics.items() if _topic_named(words, triggers)})
    return f"topic:{hits[0]}" if len(hits) == 1 else None


def movable(
    global_text: str, repos: Iterable[str], topics: Mapping[str, list[str]]
) -> list[tuple[int, str, int]]:
    """(rule number as `juno rule list` counts it, target scope, rule length) per movable rule."""
    names = list(repos)
    out = []
    for number, entry in enumerate(rule_entries(global_text), 1):
        if entry.text and not entry.pinned:
            target = scope_for(entry.text, names, topics)
            if target:
                out.append((number, target, len(entry.text)))
    return out


def scope_checks(
    global_text: str, repos: Iterable[str], topics: Mapping[str, list[str]], tight: bool
) -> list[Check]:
    found = movable(global_text, repos, topics)
    if not found:
        return []
    chars = sum(size for _, _, size in found)
    shown = ", ".join(f"rule {n} -> {target}" for n, target, _ in found[:SHOWN])
    more = f", and {len(found) - SHOWN} more" if len(found) > SHOWN else ""
    plural = "s" if len(found) > 1 else ""
    return [
        (
            "WARN" if tight else "INFO",
            "rules scope",
            f"{len(found)} global rule{plural} ({chars} chars in every session) name only one "
            f"repo or topic: {shown}{more}; when you say so in your own words, scope one with "
            '`juno rule move --from global --to <scope> --quote "<your words>" <N>`',
        )
    ]
