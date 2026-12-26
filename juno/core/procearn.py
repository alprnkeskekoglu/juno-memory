"""What a procedure's last clean run is still worth after its text was edited (#72).

`last_ok` lives outside the window of ten runs, so noise never pushes it out. It keeps the text's
sha, a hash of its steps and its command skeleton: per step the commands as `procmatch.skeleton`
names them (script folder and shape, never an argument), each hashed, since the state file holds
no command text. One hash per command, not one of the whole, tells one changed step from two.
The current text is compared with it:
- the same steps, or the same commands in order (wording, arguments, a pitfall, `when`, triggers,
  `asks`): still earned;
- one step changed, added or removed: `provisional`, until a clean run earns it or a failed one
  breaks it;
- more than one, or nothing to compare: it must be earned again.

A step without a command is told apart only by the files it names (their hash): rewording,
adding or dropping plain prose changes no command, and no run could judge it either.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple

from juno.core import procmatch, procrun, skillfmt

Entry = dict[str, Any]  # t, sid, sha, src, steps, skeleton, bad, was
Unit = list[procmatch.Step]

EARNED = "earned"
PROVISIONAL = "provisional"
BROKEN = "broken"  # the provisional text failed

FILE_RE = re.compile(r"[\w.~<>-]*/[\w./<>-]*\w|\b[\w-]{2,}\.[A-Za-z]\w{0,5}\b")
NOT_PATHS = frozenset({"and/or", "either/or", "yes/no", "on/off", "his/her"})
BAD_KEEP = 10


class Change(NamedTuple):
    size: int  # steps changed, added or removed
    step: int = 0  # the number of the one changed or added step, 0 when a step was removed


class Standing(NamedTuple):
    level: str = ""  # EARNED, PROVISIONAL, BROKEN or "" (never earned, or not by this text)
    step: int = 0


def steps_sha(steps: Sequence[str]) -> str:
    return skillfmt.sha("\n".join(" ".join(s.split()) for s in steps))[:16]


def mark(text: str) -> str:
    return skillfmt.sha(text)[:12] if text else ""


def unit(step: str) -> Unit:
    """What one step runs, or the files a step without a command names."""
    found = procmatch.step_command(step)
    if found:
        return [(mark(folder), mark(shape)) for folder, shape in found]
    files = {f.casefold() for f in FILE_RE.findall(step)} - NOT_PATHS
    return [("", mark("files " + " ".join(sorted(files))))] if files else []


def skeleton(steps: Sequence[str]) -> list[Unit]:
    return [unit(s) for s in steps]


def entry(row: Mapping[str, Any], steps: Sequence[str] | None = None) -> Entry:
    """`last_ok` of a clean run; without `steps` (the old text is gone) nothing compares to it."""
    out: Entry = {k: row[k] for k in ("t", "sid", "sha", "src") if k in row}
    if steps is not None:
        out["steps"] = steps_sha(steps)
        out["skeleton"] = [[list(s) for s in u] for u in skeleton(steps)]
    return out


def newest_ok(runs: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    return next((r for r in reversed(runs) if r.get("outcome") == "ok" and r.get("sha")), None)


def stored(last: Mapping[str, Any]) -> list[Unit]:
    """The skeleton as read from JSON; [] when it is missing or broken."""
    raw = last.get("skeleton")
    if not isinstance(raw, list):
        return []
    try:
        return [[(str(folder), str(shape)) for folder, shape in u] for u in raw]
    except TypeError, ValueError:
        return []


def edits[T](old: Sequence[T], new: Sequence[T], same: Callable[[T, T], bool]) -> list[int]:
    """The shortest edit from `old` to `new`: the index in `new` of each changed or added item,
    -1 per removed one."""
    rows, cols = len(old) + 1, len(new) + 1
    cost = [[max(i, j) if not i or not j else 0 for j in range(cols)] for i in range(rows)]
    for i in range(1, rows):
        for j in range(1, cols):
            swap = cost[i - 1][j - 1] + (not same(old[i - 1], new[j - 1]))
            cost[i][j] = min(swap, cost[i - 1][j] + 1, cost[i][j - 1] + 1)
    out: list[int] = []
    i, j = rows - 1, cols - 1
    while i or j:
        kept = i and j and same(old[i - 1], new[j - 1])
        if i and j and cost[i][j] == cost[i - 1][j - 1] + (not kept):
            out += [] if kept else [j - 1]
            i, j = i - 1, j - 1
        elif j and cost[i][j] == cost[i][j - 1] + 1:
            out.append(j - 1)
            j -= 1
        else:
            out.append(-1)
            i -= 1
    return out


def same_unit(a: Unit, b: Unit) -> bool:
    return len(a) == len(b) and all(map(procmatch.same_step, a, b, strict=True))


def compare(last: Mapping[str, Any], steps: Sequence[str]) -> Change | None:
    """How far `steps` are from the last clean run's; None when that cannot be told."""
    if last.get("steps") == steps_sha(steps):
        return Change(0)
    old = [u for u in stored(last) if u]
    if not old:
        return None
    new = [(n, u) for n, u in enumerate(skeleton(steps), 1) if u]
    by_step = edits(old, [u for _, u in new], same_unit)
    # One step split in two, or two joined, runs the same commands: count those as well.
    flat = [(n, s) for n, u in new for s in u]
    by_command = edits([s for u in old for s in u], [s for _, s in flat], procmatch.same_step)
    if len(by_command) < len(by_step):
        found, numbers = by_command, [n for n, _ in flat]
    else:
        found, numbers = by_step, [n for n, _ in new]
    if not found:
        return Change(0)
    return Change(len(found), numbers[found[0]] if len(found) == 1 and found[0] >= 0 else 0)


