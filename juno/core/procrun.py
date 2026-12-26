"""Did a procedure that fired or was invoked this segment work, and what fixed it if not.

A run is judged on the segment's Bash commands that can run a step (not look-around commands,
not Juno's own verbs), with the grounding a new procedure gets (`procverify`):
- `failed`: the last run of a step or check that ran failed;
- `ok`: the steps that ran meet the write bar and none failed;
- `unused`: too few ran (it fired, nobody followed it);
- `irrelevant`: it fired on one plain word and nothing of it ran: the session was about
  something else, so the run says nothing about the procedure (#73). Like `unused` it neither
  earns nor counts for review, and it is the first row dropped and never a sign of use;
- `repaired`: a step broke and a different command fixed it, so the text is wrong; the run
  neither earns nor counts for review, and the card run is told the fix;
- `led`: another skill ran the steps (`core/proccredit.py`, #130). It neither earns nor counts
  as use, and the row names the skill.
A run counts once per segment; a later card of the segment never turns ok or failed into unused.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from juno.core import cmdseq, procfmt, procverify

Command = tuple[str, bool]
Run = tuple[str, str, bool]  # (as typed, collapsed text, failed)
STEP_RE = re.compile(r"^\d+\.\s+(.+)$", re.M)
STEPS_RE = re.compile(r"^##\s+Steps\s*$(.*?)(?=^##\s|\Z)", re.M | re.S | re.I)
JUDGED = ("ok", "failed")
IRRELEVANT = "irrelevant"
LED = "led"
NOISE = (IRRELEVANT, "unused", LED)  # what a full window drops first, in this order
NO_USE = (IRRELEVANT, LED)  # rows that are no sign of use for the curator
KEEP = 10
FIXED = "fixed"  # in a clean row: hashes of the steps that ran exactly as written (#133)


def steps_of(body: str) -> list[str]:
    """The numbered steps, under `## Steps` or in a legacy file's bare list."""
    found = STEPS_RE.search(body)
    return STEP_RE.findall(found.group(1) if found else body)


def ran(commands: Sequence[Run]) -> list[Run]:
    """Commands that can run a step: not look-around (`cat`, `grep`), not Juno's own verbs,
    which quote the steps they write."""
    return [
        (raw, text, failed)
        for raw, text, failed in commands
        if cmdseq.counts(raw) and not cmdseq.shape(raw).startswith("juno")
    ]


CODE_RE = re.compile(r"`([^`]+)`")


def wanted(step: str) -> set[str]:
    return {s for s in (cmdseq.shape(code) for code in CODE_RE.findall(step)) if s}


def step_parts(step: str, raw: str) -> set[str]:
    """The parts of `raw` that run `step`, as typed (the whole command for a plain step)."""
    shapes = wanted(step)
    if not shapes:
        return {" ".join(raw.split())}
    return {" ".join(t) for t in cmdseq.parts(raw) if cmdseq.forms(t) & shapes}


def runs_step(step: str, raw: str, text: str) -> bool:
    """A step naming a command in backticks is run only by a command of that shape; a plain
    step falls back to the token match new procedures are grounded with."""
    shapes = wanted(step)
    if shapes:
        return bool(shapes & cmdseq.shapes(raw))
    return procverify.matches(step, text)


def last_run(step: str, commands: Sequence[Run]) -> Command | None:
    for raw, text, failed in reversed(commands):
        if runs_step(step, raw, text):
            return text, failed
    return None


def followed(
    steps: Sequence[str], commands: Sequence[Run], min_grounded: int = 2, share: float = 0.5
) -> bool:
    """The steps that ran meet the same bar as a new procedure."""
    counted = ran(commands)
    hit = sum(1 for s in steps if last_run(s, counted))
    return bool(hit) and hit >= min(min_grounded, len(steps)) and hit >= share * len(steps)


def outcome(
    steps: Sequence[str],
    checks: Sequence[str],
    commands: Sequence[Run],
    min_grounded: int = 2,
    share: float = 0.5,
) -> str:
    """`failed` when a step or check that ran last failed; `ok` when the steps that ran meet the
    same bar as a new procedure; else `unused`."""
    counted = ran(commands)
    runs = [r for r in (last_run(s, counted) for s in [*steps, *checks]) if r]
    if any(failed for _, failed in runs):
        return "failed"
    return "ok" if followed(steps, commands, min_grounded, share) else "unused"


