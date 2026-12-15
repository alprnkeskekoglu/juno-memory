from dataclasses import dataclass
from typing import Any

from juno import config
from juno.adapters import gate, taskio, threadwatch
from juno.adapters.learnkinds.base import Ctx, status_of, today
from juno.core import prstate, taskdigest, threadscan, ticketdigest, ticketwork, vaultfmt, writegate
from juno.core.digest import clip
from juno.core.errors import Refused
from juno.core.taskrows import Row
from juno.core.textchecks import anchored, as_list, text_field

KEY = "ticket"
SHAPE = list
LOCKED = True
STATE_RANK = 6
STATE_CHARS = 1200
EVIDENCE = "engine: ticket run"
GH_CALLS = 3  # the kind runs under the vault lock: at most this many `gh` calls per run


@dataclass(frozen=True)
class Rows:
    key: str
    rows: list[Row]


def keys_of(ctx: Ctx) -> list[str]:
    if ctx.cfg.get_int("handoff", "ticket_chars") <= 0:
        return []
    return ticketwork.worked(
        ctx.seg, ticketwork.has_pr(ctx.digest or ""), ticketdigest.blocks_of(ctx.digest or "")
    )


def instructions(ctx: Ctx) -> list[str]:
    keys = keys_of(ctx)
    if not keys:
        return []
    return [
        f'- "ticket": at most {ticketwork.MAX_TICKETS} {{"key", "lines"}} for the tickets this '
        f'segment worked on ({", ".join(keys)}); "lines" holds at most {ticketwork.MAX_LINES} '
        '{"section", "key", "text", "evidence"} that fill the ticket file with the facts this '
        "segment showed. Sections "
        'and keys: "Summary"/"summary" (what the ticket is, the cause in one sentence and the '
        'chosen approach, in full); "Criteria"/"ac1", "ac2", ... (each acceptance criterion '
        "in short, and once this segment checked it: met, unmet or blocked, with what showed "
        'it; the tracker keeps the full wording); "Work"/"<repo name>" (branch, PR URL, review '
        "result, and a PR state only as this segment showed it, such as opened, checks passed "
        'or merged, with "evidence" quoting the line that shows that state; a PR that passed '
        "review or checks is not merged until a merge shows in the digest); "
        '"Tests"/"outcome" (round, counts, the reason for every failed or blocked case) and '
        '"Tests"/"case-<id>" (what the case checks and its result); "Cause"/"cause" (bugs only: '
        'the root cause and where it was introduced). "text": 8-1000 chars on one line, the '
        "facts themselves in full, no `·`. Never a path or pointer to a file that is not in "
        "the vault, "
        'never a bare count that stands for content (write what the criteria are, not "5 '
        'ACs"), never a guess. "evidence": 4-200 chars copied from the digest (the Ticket '
        "block, a prompt or a command) that shows it. Reuse a key listed in the vault state to "
        "replace that line when its content changed; skip lines that did not change. No user "
        "decisions and no ticket status. Use [] when the segment only mentioned a ticket."
    ]


def state(ctx: Ctx) -> str:
    parts: list[str] = []
    for key in keys_of(ctx):
        text = taskio.read(ctx.cfg, key) or ""
        body = "\n".join(
            f"## {name}\n{vaultfmt.section(text, name)}"
            for name in dict.fromkeys(taskdigest.listed(text))
            if taskdigest.valid_section(name) and vaultfmt.section(text, name)
        )
        parts.append(f"{taskio.rel(key)} digest lines:\n" + (clip(body, STATE_CHARS) or "-"))
    return "\n\n".join(parts)


