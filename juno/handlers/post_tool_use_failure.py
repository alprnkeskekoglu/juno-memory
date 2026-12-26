from typing import Any

from juno import config
from juno.adapters import agentcalls, ledgerio
from juno.handlers.common import output


def error_class(payload: dict[str, Any]) -> str:
    if payload.get("is_interrupt"):
        return "interrupt"
    error = str(payload.get("error") or "").casefold()
    if "timed out" in error or "timeout" in error:
        return "timeout"
    if "permission" in error or "denied" in error:
        return "denied"
    if "exit code" in error or "exited with" in error:
        return "exit"
    return "other"


def seen_error(payload: dict[str, Any], kind: str) -> dict[str, str]:
    """The key of a failed command's error, to count how often it comes back (#119)."""
    error = payload.get("error")
    if payload.get("tool_name") != agentcalls.TOOL or not isinstance(error, str):
        return {}
    if kind == "interrupt" or (kind == "denied" and not error.lstrip().startswith("Exit code")):
        return {}
    from juno.core import errorkey  # late: only for a failed command

    key = errorkey.of(error)
    return {"err": key} if key else {}


def handle(payload: dict[str, Any], cfg: config.Config) -> dict[str, Any] | None:
    agentcalls.clear(cfg, payload)
    kind = error_class(payload)
    ledgerio.append(
        cfg,
        payload.get("session_id"),
        {
            "ev": "fail",
            "tool": str(payload.get("tool_name") or "-")[:80],
            "class": kind,
            "agent": bool(payload.get("agent_id")),
            **seen_error(payload, kind),
        },
    )
    if kind == "interrupt":
        return None
    from juno.adapters import failio  # late: matching loads the topic index

    return output(cfg, failio.HOOK, failio.deliver(cfg, payload, kind))
