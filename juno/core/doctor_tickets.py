"""Doctor line: one ticket on a large share of the recent cards (#118).

INFO on purpose: a month of work on one ticket looks the same as a checkout forgotten on its
branch, so nothing here is known to be wrong and there is nothing to clear."""

import time
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from juno.core.detect import Tickets

Check = tuple[str, str, str]
DAYS = 30
MIN_CARDS = 12
SHARE = 0.25


def share_checks(cards: Sequence[Mapping[str, Any]], tickets: Tickets, now: float) -> list[Check]:
    if not tickets.enabled:
        return []
    since = time.strftime("%Y-%m-%d", time.localtime(now - DAYS * 86400))
    recent: dict[str, set[str]] = {}  # a segment counts once, whatever files hold its card
    for card in cards:
        if str(card["time"]) >= since:
            listed = ", ".join([str(card.get("key")), *(card.get("tickets") or [])])
            recent.setdefault(str(card["seg"]), set()).update(tickets.find(listed))
    counts = Counter(key for keys in recent.values() for key in keys)
    top = [(k, n) for k, n in counts.most_common() if n > SHARE * len(recent)]
    if len(recent) < MIN_CARDS or not top:
        return []
    shown = ", ".join(f"{k} on {n} ({100 * n // len(recent)}%)" for k, n in top)
    return [
        (
            "INFO",
            "ticket share",
            f"{shown} of the {len(recent)} cards of the last {DAYS} days; unless that is one long "
            "piece of work, look for a shared checkout that stayed on the ticket's branch",
        )
    ]
