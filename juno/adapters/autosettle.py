"""The automatic settle pass (spec 12.15), run once by SessionStart.

Each pending candidate of an enabled kind is re-checked and written through `gate.commit` as actor
`auto`, one run id for the pass, so `juno undo --run <id>` reverts all of it. An item that fails any
check stays pending for the user. Local file writes only, no model call."""

import contextlib
import io
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from juno import config
from juno.adapters import env as envmod
from juno.adapters import fs, gate, prefsio, queues, replay, staging, store, triggervet
from juno.core import (
    autonomy,
    candidates,
    itemblock,
    mdscan,
    nativememory,
    privacy,
    rulepolicy,
    selfguard,
    selfmodel,
    threadscan,
    topics,
    triggerprop,
    vaultfmt,
    writegate,
)
from juno.core.errors import BUSY, CAP, Refused
from juno.core.ledger import Segment

LOCK_SECONDS = 0.3
BUDGET_SECONDS = 1.5
WROTE, PRESENT, HELD, LEARNED = "wrote", "present", "held", "prefs"

Item = queues.Item
Handler = Callable[["Pass", Item], str | None]


@dataclass
class Pass:
    cfg: config.Config
    seg: Segment
    run: str
    kinds: tuple[str, ...]
    deadline: float
    left: int = autonomy.PER_PASS
    learner: prefsio.Learner | None = None
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def preset(self) -> str:
        return self.cfg.get_str("language", "preset")

    def commit(self, kind: str, item: Item, verb: str, rel: str, text: str) -> None:
        extra: dict[str, object] = {
            "actor": autonomy.ACTOR,
            "run": self.run,
            "auto_kind": kind,
            "candidate": item["id"],
        }
        res = gate.commit(
            self.cfg,
            self.seg,
            verb,
            rel,
            text,
            gate.auto_evidence(kind, item),
            extra=extra,
            engine=True,
            run_cap=False,
            refresh=False,
        )
        if res.changed:
            self.counts[kind] = self.counts.get(kind, 0) + 1
            self.left -= 1

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    def spent(self) -> bool:
        return self.left <= 0 or time.monotonic() >= self.deadline


def today() -> str:
    return time.strftime("%Y-%m-%d")


def import_self(p: Pass, item: Item) -> str | None:
    source, name = str(item.get("source") or ""), str(item.get("file") or "")
    if not nativememory.SOURCE_RE.match(source) or name not in selfmodel.FILES:
        return None
    text = gate.scan_line(p.cfg, str(item.get("text") or ""), "self line")
    if selfguard.content_problem(text, text):
        return None
    rel, day = f"self/{name}.md", today()
    line = selfmodel.import_line(text, day, source)
    new, status = selfmodel.record(
        gate.read(p.cfg, rel), line, p.preset, day, f"# {name.capitalize()}\n\n"
    )
    if status != "added":
        return None
    p.commit("import", item, "self", rel, new)
    return WROTE


def triggers(p: Pass, item: Item) -> str | None:
    from juno.adapters import knowledgetriggers, vaultview  # late: heavy, only for this kind

    cfg = p.cfg
    rel = str(item.get("file") or "")
    if not rel.startswith("knowledge/") or not topics.KNOWLEDGE_RE.match(rel[len("knowledge/") :]):
        return None
    text = gate.read(cfg, rel)
    if not text or vaultfmt.hidden_reason(rel, text, vaultview.read_retired(cfg.state)):
        return None
    wanted = [t for t in item.get("triggers") or [] if isinstance(t, str)]
    found = rulepolicy.clean_triggers(gate.scan_text(cfg, ",".join(wanted), "triggers"), p.preset)
    found = triggervet.split_stoplisted(found, triggervet.stoplist(cfg))[0]
    fields, body = vaultfmt.parse_frontmatter(text)
    found = triggerprop.carried(found, f"{fields.get('title') or ''}\n{body}", p.preset)
    if not found:
        return None
    merged = knowledgetriggers.merged_triggers(cfg, text, found)
    if topics.triggers_problem(merged, triggervet.stoplist(cfg)):
        return None
    if merged == knowledgetriggers.merged_triggers(cfg, text, []):
        return PRESENT
    p.commit("triggers", item, "knowledge", rel, knowledgetriggers.with_triggers(text, merged))
    return WROTE