class PrStates:
    """`gh pr view` states of the PRs that rows claim merged or closed, when `[threads] gh_owner`
    is set (#91): fresh, not the thread scan's cache that keeps OPEN for hours, memoised per run
    and capped at `[threads] gh_calls` and `GH_CALLS`. None (no owner, another owner, no gh,
    a failure) leaves the digest rule to decide."""

    def __init__(self, cfg: config.Config) -> None:
        self.cfg = cfg
        self.seen: dict[str, str | None] = {}

    def __call__(self, owner: str, repo: str, number: str) -> str | None:
        mine = self.cfg.get_str("threads", "gh_owner")
        if not threadwatch.OWNER_RE.match(mine) or not threadscan.NAME_RE.match(repo):
            return None
        if owner and owner.casefold() != mine.casefold():
            return None
        key = f"{repo}#{number}"
        if key not in self.seen:
            if len(self.seen) >= min(GH_CALLS, self.cfg.get_int("threads", "gh_calls")):
                return None
            found = threadwatch.gh_view(self.cfg, mine, repo, number)
            self.seen[key] = (found or {}).get("state") or None
        return self.seen[key]


def accept(ctx: Ctx, text: str, evidence: str, live: prstate.Lookup | None = None) -> str | None:
    if not anchored(evidence, ctx.digest or ""):
        return "unanchored"
    try:
        gate.scan_line(ctx.cfg, text, "line", writegate.TASK_LINE_MAX)
    except Refused:
        return "private"
    if prstate.unshown(text, ctx.digest or "", live):
        return "unsupported-state"
    return None


def tally(into: dict[str, int], reasons: dict[str, int]) -> None:
    for reason, count in reasons.items():
        into[reason] = into.get(reason, 0) + count


def one(
    ctx: Ctx, item: object, keys: list[str], live: prstate.Lookup | None = None
) -> tuple[int, list[Row], dict[str, int], str]:
    """(lines proposed, rows to write, dropped reasons, key) of one ticket item."""
    if not isinstance(item, dict):
        return 1, [], {"invalid": 1}, ""
    key = text_field(item.get("key")).upper()
    lines = as_list(item.get("lines"))
    if key not in keys:
        return max(len(lines), 1), [], {"unworked": max(len(lines), 1)}, key
    rows, dropped = ticketwork.check_all(
        lines, ctx.cfg.vault, lambda text, evidence: accept(ctx, text, evidence, live)
    )
    return len(lines[: ticketwork.MAX_LINES]), rows, dropped, key


def plan(
    ctx: Ctx, data: dict[str, Any], live: prstate.Lookup | None = None
) -> tuple[list[Rows], dict[str, int], int]:
    """(rows per ticket, dropped reasons, lines proposed). `propose` passes no `live`, so it
    makes no `gh` call."""
    items = as_list(data.get(KEY))[: ticketwork.MAX_TICKETS]
    keys = keys_of(ctx)
    proposed = 0
    dropped: dict[str, int] = {}
    placed: list[Rows] = []
    for item in items:
        count, rows, reasons, key = one(ctx, item, keys, live)
        proposed += count
        tally(dropped, reasons)
        if rows and all(key != found.key for found in placed):
            placed.append(Rows(key, rows))
    return placed, dropped, proposed


def propose(ctx: Ctx, data: dict[str, Any]) -> tuple[list[Rows], dict[str, int]]:
    placed, dropped, _ = plan(ctx, data)
    return placed, dropped


def write(ctx: Ctx, placed: list[Rows]) -> tuple[dict[str, int], dict[str, int]]:
    """(rows written per ticket, dropped reasons)."""
    written: dict[str, int] = {}
    dropped: dict[str, int] = {}
    for item in placed:
        try:
            taskio.put_rows(
                ctx.cfg, ctx.seg, item.key, item.rows, EVIDENCE, today(), True, ctx.extra()
            )
        except Refused:
            tally(dropped, {"path": len(item.rows)})
            continue
        written[item.key] = len(item.rows)
    return written, dropped


def apply(ctx: Ctx, data: dict[str, Any], sections: dict[str, str]) -> None:
    if not as_list(data.get(KEY))[: ticketwork.MAX_TICKETS]:
        return
    placed, dropped, proposed = plan(ctx, data, PrStates(ctx.cfg))
    written, refused = write(ctx, placed)
    tally(dropped, refused)
    ctx.result[KEY] = {"written": written, "dropped": dropped}
    sections[KEY] = status_of(proposed, sum(written.values()), dropped)
