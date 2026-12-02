from typing import Any

from juno import config, hookcore
from juno.adapters import cardjob, voiceio
from juno.handlers.common import main_session


def handle(payload: dict[str, Any], cfg: config.Config) -> dict[str, Any] | None:
    if not main_session(payload):
        return None
    voiceio.on_session_end(cfg, payload.get("session_id"))
    cardjob.on_session_end(cfg, payload, hookcore.started())
    return None
