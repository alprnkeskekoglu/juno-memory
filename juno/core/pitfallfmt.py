"""The one place that reads and writes a pitfalls.md line.

    - text · triggers: a, b · guard: <regex> · error: <regex> · evidence; segment 1234abcd · date

`guard:` (#119) and `error:` (#126) are optional and come in that order, right after the triggers.
Every writer goes through `render`, so a merge or a narrowed trigger never drops them. A pattern
holds no `·`, which separates the fields."""

from typing import NamedTuple

SEP = " · "
TRIGGERS = "triggers:"
GUARD = "guard:"
ERROR = "error:"
NO_TRIGGERS = "-"


class Fields(NamedTuple):
    text: str
    triggers: str  # as written: comma-separated, or `-` for none
    evidence: str
    date: str
    guard: str = ""
    error: str = ""


def parse(line: str) -> Fields | None:
    """The fields of a `- ` line, or None when it is not a pitfall line. Nothing is validated
    beyond the shape: the caller judges the triggers and the patterns."""
    if not line.startswith("- "):
        return None
    parts = line[2:].rstrip().split(SEP)
    if len(parts) < 4 or not parts[0].strip() or not parts[1].startswith(TRIGGERS):
        return None
    middle = parts[2:-2]
    patterns = {GUARD: "", ERROR: ""}
    order = [GUARD, ERROR]
    for part in middle:
        while order and not part.startswith(order[0]):
            order.pop(0)
        if not order:
            return None  # an unknown field, or one out of order or given twice
        key = order.pop(0)
        patterns[key] = part[len(key) :].strip()
        if not patterns[key]:
            return None
    return Fields(
        parts[0].strip(),
        parts[1][len(TRIGGERS) :].strip(),
        parts[-2].strip(),
        parts[-1].strip(),
        patterns[GUARD],
        patterns[ERROR],
    )


def render(fields: Fields) -> str:
    parts = [f"- {fields.text}", f"{TRIGGERS} {fields.triggers or NO_TRIGGERS}"]
    if fields.guard:
        parts.append(f"{GUARD} {fields.guard}")
    if fields.error:
        parts.append(f"{ERROR} {fields.error}")
    return SEP.join([*parts, fields.evidence, fields.date])