def touched(steps: Sequence[str], checks: Sequence[str], commands: Sequence[Run]) -> bool:
    """Any step or check of the procedure ran this segment."""
    counted = ran(commands)
    return any(last_run(s, counted) for s in [*steps, *checks])


def repairs(steps: Sequence[str], commands: Sequence[Run]) -> list[tuple[int, str, str]]:
    """(step number, failed command, the different command that fixed it) per broken step.
    The fix must run the step too, with the step's own part changed: the same part rerun after
    an edit means the code was fixed, not the procedure."""
    pairs = cmdseq.fix_pairs([(raw, failed) for raw, _, failed in commands])
    out: list[tuple[int, str, str]] = []
    for number, step in enumerate(steps, 1):
        for failed, fixed in pairs:
            broke, cure = commands[failed], commands[fixed]
            if not (runs_step(step, *broke[:2]) and runs_step(step, *cure[:2])):
                continue
            if not step_parts(step, broke[0]) & step_parts(step, cure[0]):
                out.append((number, broke[1], cure[1]))
                break
    return out


def joined(runs: Sequence[dict[str, Any]], row: dict[str, Any]) -> dict[str, Any]:
    """This segment's one row: what an earlier card of it found stays when `row` says less."""
    old = next((r for r in runs if r.get("sid") == row["sid"]), None)
    if old and (
        (old.get("outcome") in JUDGED and row["outcome"] in ("unused", LED))
        or (old.get("outcome") == LED and row["outcome"] == "unused")
        or row["outcome"] == IRRELEVANT
    ):
        return {**old, **({"t": row["t"]} if "t" in row else {})}
    if old and old.get("outcome") == row["outcome"] == "ok" and old.get("sha") == row.get("sha"):
        # Never both: each card's steps agree on the arguments, two cards' steps may not (#133).
        marks = max(old.get(FIXED) or [], row.get(FIXED) or [], key=len)
        return {**row, FIXED: marks} if marks else row
    return row


def merge(runs: list[dict[str, Any]], row: dict[str, Any]) -> list[dict[str, Any]]:
    """Add or replace this segment's run, newest last, at most KEEP. Past KEEP the oldest
    `irrelevant` row goes first, then the oldest `unused` and `led` one (even the new one), then
    the oldest of the rest: a trigger nobody followed never pushes out a run that says something
    (#72). What a dropped row says is not lost: a clean run it lapses is marked, and `led` runs
    are kept apart (`procrunio.led_rows`)."""
    row = joined(runs, row)
    before = [r for r in runs if r.get("sid") != row["sid"]]
    out = [*({**r, "lapsed": True} if lapses(r, row) else r for r in before), row]
    while len(out) > KEEP:
        spots = [i for kind in NOISE for i, r in enumerate(out) if r.get("outcome") == kind]
        del out[spots[0] if spots else 0]
    return out


def review(runs: Sequence[Mapping[str, Any]], fails: int = 2, sha: str | None = None) -> bool:
    """The last `fails` judged runs all failed on the same text: nobody patched it between.
    With `sha`, only runs of that (the current) text count: a patch clears the review."""
    mine = [r for r in runs if sha is None or r.get("sha") == sha]
    judged = [r for r in mine if r.get("outcome") in JUDGED][-fails:]
    if len(judged) < fails or any(r["outcome"] != "failed" for r in judged):
        return False
    return len({r.get("sha") for r in judged}) == 1


def earned(runs: Sequence[Mapping[str, Any]], sha: str) -> bool:
    """A clean run of the current text in the window. `procearn.standing` has the whole answer:
    what the last clean run is worth after an edit, or once the window has dropped it."""
    return any(
        r.get("outcome") == "ok" and r.get("sha") == sha and not lapsed(r, runs[i + 1 :])
        for i, r in enumerate(runs)
    )


def lapsed(ok: Mapping[str, Any], later: Sequence[Mapping[str, Any]]) -> bool:
    """A clean run from before runs named their source (`src`, #130) counts until the next run
    that has one and says something: who led the old one is unknown."""
    return "src" not in ok and (ok.get("lapsed") is True or any(speaks(r) for r in later))


def speaks(row: Mapping[str, Any]) -> bool:
    return "src" in row and row.get("outcome") in (*JUDGED, LED)


def lapses(old: Mapping[str, Any], row: Mapping[str, Any]) -> bool:
    return old.get("outcome") == "ok" and "src" not in old and speaks(row)


def checks_of(body: str) -> list[str]:
    return procfmt.section(body, "Verification")
