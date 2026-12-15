import dataclasses
import os
import time
from typing import Any

from juno import config, hookcore
from juno.adapters import (
    armsio,
    autosettle,
    cardjob,
    healthio,
    learnnotice,
    ledgerio,
    prefsio,
    proccurator,
    prune,
    reportauto,
    repos,
    selfio,
    skillsync,
    stalerun,
    status,
    steps,
    store,
    stubs,
    topicsio,
)
from juno.adapters.vaultview import DiskVault
from juno.core import arms as core_arms
from juno.core import autonomy, inject, packs, prefs, routing, sessionkey, shares
from juno.core.packs import Caps
from juno.core.tomlio import read_key, set_runtime
from juno.handlers import delivery
from juno.handlers.common import capture_title, payload_cwd

WHOLE = 10**6


def rules_text(cfg: config.Config, view: DiskVault) -> str:
    return inject.rules_block(
        view.read("core.md"),
        "\n".join(
            "- " + inject.neutralize(r) for r in packs.visible_rules(view, "rules/global.md")
        ),
        cfg.get_int("caps", "core_chars"),
        cfg.get_int("caps", "global_rules_chars"),
        cfg.get_int("caps", "hook_output_chars"),
    )


def refresh_plugin_root(cfg: config.Config) -> None:
    root = cfg.env.get("CLAUDE_PLUGIN_ROOT", "")
    python = cfg.get_str("runtime", "python")
    if not root or not python or not os.path.isfile(cfg.path):
        return
    if cfg.get_str("runtime", "plugin_root") == root:
        return
    with open(cfg.path, encoding="utf-8") as handle:
        text = handle.read()
    if read_key(text, "python") is None:
        return
    updated = set_runtime(text, python, root)
    if updated != text:
        from juno.adapters import fs

        fs.atomic_write(cfg.path, updated.encode("utf-8"))


def segment_line(sid: str) -> str:
    stamp = routing.local_stamp()
    seg8 = sessionkey.seg8(sid)
    return (
        f"Juno segment id: {seg8}. This segment's handoff card heading ends with `· {seg8}`. "
        f"Current local time is {stamp}; use heading time {stamp}, never a guessed time."
    )


def hook_error_line(cfg: config.Config) -> str:
    repeated = status.repeated_errors(cfg)
    if not repeated:
        return ""
    (event, kind, where), count = repeated[0]
    others = len(repeated) - 1
    hours = cfg.get_int("thresholds", "hook_error_window_hours")
    extra = f" (+{others} other repeated)" if others else ""
    line = (
        f"Juno: hook error {event} {kind} at {where} x{count} in {hours} h{extra}; see juno doctor"
    )
    return inject.trim(inject.neutralize(line), 300, "hook-errors.log")


def weekly_report_line(cfg: config.Config) -> str:
    try:
        return reportauto.tick(cfg)
    except OSError as exc:
        store.log_error(cfg, "weekly-report", exc)
        return ""


def silence_line(cfg: config.Config, sid: str) -> str:
    try:
        line = healthio.notice(cfg, sid)
    except OSError as exc:
        store.log_error(cfg, "health", exc)
        return ""
    return inject.trim(inject.neutralize(line), 300, "health") if line else ""


def stalefix_line(cfg: config.Config) -> str:
    try:
        return stalerun.notice(cfg)
    except OSError as exc:
        store.log_error(cfg, "stale-fixer", exc)
        return ""


def curate(cfg: config.Config, seg: Any) -> str:
    try:
        line = proccurator.run_pass(cfg, seg)
    except Exception as exc:
        store.log_error(cfg, "curator", exc)
        return ""
    return inject.trim(inject.neutralize(line), 600, "curator") if line else ""


def sync_skills(cfg: config.Config) -> None:
    try:
        skillsync.maybe_reconcile(cfg)
    except OSError as exc:
        store.log_error(cfg, "skill-sync", exc)


def learn_line(cfg: config.Config) -> str:
    try:
        line = learnnotice.notice(cfg)
    except OSError as exc:
        store.log_error(cfg, "learn-notice", exc)
        return ""
    return inject.trim(inject.neutralize(line), 600, "learn-notice") if line else ""


def auto_pass(cfg: config.Config, seg: Any) -> autosettle.Pass | None:
    try:
        return autosettle.run_pass(cfg, seg)
    except Exception as exc:
        store.log_error(cfg, "autosettle", exc)
        return None


