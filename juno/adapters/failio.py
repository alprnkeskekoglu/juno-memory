"""Pitfalls delivered with a failed call (#126): the ones whose `error:` pattern matches its text.

They have a marker of their own per session and agent, so a pitfall shown earlier in the session
is shown once more when its failure happens, parallel failures show it once, and a subagent uses
up nothing of the main session. The error text can hold secrets: it is matched in memory and
nothing of it is stored."""

from typing import Any

from juno import config
from juno.adapters import firesio, itemgate, patternrun, store, topicsio
from juno.adapters.vaultview import DiskVault
from juno.core import patterns, topics

HOOK = "PostToolUseFailure"
SHOWN = 2
MARKER = "fail-"
TRIGGER = "error pattern"
RAN = "Exit code"  # how the error of a command that did run starts


def matching(cfg: config.Config, error: str, denied: bool) -> list[topics.Entry]:
    """The pitfalls whose pattern matches, most specific first (the longest own text). A denied
    permission is no mistake of the command: only a pattern that names one matches it."""
    found: list[topics.Entry] = []
    budget = patternrun.Budget()
    slow: list[str] = []
    for entry in topicsio.index(cfg):
        pattern = entry[5] if len(entry) > 5 else ""
        if not pattern or (denied and not patterns.for_denials(pattern)):
            continue
        try:
            hit = budget.found(pattern, error)
        except patternrun.TooSlow:
            slow.append(str(entry[0]))
            continue
        if hit:
            found.append(entry)
    if slow:
        note = patternrun.TooSlow(f"{len(slow)} error patterns not checked in time")
        store.log_error(cfg, f"error-pattern {slow[0]}", note)
    return sorted(found, key=lambda e: (-patterns.literal_chars(e[5]), -len(e[5])))


def deliver(cfg: config.Config, payload: dict[str, Any], kind: str) -> str:
    """The CONTEXT block for a failed call, or "". `kind`: the handler's error class."""
    error = payload.get("error")
    if not isinstance(error, str) or not error.strip():
        return ""
    denied = kind == "denied" and not error.lstrip().startswith(RAN)
    hits = matching(cfg, error, denied)
    if not hits:
        return ""
    sid, agent = payload.get("session_id"), payload.get("agent_id")
    every, found = hits, {h[0]: [TRIGGER] for h in hits}
    hits = topicsio.failing_open(
        cfg, "screen", lambda: itemgate.screen(cfg, sid, agent, every, found, HOOK), every
    )
    none: dict[str, Any] = {}
    marks = topicsio.failing_open(cfg, "marks", lambda: itemgate.marks(cfg, hits), none)
    cwd = payload.get("cwd")
    shown = 0

    def claim(name: str) -> bool:
        nonlocal shown
        path = topicsio.marker(cfg, sid, agent, MARKER + name) if shown < SHOWN else None
        if path is None or not topicsio.claim(path):
            return False
        shown += 1
        firesio.record(
            cfg,
            name,
            TRIGGER,
            "subagent" if agent else "main",
            str(sid),
            hook=HOOK,
            agent_id=str(agent or ""),
            cwd=cwd if isinstance(cwd, str) else "",
        )
        return True

    budget = cfg.get_int("caps", "hook_output_chars")
    text = topics.render(DiskVault(cfg), hits, claim, budget, marks=marks)
    topicsio.failing_open(cfg, "note_shown", lambda: itemgate.note_shown(cfg, sid, text), None)
    return text