def thread(p: Pass, item: Item) -> str | None:
    signals = [str(x) for x in item.get("signals") or []]
    if item.get("requeued") and all(x.startswith("open for ") for x in signals):
        return None  # the user kept it once; age alone does not close it without asking
    if all(x.startswith(threadscan.FULL_SIGNAL) for x in signals):
        return None  # proposed only because the file is full: the user picks what goes (#75)
    line = str(item.get("line") or "").rstrip()
    reasons = [line, *map(str, item.get("signals") or []), str(item.get("reason") or "")]
    if privacy.scan("\n".join(reasons), p.cfg.privacy_prefixes()):
        return None
    lines = mdscan.rows(gate.read(p.cfg, "threads.md"))
    live = mdscan.live_rows(gate.read(p.cfg, "threads.md"))
    at = next((i for i, x in enumerate(live) if x.rstrip() == line), None)
    if at is None or not vaultfmt.THREAD_RE.match(line):
        return None
    if itemblock.span(lines, at)[1] > at + 1:
        return None  # somebody wrote more below it, and a closed thread is in no archive
    del lines[at]
    p.commit("threads", item, "thread-close", "threads.md", writegate.join(lines))
    return WROTE


def staged_write(p: Pass, item: Item) -> str | None:
    """A refused write whose evidence was anchored when it was refused (the run cap, a busy
    vault), replayed through its verb with every check run again."""
    if item.get("reason_kind") not in (CAP, BUSY) or not item.get("anchor"):
        return None
    context = replay.Replay(
        p.seg,
        str(item["anchor"]),
        gate.auto_evidence("staged", item),
        {
            "actor": autonomy.ACTOR,
            "run": p.run,
            "auto_kind": "staged",
            "candidate": item["id"],
        },
        auto=True,
    )
    with contextlib.redirect_stdout(io.StringIO()):
        state = staging.settle(p.cfg, item, context)
    if context.wrote:
        p.counts["staged"] = p.counts.get("staged", 0) + 1
        p.left -= 1
    return WROTE if state == "accepted" else HELD


def overflow_move(p: Pass, item: Item) -> str | None:
    """A Gotchas overflow move (#85): the profile write and its knowledge files, one run row each
    and one settled approval. Every check runs again; a refusal writes nothing. Off until the user
    has read some plans and sets `overflow_apply` (#117); lines for a file the user made always
    wait for them."""
    if not p.cfg.get_bool("autonomy", "overflow_apply"):
        return None
    from juno.adapters import moveio, overflowio  # late: heavy, only for this kind

    extra: dict[str, object] = {
        "actor": autonomy.ACTOR,
        "run": p.run,
        "auto_kind": "overflow",
        "candidate": item["id"],
    }
    proof = gate.auto_evidence("overflow", item)
    try:
        res, _ = overflowio.apply(p.cfg, p.seg, item, proof, extra, engine=True)
    except moveio.Stopped as error:
        store.log_error(p.cfg, "autosettle", error)
        if not error.left:
            raise
        p.counts["overflow"] = p.counts.get("overflow", 0) + 1  # the start line names the run
        p.left -= 1
        return HELD
    if not res.changed:
        return None
    p.counts["overflow"] = p.counts.get("overflow", 0) + 1
    p.left -= 1
    return HELD if item.get("groups") else WROTE


def learn_pref(p: Pass, item: Item) -> str | None:
    """A rule candidate quoting a sentence the user typed becomes a learned preference (CONTEXT
    only, adapters/prefsio.py); it never becomes a rule here."""
    return LEARNED if p.learner is not None and p.learner.learn(item) else None


