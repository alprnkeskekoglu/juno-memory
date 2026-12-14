"""The shape of a trigger: a plain word says little alone (#36, #73)."""


def plain(trigger: str) -> bool:
    """A single word of letters: generic by shape. A flag, path, dotted, hyphenated, underscored
    or digit term, and any phrase of two words or more, is specific enough alone."""
    return trigger.isalpha()


def weak(found: list[str]) -> bool:
    """One plain word matched: the fire says little about what the session is doing."""
    return len(found) == 1 and plain(found[0])


def path_proof(procedure: bool, found: list[str]) -> list[str]:
    """The matched triggers whose whole-path-segment match skips the relevance judge: all of
    them, but for a procedure only those that are not a plain word."""
    return [t for t in found if not plain(t)] if procedure else found


def plain_only_problem(triggers: list[str]) -> str | None:
    """A procedure whose triggers are all plain words fires on any session that says one."""
    if not triggers or not all(plain(t) for t in triggers):
        return None
    return (
        "triggers are all plain words (" + ", ".join(triggers) + "); add at least one specific "
        "trigger: a script or command name, a path, a hyphenated name or a phrase of two words"
    )