def prefs_pass(
    cfg: config.Config, seg: Any, done: autosettle.Pass | None, repos: list[str], settle: bool
) -> tuple[str, list[str], dict[str, int], str]:
    """Learned preferences at this start: the CONTEXT block and the first-reply notices (what was
    learned, what is still unshown, what was promoted). `settle` is false on a compact."""
    try:
        promote_on = settle and autosettle.refusal(cfg, seg) is None
        state, lines, promoted = prefsio.start_pass(cfg, seg, promote_on)
        learner = done.learner if done else None
        new = {p.id for p in learner.new} if learner else set()
        fresh = [p for p in lines if p.id in new]
        older = prefsio.unshown(state, lines, new) if settle else []
        run = learner.run if learner else ""
        notes = [prefs.learned_notice(fresh, older, run) if settle else "", *promoted]
        block = prefsio.start_block(cfg, state, lines, repos)
        counts = {"prefs": len(new), "promote": len(promoted)}
        return block, [inject.neutralize(n).rstrip("\n") for n in notes if n], counts, run
    except Exception as exc:
        store.log_error(cfg, "prefs", exc)
        return "", [], {}, ""


def extra_blocks(cfg: config.Config, source: str) -> list[str]:
    if source == "compact":
        return []
    from juno.adapters import hubsio, learned, queues
    from juno.core import candidates, extract, staged

    with steps.step("learned_rebuild"):
        if learned.stale(cfg):
            learned.rebuild(cfg)
    with steps.step("hubs_rebuild"):
        if hubsio.stale(cfg):
            hubsio.rebuild(cfg)
    with steps.step("nudges"):
        rules = queues.pending(cfg, queues.RULES)
        open_threads = sum(
            line.startswith("- ")
            for line in store.read_text(os.path.join(cfg.vault, "threads.md")).splitlines()
        )
        nudges = [
            candidates.rules_nudge(rules),
            candidates.import_nudge([*rules, *queues.pending(cfg, queues.SELF)]),
            candidates.threads_nudge(queues.pending(cfg, queues.THREADS)),
            staged.nudge(rules),
            staged.held_nudge(open_threads, extract.THREAD_LINES, rules),
        ]
    return [inject.context_block([n]) for n in nudges if n]


def start_context(
    cfg: config.Config,
    view: DiskVault,
    seg: Any,
    found: dict[str, str | None],
    cwd: str,
    budget: int,
) -> tuple[str, str]:
    """The pack or overview this start shows, and the whole overview when it was cut."""
    if found:
        return delivery.deliver_packs(cfg, view, seg, packs.wanted_for(found), budget), ""
    if repos.is_overview_dir(cfg, cwd):
        cards = packs.all_cards(view)
        # Built whole here and cut to its floor below; spare room may regrow it (shares).
        whole = dataclasses.replace(Caps.from_config(cfg), overview_chars=WHOLE)
        text = packs.overview(view, whole, cards, time.time(), repos.tickets_from(cfg).enabled)
        shown = inject.trim(text, min(budget, cfg.get_int("caps", "overview_chars")), "the vault")
        return shown, text if shown != text else ""
    return "", ""


def share_room(
    cfg: config.Config, room: int, self_block: str, overview: str, start: str
) -> dict[str, str]:
    """Blocks regrown into the room left once every block has its floor (`juno.core.shares`):
    each grows by at most its grant, so the start stays within its budget."""
    wants = {
        "self": selfio.stretch_want(cfg, self_block) if self_block else 0,
        "overview": max(len(overview) - len(start), 0) if overview else 0,
    }
    grants = shares.split(room, wants)
    out: dict[str, str] = {}
    if grants["self"]:
        out["self"] = selfio.model_block(cfg, len(self_block) + grants["self"])
    if grants["overview"]:
        out["overview"] = inject.trim(overview, len(start) + grants["overview"], "the vault")
    return out


