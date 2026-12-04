"""Doctor check: handoff files left with no card after their cards moved to the right file.

A file another note links to stays: removing it would break that link (`[[name]]` resolves to it).
"""

import re
from collections.abc import Iterable, Mapping

Check = tuple[str, str, str]
LINK_RE = re.compile(r"\[\[([^\[\]\n|#]+)")


def empty_handoff(text: str) -> bool:
    """A handoff file with nothing but its `# Handoffs · <name>` title (its cards moved away)."""
    return all(line.startswith("# ") for line in text.splitlines() if line.strip())


def link_targets(texts: Iterable[str]) -> set[str]:
    """Every `[[target]]` in the texts, casefolded, without `.md`, alias or anchor."""
    found: set[str] = set()
    for text in texts:
        for match in LINK_RE.finditer(text):
            found.add(match.group(1).strip().casefold().removesuffix(".md"))
    return found


def removable(handoffs: Mapping[str, str], linked: set[str]) -> list[str]:
    """Names (`x.md`) of empty handoff files that no link points at."""
    out = []
    for name, text in sorted(handoffs.items()):
        stem = name.removesuffix(".md").casefold()
        if empty_handoff(text) and stem not in linked and f"handoffs/{stem}" not in linked:
            out.append(name)
    return out


def empty_handoff_checks(handoffs: Mapping[str, str], linked: set[str]) -> list[Check]:
    empty = removable(handoffs, linked)
    if not empty:
        return []
    shown = ", ".join(empty[:5]) + (f", and {len(empty) - 5} more" if len(empty) > 5 else "")
    return [
        (
            "WARN",
            "handoffs",
            f"{len(empty)} handoff files hold no card ({shown}); run juno migrate --cards",
        )
    ]
