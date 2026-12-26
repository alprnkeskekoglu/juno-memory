"""The checkouts a Bash command worked in and the ticket of each one's branch (#118)."""

import os
import re
import time

from juno import config
from juno.adapters import fs, git, repos
from juno.core import shellfiles, shellgit, shellstate, shellwork

# The longest a foreground Bash call may run: an older reflog entry is not from this command.
SWITCH_SECONDS = 600
REFLOG_BYTES = 16 * 1024
MOVED_RE = re.compile(r"> (\d+) [+-]\d{4}\tcheckout: moving from (\S+) to (\S+)$")
MAX_PLACES = 40
PLAIN = ("-c", "core.quotePath=false")
Rows = list[list[str | None]]


def work_rows(cfg: config.Config, command: str, cwd: str) -> dict[str, Rows]:
    """`commits`: [repo, ticket] of each checkout the command commits or pushes in; `changes`: of
    each one it changes files in. Empty lists are left out."""
    places: list[tuple[shellstate.Event, tuple[str, str] | None]] = [
        (event, place(cfg, event)) for event in found_events(cfg, command, cwd)[:MAX_PLACES]
    ]
    work = kept_files([(e, h[1]) for e, h in places if h and e.kind == shellwork.WRITE])
    rows: dict[str, Rows] = {}
    for i, (event, hit) in enumerate(places):
        if event.kind == shellwork.SWITCH or hit is None:
            continue
        if event.kind == shellwork.WRITE and event not in work:
            continue
        later = [
            e.target for e, h in places[i + 1 :] if e.kind == shellwork.SWITCH and h and h == hit
        ]
        if event.target and event.target != repos.current_branch(hit[1]):  # another branch
            ticket = repos.tickets_from(cfg).branch_ticket(event.target)
        else:
            ticket = ticket_before(cfg, hit[1], later)
        row: list[str | None] = [hit[0], ticket]
        found = rows.setdefault("commits" if event.kind == shellwork.COMMIT else "changes", [])
        if row not in found:
            found.append(row)
    return rows


def found_events(cfg: config.Config, command: str, cwd: str) -> list[shellstate.Event]:
    """What the command did. A hook after the command may name the folder it began in or the one it
    ended in: when the two readings differ, only what both of them say is left."""
    home = cfg.env.get("HOME") or os.path.expanduser("~")
    found = shellwork.events(command, cwd, home)
    if not found:
        return []
    before = shellwork.start_before(command, cwd, home, os.path.realpath)
    if before is None or before[0] == cwd:
        return found
    other = {spot(cfg, event) for event in shellwork.trace(command, before[0], home)[0]}
    return [event for event in found if spot(cfg, event) in other]


def spot(cfg: config.Config, event: shellstate.Event) -> tuple[object, ...]:
    """What was done in which checkout, whatever the folder inside it."""
    return event.kind, event.target, event.how, place(cfg, event) or event.path


def place(cfg: config.Config, event: shellstate.Event) -> tuple[str, str] | None:
    if event.kind != shellwork.WRITE and not os.path.isdir(event.path):
        return None  # `cd nowhere; git commit` ran somewhere else
    return repos.detect_repo(cfg, event.path)


def kept_files(writes: list[tuple[shellstate.Event, str]]) -> set[shellstate.Event]:
    """The changes that belong to the work on the branch of their checkout: a file git tracks or,
    when the command itself wrote its text, one git would add. A log, a cache or a build folder
    does not. Git is asked only for a command that changes files, at most twice a checkout."""
    kept: set[shellstate.Event] = set()
    asked: dict[tuple[str, bool], list[tuple[str, shellstate.Event]]] = {}
    for event, worktree in writes:
        if event.how == shellfiles.GIT:
            kept.add(event)
            continue
        root = os.path.realpath(worktree)
        into = event.files if os.path.isdir(event.path) else ()
        for path in [os.path.join(event.path, name) for name in into] or [event.path]:
            name = os.path.relpath(real_parent(path), root)
            if name.split(os.sep)[0] not in (".git", ".."):
                output = event.how == shellfiles.OUTPUT
                asked.setdefault((root, output), []).append((name, event))
    for (root, output), files in asked.items():
        names = list(dict.fromkeys(name for name, _ in files))
        if output:
            found = git.run([*PLAIN, "--literal-pathspecs", "ls-files", "--", *names], root)
            lines = (found or "").splitlines()
            folders = {f"{line}/"[: n + 1] for line in lines for n in slashes(line)}
            hits = {n for n in names if (n == "." and lines) or f"{n}/" in folders}
        else:
            done = git.result([*PLAIN, "check-ignore", "--", *names], root, git.GIT_TIMEOUT)
            ignored = set(done.stdout.splitlines()) if done else set()
            hits = set(names) - ignored if done and done.returncode in (0, 1) else set()
        kept |= {event for name, event in files if name in hits}
    return kept


def slashes(line: str) -> list[int]:
    return [i for i, c in enumerate(f"{line}/") if c == "/"]


def real_parent(path: str) -> str:
    """The path as git knows it: real folders, but a link itself stays the file that is named."""
    folder, name = os.path.split(path)
    return os.path.join(os.path.realpath(folder), name)


def ticket_before(cfg: config.Config, worktree: str, later: list[str]) -> str | None:
    """The ticket of the branch the work was done on. The hook runs after the whole command, so
    after `git commit && git checkout main` the branch is read from the reflog; when that does
    not tell, the work has no ticket rather than the one of the branch switched to."""
    if shellgit.UNKNOWN in later:
        return None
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