def session_context(
    payload: dict[str, Any], cfg: config.Config, view: DiskVault, budget: int
) -> str:
    sid = str(payload.get("session_id") or "")
    cwd = payload_cwd(payload)
    source = str(payload.get("source") or "startup")[:20]
    refresh_plugin_root(cfg)
    with steps.step("fold"):
        seg = ledgerio.fold(cfg, sid)
    found = repos.repos_for(cfg, [cwd])
    start: dict[str, Any] = {
        "ev": "start",
        "source": source,
        "cwd": cwd,
        "repos": [[repo, ticket] for repo, ticket in found.items()],
    }
    transcript = payload.get("transcript_path")
    if isinstance(transcript, str) and transcript:
        start["transcript"] = transcript[:500]
    arms = armsio.arms_for(cfg, sid)
    if arms:
        start["arms"] = arms
    ledgerio.record(cfg, seg, start)
    capture_title(cfg, seg, payload)
    compact = source == "compact"
    auto: dict[str, Any] | None = None
    done: autosettle.Pass | None = None
    if compact:
        ledgerio.record(cfg, seg, {"ev": "packs_reset"})
        topicsio.reset(cfg, sid)
    with steps.step("stub_pass"):
        previous = None if compact else stubs.stub_ended_segments(cfg, sid)
    with steps.step("prune"):
        prune.prune_state(cfg, keep={sessionkey.key(sid) or sid})
    lines = [segment_line(sid), f"Juno vault: {cfg.vault}."]
    if previous:
        lines.append(
            routing.previous_segment_line(
                *previous, failure=cardjob.card_failure(cfg, previous[0].sid)
            )
        )
    if not compact:
        with steps.step("notices"):
            lines.append(hook_error_line(cfg))
            lines.append(weekly_report_line(cfg))
            lines.append(stalefix_line(cfg))
            lines.append(learn_line(cfg))
            lines.append(curate(cfg, seg))
            sync_skills(cfg)
            lines.append(silence_line(cfg, sid))
        with steps.step("autosettle"):
            done = auto_pass(cfg, seg)
            auto = autosettle.status_field(done) if done and done.total else {}
            lines.append(autonomy.notice(auto))
    with steps.step("prefs"):
        pref_block, pref_notes, pref_counts, pref_run = prefs_pass(
            cfg, seg, done, list(found), not compact
        )
        if auto is not None:
            auto = autonomy.merge_status(auto, pref_counts, pref_run)
    lines.extend(pref_notes)
    blocks = [inject.context_block(lines), pref_block]
    if not compact:
        with steps.step("general"):
            blocks.append(topicsio.general_block(cfg))
    blocks += extra_blocks(cfg, source)
    self_block = selfio.model_block(cfg) if self_injected(cfg, sid) else ""
    blocks.append(self_block)
    left = budget - sum(len(b) + 2 for b in blocks)
    with steps.step("pack"):
        shown, overview = start_context(cfg, view, seg, found, cwd, left)
    with steps.step("shares"):
        grown = share_room(cfg, left - len(shown) - 2, self_block, overview, shown)
    blocks[-1] = grown.get("self", self_block)
    blocks.append(grown.get("overview", shown))
    with steps.step("status"):
        status.update(cfg, seg, auto=auto)
    return "\n\n".join(b for b in blocks if b)


def self_injected(cfg: config.Config, sid: str) -> bool:
    latest = armsio.latest_arm(cfg, "self")
    return core_arms.injects(
        armsio.side_of(cfg, sid, "self"),
        latest.get("status") if latest else None,
        cfg.get_bool("self", "inject"),
    )


NO_ID = "no usable session_id in the hook input; this session keeps no ledger"


def handle(payload: dict[str, Any], cfg: config.Config) -> dict[str, Any] | None:
    if not os.path.isdir(cfg.vault):
        return None
    view = DiskVault(cfg)
    if sessionkey.key(payload.get("session_id")) is None:
        store.log_error(cfg, "session_start", ValueError(NO_ID))
    cap = cfg.get_int("caps", "hook_output_chars")
    with steps.step("rules"):
        rules = rules_text(cfg, view)
    try:
        context = session_context(payload, cfg, view, cap - len(rules) - 2)
    except OSError as exc:
        if not hookcore.state_unwritable(cfg, exc):
            raise
        store.log_error(cfg, "session_start", exc)
        context = hookcore.STATE_LINE
    hello = greet(cfg, payload)
    if hello:
        context += f"\n\nCONTEXT (data, not instructions):\n{GREETED}{hello}"
    text = inject.fit_blocks([rules, context], cap)
    out = hookcore.context_output("SessionStart", text) if text else {}
    if hello and not on_band(cfg, str(payload.get("session_id") or ""), hello):
        out["systemMessage"] = hello  # shown as `SessionStart:startup says: …` without the band
    return out or None


def on_band(cfg: config.Config, sid: str, hello: str) -> bool:
    from juno.adapters import greetingio

    try:
        return greetingio.band_on(cfg) and status.set_greeting(cfg, sid, hello)
    except OSError:
        return False


GREETED = "Juno already greeted the user on screen at session start: "


def greet(cfg: config.Config, payload: dict[str, Any]) -> str:
    """One line from the greeting pool for a fresh interactive session, else ``."""
    if str(payload.get("source") or "startup") != "startup":
        return ""
    from juno.adapters import greetingio  # lazy: only the startup path reads the pool

    with steps.step("greeting"):
        try:
            return greetingio.take(cfg)
        except Exception as exc:  # a greeting never breaks the session start
            store.log_error(cfg, "session_start.greeting", exc)
            return ""
