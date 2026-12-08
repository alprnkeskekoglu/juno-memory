"""Whether a proposed procedure is grounded in what the segment actually ran.

The old rule asked every step to be anchored in the clipped digest, so one plain step ("run the
tests") dropped the whole procedure and the vault learned none. A step is grounded when it names
a command, path or token the segment's Bash calls ran (the full event list, not the digest), or
when it is anchored in the digest. A procedure needs `min_grounded` grounded steps and at least
`share` of its steps grounded; plain steps between them are kept. Research on self-written agent
skills says saving a flow that did not work hurts, so a procedure whose grounded step's last run
failed is dropped as well.
"""

import re
from collections.abc import Sequence

from juno.core.textchecks import ANCHOR_RE, anchored

Command = tuple[str, bool]  # (command text, failed)


def tokens(step: str) -> list[str]:
    """Tokens specific enough to tie a step to a command: a digit or one of `/ . _ -`."""
    return [t.casefold() for t in ANCHOR_RE.findall(step) if re.search(r"[\d/._-]", t)]


def matches(step: str, command: str) -> bool:
    cmd = " ".join(command.split()).casefold()
    if not cmd:
        return False
    flat = " ".join(step.split()).casefold()
    return cmd in flat or any(t in cmd for t in tokens(step))


def last_run(step: str, commands: Sequence[Command]) -> Command | None:
    for command in reversed(commands):
        if matches(step, command[0]):
            return command
    return None


def grounded(step: str, commands: Sequence[Command], digest: str) -> bool:
    return last_run(step, commands) is not None or anchored(step, digest)


def verdict(
    steps: Sequence[str],
    commands: Sequence[Command],
    digest: str,
    min_grounded: int = 2,
    share: float = 0.5,
) -> str | None:
    """None when the procedure may be written, else the drop reason: `unanchored` (too few
    grounded steps) or `failed` (the last run of a grounded step failed)."""
    hits = [s for s in steps if grounded(s, commands, digest)]
    if len(hits) < min(min_grounded, len(steps)) or len(hits) < share * len(steps):
        return "unanchored"
    for step in hits:
        run = last_run(step, commands)
        if run is not None and run[1]:
            return "failed"
    return None


def first_ungrounded(steps: Sequence[str], commands: Sequence[Command], digest: str) -> str:
    return next((s for s in steps if not grounded(s, commands, digest)), "")
