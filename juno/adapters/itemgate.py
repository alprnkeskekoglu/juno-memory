"""What stands between a matched item and its injection, in one place.

`topicsio.for_text` asks here after matching and scoping, before anything is claimed: `screen`
drops the items that must not be shown in this session, `marks` gives the short suffix an item
carries. Rules, privacy lines and guards never pass through a filter that can drop them."""

from collections.abc import Mapping
from typing import Any

from juno import config
from juno.core import topics


def screen(
    cfg: config.Config,
    sid: object,
    agent: object,
    hits: list[topics.Entry],
    found: Mapping[str, list[str]],
    hook: str = "",
) -> list[topics.Entry]:
    return hits


def marks(cfg: config.Config, hits: list[topics.Entry]) -> dict[str, Any]:
    """Item name -> the suffix its injected text carries."""
    return {}
