"""What marks a link as engine-written: its reason is one the engine adds on its own."""

import re
from collections import Counter

PROFILE_REASON = "repo profile"
TICKET_REASON = "ticket file"
SOURCE_REASON = "source handoff"
ENGINE_REASONS = frozenset({PROFILE_REASON, TICKET_REASON, SOURCE_REASON})
ENTRY_RE = re.compile(r"\[\[([^\[\]\n]+)\]\](?:[ \t]*\(([^()\n]*)\))?")


def engine_entries(text: str) -> Counter[str]:
    """Raw targets of the `[[x]] (reason)` entries on the final Links line whose reason is an
    engine one, counted per occurrence."""
    lines = text.rstrip("\n").split("\n")
    found: Counter[str] = Counter()
    if lines and lines[-1].startswith("Links:"):
        for match in ENTRY_RE.finditer(lines[-1]):
            if (match.group(2) or "").strip() in ENGINE_REASONS:
                found[match.group(1)] += 1
    return found
