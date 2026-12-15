"""Doctor checks over the card run and session-end decision logs."""

import time
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from juno.core import sessionkey

Check = tuple[str, str, str]


def seg8(sid: object) -> str:
    """The card segment id of a logged session id, `-` when the row has none."""
    return sessionkey.seg8(sid) if sessionkey.key(sid) else "-"


def number(value: object) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def card_run_checks(rows: Sequence[Mapping[str, Any]], mode: str, now: float) -> list[Check]:
    recent = [r for r in rows if now - number(r.get("t")) <= 7 * 86400]
    if not recent:
        return [("INFO", "card runs", f"no card runs in the last 7 days (handoff mode {mode})")]
    failed = [r for r in recent if r.get("status") == "failed"]
    ok = sum(1 for r in recent if r.get("status") == "ok")
    cost = sum(number(r.get("cost_usd")) for r in recent)
    text = (
        f"card runs (7 days, handoff mode {mode}): {ok} ok, {len(failed)} failed, "
        f"{len(recent) - ok - len(failed)} skipped, ${cost:.2f}"
    )
    out: list[Check] = [("WARN" if failed else "PASS", "card runs", text)]
    for row in failed[-3:]:
        stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(number(row.get("t"))))
        out.append(
            (
                "WARN",
                "card runs",
                f"card run {seg8(row.get('sid'))} failed at {stamp}: {row.get('error') or '-'}"
                + (f'; rejected draft: "{row["rejected"]}"' if row.get("rejected") else ""),
            )
        )
    return out


def session_end_checks(rows: Sequence[Mapping[str, Any]], now: float, last: int = 3) -> list[Check]:
    if not rows:
        return [("INFO", "session end", "no session-end card decisions recorded yet")]
    recent = [r for r in rows if now - number(r.get("t")) <= 7 * 86400]
    launched = [r for r in recent if r.get("decision") in ("launched", "stubbed")]
    failed = [r for r in recent if r.get("decision") == "failed"]
    skipped = Counter(str(r.get("reason")) for r in recent if r.get("decision") == "skipped")
    why = ", ".join(f"{n} {reason}" for reason, n in skipped.most_common(3)) or "none"
    out: list[Check] = [
        (
            "WARN" if failed else "INFO",
            "session end",
            f"card decisions (7 days): {len(launched)} launched or stubbed, "
            f"{sum(skipped.values())} skipped ({why}), {len(failed)} failed",
        )
    ]
    for row in [r for r in rows if r.get("decision") in ("skipped", "failed")][-last:]:
        stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(number(row.get("t"))))
        counts = ", ".join(f"{k} {int(number(row.get(k)))}" for k in ("tools", "turns", "edits"))
        out.append(
            (
                "WARN" if row.get("decision") == "failed" else "INFO",
                "session end",
                f"{seg8(row.get('sid'))} {row.get('decision')} at {stamp}: "
                f"{row.get('reason')}" + (f" ({counts})" if "tools" in row else ""),
            )
        )
    return out
