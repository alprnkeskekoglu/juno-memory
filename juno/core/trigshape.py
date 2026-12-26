"""The shape of a trigger: a plain word says little alone (#36, #73, #80)."""

import re

PROCEDURE_PREFIX = "procedure-"
KNOWLEDGE_PREFIX = "knowledge-"
_patterns: dict[str, re.Pattern[str]] = {}


def pattern(trigger: str) -> re.Pattern[str]:
    compiled = _patterns.get(trigger)
    if compiled is None:
        left = r"(?<![^\W_])" if trigger[0].isalnum() else ""
        right = r"(?![^\W_])" if trigger[-1].isalnum() else ""
        compiled = _patterns[trigger] = re.compile(left + re.escape(trigger) + right)
    return compiled


def plain(trigger: str) -> bool:
    """A single word of letters: generic by shape. A flag, path, dotted, hyphenated, underscored
    or digit term, and any phrase of two words or more, is specific enough alone."""
    return trigger.isalpha()


def generic(trigger: str) -> bool:
    """Plain, or as generic in meaning: a bare directory (`prompts/`) or a hyphenated name of
    letters only (`disk-cleanup`). The relevance gate holds a knowledge item to this (#80); a
    file name with an extension, a path of two segments, a flag, a dotted or digit term and a
    phrase stay specific. Only the gate uses it: a hyphenated name is still the specific trigger
    a procedure should carry."""
    core = trigger.strip("/")
    return bool(core) and "/" not in core and all(p.isalpha() for p in core.split("-"))


def vague(name: str, trigger: str) -> bool:
    """Too generic to fire `name` (a topic, knowledge or procedure entry) without the judge."""
    return generic(trigger) if name.startswith(KNOWLEDGE_PREFIX) else plain(trigger)


def weak(found: list[str]) -> bool:
    """One plain word matched: the fire says little about what the session is doing."""
    return len(found) == 1 and plain(found[0])


def path_proof(name: str, found: list[str]) -> list[str]:
    """The matched triggers whose whole-path-segment match skips the relevance judge: all of a
    topic rule's, but a procedure's or knowledge item's only when not `vague` (a directory named
    `worktrees` says nothing about worktrees)."""
    if name.startswith((PROCEDURE_PREFIX, KNOWLEDGE_PREFIX)):
        return [t for t in found if not vague(name, t)]
    return found


def plain_only_problem(triggers: list[str]) -> str | None:
    """A procedure whose triggers are all plain words fires on any session that says one."""
    if not triggers or not all(plain(t) for t in triggers):
        return None
    return (
        "triggers are all plain words (" + ", ".join(triggers) + "); add at least one specific "
        "trigger: a script or command name, a path, a hyphenated name or a phrase of two words"
    )
