from typing import Any

from juno import config
from juno.adapters import agentcalls


def handle(payload: dict[str, Any], cfg: config.Config) -> dict[str, Any] | None:
    """Release the stopped subagent's call markers. Prints nothing: on SubagentStop any
    output (a decision or additionalContext) would keep the subagent running."""
    agentcalls.release(cfg, payload)
    return None
