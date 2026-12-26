import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from juno.core import fold, jsonl, prompts, sessionkey
from juno.core.detect import Tickets

MAX_LINE_BYTES = 4000
SHRINKABLE = ("repos", "edits", "commits", "changes", "tickets", "cmd_tickets", "keys")
SIGNALS = ("write", "rule", "staged", "cue")
NOT_DECISIONS = ("card", "undo")
COMPACT_TURNS = 2

Record = dict[str, Any]


@dataclass(frozen=True)
class Rules:
    meaningful_tool_calls: int = 15
    meaningful_user_turns: int = 5
    dirty_user_turns: int = 10
    dirty_tool_calls: int = 40
    preset: str = "none"
    signals: tuple[str, ...] = SIGNALS
    tickets: Tickets = field(default_factory=Tickets)


class SkillCall(NamedTuple):
    """A skill the model called or the user typed as a command; its arguments are not kept."""

    name: str
    t: float
    turn: int
    agent: bool = False  # called inside a subagent
    typed: bool = False  # `/name` as the user typed it: a skill only when one has that name
    user: bool = False  # called by the user, not by the model


def time_of(rec: Record) -> float:
    stamp = rec.get("t")
    return float(stamp) if isinstance(stamp, (int, float)) else 0.0


def safe_id(sid: object) -> bool:
    """A session id Juno can key state on (`sessionkey.key`): any non-empty string."""
    return sessionkey.key(sid) is not None


SURROGATES = re.compile("[\ud800-\udfff]")


def scrub(text: str) -> str:
    """Replace lone surrogates (they cannot be encoded as UTF-8) with U+FFFD."""
    return SURROGATES.sub("\ufffd", text)


