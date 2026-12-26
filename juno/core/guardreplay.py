"""What a guard would have done to the Bash calls of past sessions (#128).

Reads Claude Code transcript lines one by one and pairs each Bash call with its result. The format
is not documented: a line that cannot be read, or is of a kind not known here, is counted and
skipped. `digest.facts_from_lines` does not fit: it clips the commands, leaves subagents out and
does not count what it skips. Nothing here runs a command, and only counts leave this module,
except for samples someone asked for, which are redacted."""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from juno.core import commandmask, guards, guardview, patterns, privacy, topics
from juno.core import eval as evalcore
from juno.core.digest import DENIAL_RE, clip, text_of
from juno.core.redact import redact

RAN = "Exit code"
NOT_RUN = (
    "the user doesn't want to proceed",
    "request interrupted by user",
    "requires approval",
    guards.REASON_HEAD.casefold(),
)
HEAD_CHARS = 300
SAMPLES = 5
SAMPLE_CHARS = 200
KNOWN_KINDS = frozenset(
    """assistant user system summary attachment progress result file-history-snapshot
    queue-operation last-prompt custom-title ai-title agent-name agent-color agent-setting tag
    mode permission-mode pr-link worktree-state content-replacement""".split()
)
FAILED, SUCCEEDED, MISSED = "failed", "succeeded", "missed"


class Call(NamedTuple):
    """A Bash call that ran, with its result."""

    session: str
    command: str
    failed: bool
    output: str
    t: float | None
    agent: bool


@dataclass
class Reader:
    """Feeds on transcript lines. A resumed session copies its history into a new file, so a tool
    call id counts once over all files."""

    broken: int = 0
    unknown: int = 0
    long: int = 0  # passed over unread
    seen: set[str] = field(default_factory=set)
    open: dict[str, tuple[str, float | None]] = field(default_factory=dict)

    @property
    def skipped(self) -> int:
        return self.broken + self.unknown + self.long

    def start_file(self) -> None:
        self.open = {}

    def feed(self, raw: bytes, session: str, agent: bool) -> list[Call]:
        """The calls this line completes. `session`, `agent`: what the file's path says, used
        when the line does not say it itself."""
        if not raw.strip():
            return []
        try:
            entry = json.loads(raw)
        except ValueError, RecursionError:
            self.broken += 1
            return []
        if not isinstance(entry, dict) or entry.get("type") not in KNOWN_KINDS:
            self.unknown += 1
            return []
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if entry["type"] not in ("assistant", "user") or not isinstance(content, list):
            return []
        sid = entry.get("sessionId")
        session = sid if isinstance(sid, str) and sid else session
        agent = agent or entry.get("isSidechain") is True
        stamp = evalcore.iso_ts(entry.get("timestamp"))
        found: list[Call] = []
        for item in content:
            if not isinstance(item, dict):
                continue
            if entry["type"] == "assistant" and item.get("type") == "tool_use":
                self.used(item, stamp)
            elif entry["type"] == "user" and item.get("type") == "tool_result":
                call = self.result(item, session, stamp, agent)
                if call is not None:
                    found.append(call)
        return found

    def used(self, item: dict[str, Any], stamp: float | None) -> None:
        tid, args = item.get("id"), item.get("input")
        if item.get("name") != "Bash" or not isinstance(tid, str) or not isinstance(args, dict):
            return
        command = args.get("command")
        if tid in self.seen or not isinstance(command, str) or args.get("run_in_background"):
            return  # a background call answers at once and says nothing about its command
        self.seen.add(tid)
        self.open[tid] = (command, stamp)

    def result(
        self, item: dict[str, Any], session: str, stamp: float | None, agent: bool
    ) -> Call | None:
        command, started = self.open.pop(str(item.get("tool_use_id")), (None, None))
        text = text_of(item.get("content"))
        failed = item.get("is_error") is True
        if command is None or (failed and not ran(text)):
            return None
        return Call(session, command, failed, text, started or stamp, agent)


def ran(error: str) -> bool:
    """False for a call that was refused or interrupted before its command could fail."""
    if error.lstrip().startswith(RAN):
        return True
    head = error[:HEAD_CHARS]
    folded = head.casefold().replace("\u2019", "'")
    return not (DENIAL_RE.search(head) or any(mark in folded for mark in NOT_RUN))


def error_test(row: guards.Row, search: patterns.Search) -> Callable[[str], bool] | None:
    """Whether an output shows the error of the pitfall: its `error:` pattern, else the last
    error phrase its evidence quotes; None when it has neither."""
    if patterns.usable(row.error):
        return lambda text: search(row.error, text)
    phrase = " ".join(topics.error_parts(row.evidence)[1].split()).casefold()
    if len(phrase) < topics.PHRASE_CHARS[0] or " " not in phrase:
        return None
    return lambda text: any(
        phrase in " ".join(part.split()).casefold() for part in patterns.windows(text)
    )


