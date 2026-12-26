import os
import shlex
import sys
from typing import Any

from juno import config
from juno.adapters import agentcalls, ledgerio, store, topicsio, voiceio
from juno.core import toolrec, vaultfmt, vaultroute
from juno.handlers.common import main_session, output, payload_cwd, tool_input


def record_ask(cfg: config.Config, payload: dict[str, Any]) -> None:
    tid = payload.get("tool_use_id")
    if not tid or not main_session(payload):
        return
    tool_in = tool_input(payload)
    clean = not any(tool_in.get(key) for key in ("answers", "annotations"))
    ledgerio.append(
        cfg, payload.get("session_id"), {"ev": "ask", "tid": str(tid)[:64], "clean": clean}
    )


STATE_GUARDED = (
    "ledgers",
    "cards",
    "agent-calls",
    "writes.jsonl",
    "prefs",
    "judge",
    "evidence",
    "guard",
)
GUARDS_FILE = "guards.json"


def deny(reason: str) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def generated_skill(cfg: config.Config, real: str) -> bool:
    """Inside a `juno-*` skill folder Juno wrote; the manifest is read only for such a path."""
    prefix = os.path.join(os.path.realpath(cfg.claude_dir), "skills", "juno-")
    if not real.startswith(prefix):
        return False
    from juno.adapters import skillsync  # late: most tool calls never get here

    return skillsync.owns(cfg, real)


def vault_refusal(cfg: config.Config, payload: dict[str, Any]) -> dict[str, Any] | None:
    path = toolrec.write_target(tool_input(payload))
    if not path:
        return None
    state: list[str] | None = None
    real = ""
    try:
        real = store.resolve(path, payload_cwd(payload))
        parts = store.vault_rel(cfg, real)
        state = store.parts_under(real, cfg.state)
    except ValueError:
        parts = []
    tool = payload["tool_name"]
    if parts is None and real and generated_skill(cfg, real):
        return deny(
            f"Juno: refused: {tool} does not change a skill Juno generated from a procedure; "
            "change the procedure with `juno procedure --slug <slug>` and the skill follows."
        )
    if state and state[0].casefold().startswith(STATE_GUARDED):
        return deny(
            f"Juno: refused: {tool} does not change Juno's own state ({state[0]}); "
            "ledgers, cards, agent-calls, guards and the write log are written by Juno only."
        )
    if parts is None:
        return None
    rel = "/".join(parts)
    hint = vaultroute.hint_for(vaultfmt.kind_of(rel) if rel else "")
    fix = shlex.quote(rel) if rel else "<file>"
    return deny(
        f"Juno: refused: {rel or 'the vault'} is changed with a juno verb, not {tool}: "
        f"use `{hint}` (an existing line: `juno fix {fix}:<line>`); see core.md."
    )


def ask_guards(cfg: config.Config, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """(the denial of a command a guard matches, else what to say about it) (#119). A guard that
    fails lets the command run."""
    if payload.get("tool_name") != agentcalls.TOOL:
        return None, ""
    if not os.path.exists(os.path.join(cfg.state, GUARDS_FILE)):
        return None, ""
    try:
        from juno.adapters import guardio  # late: only with an accepted guard

        found = guardio.check(cfg, payload)
    except Exception as exc:
        sys.stderr.write(f"Juno: guards skipped ({type(exc).__name__}); the command runs\n")
        return None, ""
    return (deny(found.denied) if found.denied else None), found.context


def handle(payload: dict[str, Any], cfg: config.Config) -> dict[str, Any] | None:
    tool = payload.get("tool_name")
    stopped, lesson = ask_guards(cfg, payload)  # first: a denied call leaves no marker behind
    if stopped:
        return stopped
    if not agentcalls.mark(cfg, payload):
        return deny(
            "Juno: refused: this subagent call cannot be recorded in the state dir, "
            "so Juno cannot tell the main session's writes from it."
        )
    if tool == toolrec.ASK_TOOL:
        record_ask(cfg, payload)
    elif tool in toolrec.WRITE_TOOLS:
        refusal = vault_refusal(cfg, payload)
        if refusal:
            return refusal
    cap = cfg.get_int("caps", "hook_output_chars")
    voice = voiceio.pre_tool(cfg, payload, tool_input(payload))
    first = "\n\n".join(t for t in (lesson, voice) if t)
    text = topicsio.for_tool(cfg, payload, cap - len(first) - 2 if first else cap)
    return output(cfg, "PreToolUse", "\n\n".join(t for t in (first, text) if t))
