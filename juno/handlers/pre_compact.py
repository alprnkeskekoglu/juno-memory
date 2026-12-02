from typing import Any

from juno import config, hookcore
from juno.adapters import cardjob


def handle(payload: dict[str, Any], cfg: config.Config) -> dict[str, Any] | None:
    cardjob.on_compact(cfg, payload, hookcore.started())
    return None