@dataclass
class Tally:
    """The outcome of one replay: a command counts once per session, with its first result, since
    that is the call the guard would have denied."""

    row: guards.Row
    search: patterns.Search
    windows: Sequence[tuple[float, float | None]] = ()
    keep_samples: bool = False
    home: str = ""
    prefixes: Sequence[str] = ()
    counts: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys((FAILED, SUCCEEDED, MISSED), 0)
    )
    hidden: int = 0  # failed ones that hid their exit code
    agents: int = 0
    left_out: int = 0
    calls: int = 0
    knows_error: bool = True
    samples: dict[str, list[str]] = field(default_factory=dict)
    sessions: set[str] = field(default_factory=set)
    seen: set[tuple[str, str]] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.shows_error = error_test(self.row, self.search)
        self.knows_error = self.shows_error is not None

    def add(self, call: Call) -> None:
        self.calls += 1
        if self.while_active(call.t):
            self.left_out += 1
            return
        self.sessions.add(call.session)
        key = (call.session, guards.identical(call.command))
        if key in self.seen:
            return
        self.seen.add(key)
        matched = self.search(self.row.pattern, guardview.blank(call.command))
        group = self.group(call, matched)
        if group is None:
            return
        self.counts[group] += 1
        self.agents += call.agent and matched
        kept = self.samples.setdefault(group, [])
        if self.keep_samples and len(kept) < SAMPLES:
            kept.append(sample(call.command, self.home, self.prefixes))

    def group(self, call: Call, matched: bool) -> str | None:
        if not matched:
            shown = call.failed and self.shows_error and self.shows_error(call.output)
            return MISSED if shown else None
        if call.failed:
            return FAILED
        # `grep --include=*.py . | head` ends well although the glob failed: the output tells.
        if patterns.usable(self.row.error) and self.search(self.row.error, call.output):
            self.hidden += 1
            return FAILED
        return SUCCEEDED

    def while_active(self, stamp: float | None) -> bool:
        """The guard changed this part of the history (or, without a time, may have)."""
        if stamp is None:
            return bool(self.windows)
        return any(a <= stamp and (b is None or stamp < b) for a, b in self.windows)


def sample(command: str, home: str = "", prefixes: Sequence[str] = ()) -> str:
    """One command, safe to print: heredoc bodies left out (a file's content, which can be a key),
    secrets (short ones too, see `commandmask`) and personal data masked, on one line. It is
    shortened last, so that no secret is cut to a piece that is not recognised."""
    text = guardview.without_heredocs(command)
    if home:
        text = text.replace(home, "~")
    text = privacy.mask(commandmask.mask(redact(text)), prefixes)[0]
    return clip(" ".join(text.split()), SAMPLE_CHARS)


@dataclass
class Window:
    """Calls whose output shows a pitfall's error, for `juno guard measure`. Every failure counts,
    also a repeated one: the question is how often it happens."""

    start: float
    end: float
    calls: int = 0
    failures: int = 0
    sessions: set[str] = field(default_factory=set)
    hit_sessions: set[str] = field(default_factory=set)

    def add(self, call: Call, shows_error: Callable[[str], bool]) -> None:
        if call.t is None or not self.start <= call.t < self.end:
            return
        self.calls += 1
        self.sessions.add(call.session)
        if call.failed and shows_error(call.output):
            self.failures += 1
            self.hit_sessions.add(call.session)


def proposed(raw: object, failed: Sequence[str], search: patterns.Search) -> str:
    """The guard the session-end model proposed, "" unless it is usable and matches a command
    that failed in the segment, as a guard would read it."""
    pattern = raw.strip() if isinstance(raw, str) else ""
    if not patterns.usable(pattern) or privacy.scan(pattern):
        return ""
    return pattern if any(search(pattern, guardview.blank(c)) for c in failed) else ""


def shown_share(share: float, digits: int = 1) -> str:
    return f"{share:.{digits}%}"


def share_over(share: float, limit: float) -> str:
    """A share over the limit, with as many decimals as it takes to look like that."""
    for digits in range(1, 6):
        if shown_share(share, digits) != shown_share(limit, digits):
            return shown_share(share, digits)
    return f"just over {shown_share(limit)}"


def verdict(counts: dict[str, int], min_failed: int, max_share: float) -> list[str]:
    """Why the guard has to stay a candidate; empty when it may become active."""
    failed, succeeded = counts[FAILED], counts[SUCCEEDED]
    why: list[str] = []
    if failed < max(min_failed, 1):
        why.append(
            f"the history is too small: {failed + succeeded} matches, {failed} of them failed, "
            f"{max(min_failed, 1)} failed ones are needed"
        )
    if succeeded and succeeded > max_share * (failed + succeeded):
        why.append(
            f"{succeeded} of its {failed + succeeded} matches succeeded "
            f"({share_over(succeeded / (failed + succeeded), max_share)}, at most "
            f"{shown_share(max_share)})"
        )
    return why
