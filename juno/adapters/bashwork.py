"""The checkouts a Bash command worked in and the ticket of each one's branch (#118)."""

import os
import re
import time

from juno import config
from juno.adapters import fs, repos
from juno.core import shellwork

# The longest a foreground Bash call may run: an older reflog entry is not from this command.
SWITCH_SECONDS = 600
REFLOG_BYTES = 16 * 1024
MOVED_RE = re.compile(r"> (\d+) [+-]\d{4}\tcheckout: moving from (\S+) to (\S+)$")
MAX_PLACES = 40
Rows = list[list[str | None]]


def work_rows(cfg: config.Config, command: str, cwd: str) -> dict[str, Rows]:
    """`commits`: [repo, ticket] of each checkout the command commits or pushes in; `changes`: of
    each one it changes files in. Empty lists are left out."""
    home = cfg.env.get("HOME") or os.path.expanduser("~")
    places: list[tuple[shellwork.Event, tuple[str, str] | None]] = [
        (event, repos.detect_repo(cfg, event.path))
        for event in shellwork.events(command, cwd, home)[:MAX_PLACES]
    ]
    rows: dict[str, Rows] = {}
    for i, (event, hit) in enumerate(places):
        if event.kind == shellwork.SWITCH or hit is None:
            continue
        later = [
            e.target for e, h in places[i + 1 :] if e.kind == shellwork.SWITCH and h and h == hit
        ]
        row: list[str | None] = [hit[0], ticket_before(cfg, hit[1], later)]
        found = rows.setdefault("commits" if event.kind == shellwork.COMMIT else "changes", [])
        if row not in found:
            found.append(row)
    return rows


def ticket_before(cfg: config.Config, worktree: str, later: list[str]) -> str | None:
    """The ticket of the branch the work was done on. The hook runs after the whole command, so
    after `git commit && git checkout main` the branch is read from the reflog; when that does
    not tell, the work has no ticket rather than the one of the branch switched to."""
    before = branch_before(worktree, later) if later else ""
    if later and not before and repos.current_branch(worktree) == later[-1]:
        return None
    return repos.repo_ticket(cfg, worktree, before or None)


def branch_before(worktree: str, targets: list[str]) -> str:
    """The branch HEAD left at the first of the command's switches; empty when none of them took
    place (a refused checkout leaves no entry, so the branch is still the one of the work)."""
    dirs = repos.git_dirs(worktree)
    raw = fs.read_bytes(os.path.join(dirs[0], "logs", "HEAD")) if dirs else None
    lines = (raw or b"")[-REFLOG_BYTES:].decode("utf-8", "replace").splitlines()
    moves = [m.groups() for line in reversed(lines) if (m := MOVED_RE.search(line))]
    left, oldest = "", time.time() - SWITCH_SECONDS
    for target in reversed(targets):
        if not moves or int(moves[0][0]) < oldest or target not in ("-", moves[0][2]):
            continue
        left = moves.pop(0)[1]
    return left