def rule_kind(item: Item) -> str:
    if candidates.is_staged(item):
        return "staged"
    if candidates.is_triggers(item):
        return "triggers"
    if candidates.is_overflow(item):
        return "overflow"
    if candidates.is_guard(item):
        return "guard"  # no handler: only the user makes a guard active
    return "import" if candidates.in_import_batch(item) else "prefs"


def sweep(
    p: Pass, queue: queues.Queue, handlers: dict[str, Handler], kind: Callable[[Item], str]
) -> None:
    """Settle the pending items of the wanted kinds of one queue, oldest first."""
    wanted = {k: h for k, h in handlers.items() if k in p.kinds}
    if not wanted or p.spent():
        return
    lock = os.path.join(p.cfg.state, "vault.lock")
    with queues.locked(p.cfg, queue, LOCK_SECONDS):
        items = queues.read(p.cfg, queue)
        changed = False
        try:
            with fs.locked(lock, LOCK_SECONDS):
                for item in items:
                    if p.spent():
                        break
                    handler = wanted.get(kind(item))
                    if item.get("status") != "pending" or handler is None:
                        continue
                    try:
                        outcome = handler(p, item)
                    except Refused:
                        continue
                    except OSError:
                        raise
                    except Exception as exc:
                        store.log_error(p.cfg, "autosettle", exc)
                        continue
                    if outcome == HELD:
                        changed = True
                    elif outcome:
                        done = "closed" if queue is queues.THREADS else "accepted"
                        done = LEARNED if outcome == LEARNED else done
                        queues.mark([item], done)
                        run = p.learner.run if outcome == LEARNED and p.learner else p.run
                        item.update(by=autonomy.ACTOR, run=run)
                        changed = True
        finally:
            if changed:
                queues.write(p.cfg, queue, items)


def refusal(cfg: config.Config, seg: Segment) -> str | None:
    env = cfg.env
    if not cfg.get_bool("autonomy", "auto"):
        return "[autonomy] auto is off"
    if env.get("JUNO_DISABLE") == "1" or not envmod.is_interactive(env):
        return "not an interactive session"
    if envmod.agent_context(env):
        return "agent context"
    if seg.sid.startswith("job-") or seg.nosave or seg.private:
        return "a job, [nosave] or private segment"
    return None


def run_pass(cfg: config.Config, seg: Segment) -> Pass | None:
    """Settle what qualifies; the pass when it wrote something, else None. Never raises for a
    busy lock or an unreadable queue: that work waits for the next start."""
    if refusal(cfg, seg):
        return None
    kinds = autonomy.enabled_kinds(True, cfg.get_list("autonomy", "kinds"))
    p = Pass(cfg, seg, autonomy.run_id(), kinds, time.monotonic() + BUDGET_SECONDS)
    p.learner = prefsio.Learner(cfg, seg)
    plan: list[tuple[queues.Queue, dict[str, Handler], Callable[[Item], str]]] = [
        (queues.SELF, {"import": import_self}, lambda _: "import"),
        (queues.THREADS, {"threads": thread}, lambda _: "threads"),
        (queues.RULES, {"triggers": triggers}, rule_kind),
        (queues.RULES, {"staged": staged_write}, rule_kind),
        (queues.RULES, {"overflow": overflow_move}, rule_kind),
        (queues.RULES, {"prefs": learn_pref}, rule_kind),
    ]
    for queue, handlers, kind in plan:
        try:
            sweep(p, queue, handlers, kind)
        except queues.QueueError, TimeoutError:
            continue
        except OSError as exc:
            store.log_error(cfg, "autosettle", exc)
            break
    return p if p.total or (p.learner and p.learner.new) else None


def status_field(p: Pass) -> dict[str, Any]:
    return autonomy.status_field(p.total, p.run, p.counts)