def encode(record: Record) -> bytes:
    return scrub(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def shrink(record: Record) -> tuple[Record, bytes]:
    record = dict(record)
    lists = [k for k in SHRINKABLE if isinstance(record.get(k), list)]
    dropped = 0
    while lists:
        data = encode(record)
        if len(data) <= MAX_LINE_BYTES:
            return record, data
        key = max(lists, key=lambda k: len(json.dumps(record[k], ensure_ascii=False)))
        if not record[key]:
            lists.remove(key)
            continue
        record[key] = record[key][:-1]
        dropped += 1
        record["trunc"] = dropped
    data = encode(record)
    if len(data) > MAX_LINE_BYTES:
        raise ValueError("ledger line over limit")
    return record, data


def encode_capped(record: Record) -> tuple[Record, bytes, bool]:
    data = encode(record)
    if len(data) <= MAX_LINE_BYTES:
        return record, data, False
    shrunk, data = shrink(record)
    return shrunk, data, True


class Segment:
    def __init__(self, sid: str, rules: Rules | None = None) -> None:
        self.sid = sid
        self.rules = rules or Rules()
        self.turns = self.tools = self.since_turns = self.since_tools = 0
        self.fails = 0
        self.fail_keys: Counter[str] = Counter()  # error key (core/errorkey): times seen
        self.edits: Counter[str] = Counter()
        self.ticket_edits: Counter[str] = Counter()
        self.commit_tickets: Counter[str] = Counter()  # commits and pushes in a checkout on it
        self.tickets: Counter[str] = Counter()  # the tickets the segment is attributed to
        self.typed_tickets: Counter[str] = Counter()
        self.main_tickets: Counter[str] = Counter()  # tracker calls of the main session
        self.command_tickets: Counter[str] = Counter()
        # Branch names of checkouts that were only read or started in (#118): never attributed.
        self.branch_tickets: Counter[str] = Counter()
        self.repos: dict[str, str | None] = {}
        self.last_repo: str | None = None
        self.packs: dict[str, str] = {}
        self.topics_fired: set[str] = set()
        self.procs_fired: set[str] = set()  # procedure slugs injected by their triggers
        self.procs_strong: set[str] = set()  # fired at least once not `weak`
        self.procs_used: set[str] = set()  # procedure slugs invoked as /juno-<slug> skills
        self.proc_uses: list[tuple[str, float]] = []  # each of those, with its time
        self.proc_steps: list[tuple[str, float]] = []  # slug and time per injection of its steps
        self.skills: list[SkillCall] = []  # every skill and typed command, `juno-` or not
        self.prompt_t: dict[str, float] = {}
        self.full_packs = 0
        self.raw_prompts: dict[str, str] = {}
        self.synthetic: set[str] = set()
        self.prompt_turn: dict[str, int] = {}
        self.pref_seen: list[Record] = []
        self.asks: dict[str, bool] = {}
        self.answers: dict[tuple[str, int], str] = {}
        self.answer_t: dict[tuple[str, int], float] = {}
        self.labels: set[tuple[str, int]] = set()  # the answers that are an option's own text
        self.answer_q: dict[tuple[str, int], int] = {}  # which question of the call it answers
        # Per question its options and text, whether a paste was left out of the answer, the time.
        self.asked: dict[tuple[str, int], tuple[str, bool, float]] = {}
        self.cut: set[str] = set()  # the prompts a paste was left out of
        self.quoted: dict[str, str] = {}  # what this process quoted from a source, by its id
        self.title: str | None = None
        self.last_msg = ""
        self.dirty = False
        self.last_remind_turn: int | None = None
        self.nosave = False
        self.private = False
        self.cards: list[str] = []
        self.since_stop: list[str] = []
        self.voice_reg: str | None = None
        self.draft_turn: int | None = None  # the turn whose prompt asked for text to send
        self.lang_due: str | None = None  # a judged reply drifted from it, not yet nudged
        self.voice_auto = False
        self.voice_samples: list[Record] = []
        self.voice_fixes: list[Record] = []
        self.rules_added = 0
        self.writes = self.staged = self.cues = 0
        self.turn_writes = 0  # vault writes and staged items since the last Stop
        self.learn_pid: str | None = None  # the prompt that typed /juno:learn
        self.compact_carded = False
        self.compact_offset: int | None = None
        self.carded_offset: int | None = None
        self.cap_raised = 0
        self.first_t: float | None = None
        self.last_t: float | None = None
        self.cwd: str | None = None
        self.transcript: str | None = None
        self.ended: Record | None = None  # the `end` record of the latest start, if any
        self.stubbed = False  # a stub card stands in for the card still owed

    @property
    def edit_total(self) -> int:
        return sum(self.edits.values())

    @property
    def worked(self) -> bool:
        return (
            self.edit_total > 0
            or self.tools >= self.rules.meaningful_tool_calls
            or self.turns >= self.rules.meaningful_user_turns
        )

    def signals_seen(self) -> list[str]:
        """Cheap signals present in the ledger, enabled or not; none without a typed turn."""
        if self.turns < 1:
            return []
        seen = {
            "write": self.writes,
            "rule": self.rules_added,
            "staged": self.staged,
            "cue": self.cues,
        }
        return [name for name in SIGNALS if seen[name] > 0]

    @property
    def meaningful_by(self) -> str | None:
        """The first enabled signal that makes a segment meaningful that work alone would not."""
        if self.worked:
            return None
        return next((s for s in self.signals_seen() if s in self.rules.signals), None)

    @property
    def meaningful(self) -> bool:
        return self.worked or self.meaningful_by is not None

    def apply(self, rec: Record) -> None:
        stamp = rec.get("t")
        if isinstance(stamp, (int, float)):
            self.first_t = stamp if self.first_t is None else self.first_t
            self.last_t = stamp
        was = self.meaningful
        handler = getattr(self, "on_" + str(rec.get("ev")), None)
        if handler:
            handler(rec)
        if not was and self.meaningful:
            self.dirty = True
        if (
            self.since_turns >= self.rules.dirty_user_turns
            or self.since_tools >= self.rules.dirty_tool_calls
        ):
            self.dirty = True
        if rec.get("ev") == "card" and rec.get("stub"):
            self.on_stub(rec)
        elif rec.get("ev") == "card" or rec.get("card"):
            self.clear_card(rec.get("card") or rec.get("path"))

    def reopen(self) -> None:
        self.dirty = True
        self.compact_carded = False

    def clear_card(self, path: object) -> None:
        self.dirty = False
        self.stubbed = False
        self.since_turns = self.since_tools = 0
        if path:
            self.cards.append(str(path))

    def on_stub(self, rec: Record) -> None:
        """The stub pass wrote a stub card: the segment still owes its real card, so `dirty`
        stays and the real card later replaces the stub in the same file."""
        self.stubbed = True
        if rec.get("path"):
            self.cards.append(str(rec["path"]))

    @property
    def seg8(self) -> str:
        return sessionkey.seg8(self.sid)

    def live(self) -> None:
        """Work after an `end` or a stub: the session runs again (resumed), so neither holds."""
        self.ended = None
        self.stubbed = False

    def on_start(self, rec: Record) -> None:
        self.live()
        self.cwd = rec.get("cwd") or self.cwd
        if isinstance(rec.get("transcript"), str) and rec["transcript"]:
            self.transcript = rec["transcript"]
        for repo, ticket in rec.get("repos") or []:
            self.visit(repo, ticket, main=True)

    def on_private(self, rec: Record) -> None:
        self.private = True

    def on_title(self, rec: Record) -> None:
        if isinstance(rec.get("title"), str):
            self.title = rec["title"]

    def on_end(self, rec: Record) -> None:
        self.ended = rec

    def on_fail(self, rec: Record) -> None:
        self.fails += 1
        if isinstance(rec.get("err"), str):
            self.fail_keys[rec["err"]] += 1

    @property
    def prompts(self) -> dict[str, str]:
        return {pid: prompts.user_text(raw) for pid, raw in self.raw_prompts.items()}

    def on_prompt(self, rec: Record) -> None:
        pid = str(rec.get("pid") or "-")
        text = str(rec.get("text") or "")
        if rec.get("part", 0) == 0 and prompts.is_synthetic(text):
            self.synthetic.add(pid)
        if pid in self.synthetic:
            return
        self.raw_prompts[pid] = self.raw_prompts.get(pid, "") + text
        if rec.get("part", 0) == 0:
            self.live()
            self.turns += 1
            self.prompt_turn[pid] = self.turns
            self.prompt_t[pid] = time_of(rec)
            if rec.get("cut") is True:
                self.cut.add(pid)
            self.since_turns += 1
            self.cues += rec.get("cue") is True
            if self.compact_carded and self.since_turns >= COMPACT_TURNS:
                self.reopen()
            self.since_stop.append(pid)
            self.nosave = self.nosave or bool(rec.get("nosave"))
            for key in (rec.get("tickets") or []) if self.rules.tickets.enabled else []:
                self.tickets[key] += 1
                self.typed_tickets[key] += 1
            for key in self.prompt_command_tickets(rec, text):
                self.command_tickets[key] += 1

    def prompt_command_tickets(self, rec: Record, text: str) -> list[str]:
        keys = rec.get("cmd_tickets")
        if not isinstance(keys, list):
            keys = self.rules.tickets.command_tickets(text)
        typed = rec.get("tickets") or []
        return [k for k in keys if k in typed]

    def typed_after(self, turn: int) -> list[tuple[str, str]]:
        """The prompts the user typed after the `turn`-th one (pid, text), oldest first."""
        texts = self.prompts
        return [(p, texts.get(p, "")) for p, n in self.prompt_turn.items() if n > turn]

    def on_pref_seen(self, rec: Record) -> None:
        self.pref_seen.append(rec)

    def ask_clean(self, tid: str) -> bool:
        return self.asks.get(tid) is True

    def on_ask(self, rec: Record) -> None:
        tid = str(rec.get("tid") or "")
        if tid:
            self.asks[tid] = self.asks.get(tid, True) and rec.get("clean") is True

    def on_answer(self, rec: Record) -> None:
        tid = str(rec.get("tid") or "")
        if not self.ask_clean(tid):
            return
        k, q = rec.get("k", 0), rec.get("q", 0)
        if not isinstance(k, int) or not isinstance(q, int):
            return
        key = (tid, k)
        self.answer_q[key] = q
        self.answers[key] = self.answers.get(key, "") + str(rec.get("text") or "")
        self.answer_t[key] = time_of(rec)
        if rec.get("label") is True:
            self.labels.add(key)

    def on_asked(self, rec: Record) -> None:
        tid, q = str(rec.get("tid") or ""), rec.get("q", 0)
        if self.ask_clean(tid) and isinstance(q, int):
            text = str(rec.get("text") or "")
            self.asked[tid, q] = (text, rec.get("cut") is True, time_of(rec))

    def quote_sources(self) -> list[tuple[str, str]]:
        answers = [
            (re.sub(r"[^\w-]", "", tid)[-8:] or "-", text)
            for (tid, _), text in self.answers.items()
        ]
        return list(self.prompts.items()) + answers

    def on_tool(self, rec: Record) -> None:
        self.live()
        self.tools += 1
        self.since_tools += 1
        main = not rec.get("agent")
        for repo, ticket in rec.get("repos") or []:
            self.visit(repo, ticket, main)
        for repo, ticket in rec.get("edits") or []:
            self.work(repo, ticket, main, self.ticket_edits)
            self.edits[repo] += 1
        for repo, ticket in self.commit_rows(rec):
            self.work(repo, ticket, main, self.commit_tickets)
        for repo, ticket in rec.get("changes") or []:  # files changed through Bash: they attribute
            self.work(repo, ticket, main, self.ticket_edits)  # the ticket, and count no edit
        if not rec.get("agent"):
            self.on_keys(rec)
        if rec.get("boundary"):
            self.dirty = True
        if self.compact_carded and (rec.get("edits") or rec.get("boundary")):
            self.reopen()

    def on_keys(self, rec: Record) -> None:
        """Ticket keys seen by a main-session tool call, or named by a card (`ev: keys`)."""
        keys = rec.get("keys")
        if not isinstance(keys, list) or not self.rules.tickets.enabled:
            return
        for key in keys[:5]:
            if isinstance(key, str) and self.rules.tickets.find(key) == [key]:
                self.tickets[key] += 1
                self.main_tickets[key] += 1

    def commit_rows(self, rec: Record) -> list[Any]:
        """The checkouts a call committed or pushed in. A row from before `commits` existed says
        only that it was a boundary: its repos count, as they did when it was written."""
        rows = rec.get("commits")
        if rows is None and rec.get("boundary"):
            rows = rec.get("repos")
        return rows or []

    def visit(self, repo: str, ticket: str | None, main: bool) -> None:
        """A contact with a checkout. Its branch name alone attributes nothing (#118)."""
        self.repos.setdefault(repo, None)
        if main:
            self.last_repo = repo
        if ticket and self.rules.tickets.enabled:
            self.branch_tickets[ticket] += 1

    def work(self, repo: str, ticket: str | None, main: bool, source: Counter[str]) -> None:
        """An edit, commit or push in a checkout: the ticket of its branch is attributed."""
        self.visit(repo, None, main)
        if ticket and self.rules.tickets.enabled:
            self.repos[repo] = ticket
            self.tickets[ticket] += 1
            source[ticket] += 1

    def attributed(self, found: dict[str, str | None]) -> dict[str, str | None]:
        """`found` (repo to branch ticket) without the tickets this segment is not attributed to."""
        return {repo: ticket if ticket in self.tickets else None for repo, ticket in found.items()}

    def ticket_rank(self, key: str) -> tuple[int, int, int, int]:
        return (
            self.ticket_edits[key],
            self.typed_tickets[key],
            self.commit_tickets[key],
            self.main_tickets[key],
        )

    def corroborated(self, key: str) -> bool:
        return bool(
            self.ticket_edits[key]
            or self.commit_tickets[key]
            or self.main_tickets[key]
            or self.command_tickets[key]
        )

    def target_ticket(self) -> str | None:
        ranked = [k for k in self.tickets if self.corroborated(k)]
        return max(ranked, key=self.ticket_rank, default=None)

    @property
    def name_slug(self) -> str:
        return fold.slug(self.title, self.rules.preset) if self.title else ""

    @property
    def card_files(self) -> list[str]:
        return [p for p in self.cards[-1].split(",") if p] if self.cards else []

    def on_pack(self, rec: Record) -> None:
        self.packs[str(rec.get("key"))] = str(rec.get("mode"))
        if rec.get("mode") == "full":
            self.full_packs += 1

    def on_packs_reset(self, rec: Record) -> None:
        self.packs = {}
        self.full_packs = 0

    def on_topic_fired(self, rec: Record) -> None:
        if isinstance(rec.get("slug"), str) and rec["slug"]:
            self.topics_fired.add(rec["slug"])

    def on_proc_fired(self, rec: Record) -> None:
        if isinstance(rec.get("slug"), str) and rec["slug"]:
            self.procs_fired.add(rec["slug"][:80])
            if not rec.get("weak"):  # an event written before `weak` existed counts as specific
                self.procs_strong.add(rec["slug"][:80])
            if not rec.get("ptr"):  # a pointer to the skill holds no steps to follow
                self.proc_steps.append((rec["slug"][:80], time_of(rec)))

    def on_proc_used(self, rec: Record) -> None:
        if isinstance(rec.get("slug"), str) and rec["slug"]:
            self.procs_used.add(rec["slug"][:80])
            self.proc_uses.append((rec["slug"][:80], time_of(rec)))

    def on_skill(self, rec: Record) -> None:
        name, turn = str(rec.get("name") or "")[:80], rec.get("turn")
        if name:
            at = turn if isinstance(turn, int) else self.turns
            agent, user = rec.get("agent") is True, rec.get("by") == "user"
            typed = user and not rec.get("known")
            self.skills.append(SkillCall(name, time_of(rec), at, agent, typed, user))

    def on_learn_cmd(self, rec: Record) -> None:
        self.learn_pid = str(rec.get("pid") or "-")[:40]

    def on_remind(self, rec: Record) -> None:
        self.last_remind_turn = self.turns

    def on_stop(self, rec: Record) -> None:
        self.since_stop = []
        self.turn_writes = 0
        if isinstance(rec.get("msg"), str):
            self.last_msg = rec["msg"]

    def on_voice_ask(self, rec: Record) -> None:
        self.voice_reg = str(rec.get("reg") or "voice")
        self.voice_auto = bool(rec.get("auto"))
        self.draft_turn = self.turns

    def on_lang_drift(self, rec: Record) -> None:
        self.lang_due = str(rec.get("want") or "")[:8] or None

    def on_lang_note(self, rec: Record) -> None:
        self.lang_due = None

    def on_lang_ok(self, rec: Record) -> None:
        self.lang_due = None

    def on_voice(self, rec: Record) -> None:
        self.voice_samples.append(rec)
        if self.voice_reg == "formal":
            self.voice_reg = "voice"
            self.voice_auto = True

    def on_voice_fix(self, rec: Record) -> None:
        self.voice_fixes.append(rec)

    def on_cap_raise(self, rec: Record) -> None:
        by = rec.get("by")
        if isinstance(by, int) and not isinstance(by, bool) and by > 0:
            self.cap_raised += by

    def on_rule_added(self, rec: Record) -> None:
        self.rules_added += 1

    def on_staged(self, rec: Record) -> None:
        self.staged += 1
        self.turn_writes += 1

    def on_vault_write(self, rec: Record) -> None:
        self.compact_carded = self.compact_carded and not rec.get("card")
        if not rec.get("engine"):
            self.turn_writes += 1
        if not rec.get("engine") and rec.get("verb") not in NOT_DECISIONS and not rec.get("card"):
            self.writes += 1

    def on_compact(self, rec: Record) -> None:
        offset = rec.get("offset")
        valid = isinstance(offset, int) and not isinstance(offset, bool) and offset >= 0
        self.compact_offset = offset if valid else None

    def on_card(self, rec: Record) -> None:
        self.compact_carded = rec.get("reason") == "compact"
        if self.compact_carded:
            self.carded_offset = self.compact_offset

    def current_ticket(self) -> str | None:
        best = self.target_ticket()
        if not self.name_slug or (best and self.ticket_edits[best]):
            return best
        named = self.rules.tickets.find(self.title)
        return named[0] if named else None


def fold_lines(sid: str, lines: Iterable[bytes | str], rules: Rules | None = None) -> Segment:
    return fold_into(Segment(sid, rules), lines)


def fold_into(seg: Segment, lines: Iterable[bytes | str]) -> Segment:
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            seg.apply(rec)
    return seg


def scan_synthetic(data: str) -> tuple[list[str], int, set[str]]:
    kept: list[str] = []
    dropped = 0
    pids: set[str] = set()
    parsed: list[tuple[str, Any]] = []
    for line in jsonl.rows(data):
        try:
            rec = json.loads(line)
        except ValueError:
            rec = None
        parsed.append((line, rec))
        if (
            isinstance(rec, dict)
            and rec.get("ev") == "prompt"
            and rec.get("part", 0) == 0
            and prompts.is_synthetic(str(rec.get("text") or ""))
        ):
            pids.add(str(rec.get("pid") or "-"))
    for line, rec in parsed:
        if (
            isinstance(rec, dict)
            and rec.get("ev") == "prompt"
            and str(rec.get("pid") or "-") in pids
        ):
            dropped += 1
        else:
            kept.append(line)
    return kept, dropped, pids