def standing(
    runs: Sequence[Mapping[str, Any]],
    last: Mapping[str, Any] | None,
    sha: str,
    steps: Sequence[str],
) -> Standing:
    """What the current text (`sha`, `steps`) is worth."""
    if procrun.earned(runs, sha):
        return Standing(EARNED)
    if not last:
        return Standing()
    if last.get("sha") == sha:
        return Standing(EARNED)
    change = compare(last, steps)
    if change is None or change.size > 1:
        return Standing()
    if change.size == 0:
        return Standing(EARNED)
    failed = any(r.get("outcome") == "failed" and r.get("sha") == sha for r in runs)
    if failed or steps_sha(steps) in (last.get("bad") or ()):
        return Standing(BROKEN, change.step)
    return Standing(PROVISIONAL, change.step)


def settle(
    last: Entry | None, row: Mapping[str, Any], sha: str, steps: Sequence[str]
) -> Entry | None:
    """`last_ok` after one judged run of the current text. A clean run replaces it. When a later
    card of the same segment takes that clean run back, the one before it counts again. A failed
    run of a provisional text is remembered with its steps, so an edit of the prose around them
    does not bring the skill back."""
    if row.get("sha") != sha:
        return last  # an older text's verdict was kept: nothing new about this one
    if row.get("outcome") == "ok":
        before = last.get("was") if last and last.get("sid") == row.get("sid") else last
        was = {k: v for k, v in (before or {}).items() if k != "was"}
        return entry(row, steps) | ({"was": was} if was else {})
    if last and last.get("sid") == row.get("sid") and row.get("outcome") != "unused":
        last = last.get("was")
    if last and row.get("outcome") != "unused" and procrun.lapsed(last, [row]):
        return None  # nobody knows who led that old run, and this one says something else
    if last and row.get("outcome") == "failed":
        change = compare(last, steps)
        if change is not None and change.size == 1:
            bad = [b for b in last.get("bad") or () if b != steps_sha(steps)]
            return {**last, "bad": [*bad, steps_sha(steps)][-BAD_KEEP:]}
    return last


def renamed(sha: str, steps: Sequence[str], gone: Mapping[str, Mapping[str, Any]]) -> str | None:
    """The slug this procedure had before: the one `gone` entry with the same text or steps."""
    mine = steps_sha(steps)
    found = [s for s, e in gone.items() if e.get("sha") == sha or e.get("steps") == mine]
    return found[0] if len(found) == 1 else None
