"""Doctor check: handoff files left with no card after their cards moved to the right file."""

from collections.abc import Mapping

Check = tuple[str, str, str]


def empty_handoff(text: str) -> bool:
    """A handoff file with nothing but its `# Handoffs · <name>` title (its cards moved away)."""
    return all(line.startswith("# ") for line in text.splitlines() if line.strip())


def empty_handoff_checks(texts: Mapping[str, str]) -> list[Check]:
    empty = sorted(n for n, text in texts.items() if empty_handoff(text))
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
