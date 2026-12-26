"""Synthetic procedures for the dedup, archive and candidate tests: one seven-command review flow
written six times (`ARCHIVED`, `NEW_ONE`, `NEW_TWO`), in the score pattern issue #82 reports."""

import json
import os
import time
from collections.abc import Sequence

from juno import config
from juno.adapters import proccandio, procrunio
from juno.core import proccandidate, procfmt, procmatch, procrun
from juno.core.ledger import Segment

TOOL = "scripts/board.py"
# Titles and steps. N1 leaves the usage step out; N2 and copies 1-3 run all seven commands.
ARCHIVED = {
    "board-review-loop": [
        "Board review loop",
        f"Claim an item: `python3 {TOOL} claim --owner <name>`",
        "Load its material with `board.py fetch <item>`",
        "Note a verdict per criterion, then `board.py verdict <item>`",
        "Assemble the message body: `board.py compose <item>`",
        "Deliver it through `board.py send <item>`",
        "Print spend: `board.py usage <item>`",
        "Release the claim using `board.py close <item>`",
    ],
    "handle-board-item": [
        "Handle one board item end to end",
        f"Start by reserving work, `python3 {TOOL} claim --owner <me>`",
        "`board.py fetch <id>` downloads attachments",
        "Decide pass or fail and store that: `board.py verdict <id>`",
        "`board.py compose <id>` writes a draft comment",
        "After reading the draft, `board.py send <id>`",
        "Token totals come from `board.py usage <id>`",
        "Finish: `board.py close <id>`",
    ],
    "triage-round": [
        "Triage round",
        f"`python3 {TOOL} claim --owner <handle>` picks whatever is oldest",
        "`board.py fetch <key>` first, since judging needs context",
        "`board.py verdict <key>` keeps your judgement",
        "`board.py compose <key>` previews text",
        "`board.py send <key>` only once",
        "`board.py usage <key>` gives numbers for a summary",
        "`board.py close <key>` unlocks",
    ],
    "board-feedback-by-hand": [
        "Give board feedback by hand",
        "Open the board in the browser and sort by age",
        "Read the submission and its attachments in full",
        "Write the feedback in a comment, criterion by criterion",
        "Export the thread with `boardctl export <item>`",
        "Set the card to done",
    ],
}
NEW_ONE = [
    "Work through a queued submission",
    f"Take the next submission: `python3 {TOOL} claim --owner <user>`",
    "Get everything attached via `board.py fetch <submission>`",
    "Enter results: `board.py verdict <submission>`",
    "Generate outgoing text, `board.py compose <submission>`",
    "Publish: `board.py send <submission>`",
    "Free the slot: `board.py close <submission>`",
]
NEW_TWO = [
    "Submission pass with cost line",
    f"Grab work: `python3 {TOOL} claim --owner <agent>`",
    "Pull inputs, `board.py fetch <task>`",
    "Judge, then `board.py verdict <task>`",
    "Draft reply: `board.py compose <task>`",
    "Ship reply: `board.py send <task>`",
    "Report cost: `board.py usage <task>`",
    "Done? `board.py close <task>`",
]
COMMANDS = [
    f"python3 {TOOL} claim --owner sample",
    *(f"python3 {TOOL} {sub} 7" for sub in "fetch verdict compose send usage close".split()),
]


def text(
    lines: list[str],
    repos: list[str] | None = None,
    triggers: list[str] | None = None,
    when: str = "",
    **fields: str,
) -> str:
    """A procedure file from its title and steps; `fields` are extra front matter lines."""
    made = procfmt.procedure_text(
        lines[0], "2026-12-14", "abcd1234", lines[1:], triggers or [], repos or [],
        "session", "user", when,
    )  # fmt: skip
    head = "".join(f"{k}: {v}\n" for k, v in fields.items())
    return made.replace("---\n\n", f"{head}---\n\n", 1)


def item(slug: str, lines: list[str], **extra: object) -> dict[str, object]:
    """What the session-end model proposes for the flow."""
    return {"slug": slug, "title": lines[0], "steps": lines[1:], **extra}


def proc(lines: list[str]) -> procmatch.Proc:
    return procmatch.Proc(lines)


def transcript(folder: str, commands: Sequence[str]) -> str:
    """A session transcript in which each Bash command ran and passed."""
    rows: list[dict[str, object]] = []
    for n, command in enumerate(commands):
        use = {"type": "tool_use", "id": f"b{n}", "name": "Bash", "input": {"command": command}}
        done = {"type": "tool_result", "tool_use_id": f"b{n}", "content": "ok"}
        rows.append({"type": "assistant", "message": {"content": [use]}})
        rows.append({"type": "user", "message": {"content": [done]}})
    path = os.path.join(folder, "flow.jsonl")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("".join(json.dumps(row) + "\n" for row in rows))
    return path


def track(cfg: config.Config, seg: Segment, commands: Sequence[procrun.Run]) -> str:
    """Judge commands that all ran after what the ledger holds."""
    return procrunio.track(cfg, seg, commands, [time.time() + 60] * len(commands))


def seen_before(cfg: config.Config, flow: object, times: int = 0) -> None:
    """The flow already ran in earlier sessions, each on another day: as often as it takes for
    the next one to write it (#131), or `times`. An item the kind refuses is left alone."""
    steps = flow.get("steps") if isinstance(flow, dict) else None
    if not isinstance(flow, dict) or not isinstance(steps, list):
        return
    lines = [str(flow.get("title")), *map(str, steps)]
    mine = procmatch.Proc(lines, flow.get("repos") or [], flow.get("triggers") or [])
    now = time.time()
    for n in range(times or proccandidate.needed(steps) - 1):
        day = proccandio.day_of(now - (n + 1) * 86400)
        proccandio.keep(cfg, proccandidate.item(str(flow["slug"]), mine, f"past-{n}", day), now)
