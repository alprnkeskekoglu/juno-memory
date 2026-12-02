"""Autonomy (spec 12.15): which pending approvals Juno settles itself, and how it says so.

Kinds: `triggers` (knowledge trigger proposals), `import` (native-memory candidates), `threads`
(thread close suggestions), `staged` (refused writes whose evidence was already anchored: refused
for the run cap or a busy vault). `backfill` is a name only: its queue does not exist yet.
Rule candidates are never settled automatically: the user is always asked."""

import os
import re
from collections.abc import Collection, Mapping, Sequence
from typing import Any

KINDS = ("triggers", "import", "threads", "staged", "backfill")
SETTLED = ("triggers", "import", "threads", "staged")
ACTOR = "auto"
RUN_PREFIX = "auto-"
EVIDENCE_PREFIX = "auto:"
EVIDENCE_RE = re.compile(r"^auto:[a-z_]+:[rst][0-9a-f]{6}$")
PER_PASS = 40


def run_id() -> str:
    return RUN_PREFIX + os.urandom(4).hex()


def enabled_kinds(auto: bool, listed: Collection[str]) -> tuple[str, ...]:
    return tuple(k for k in SETTLED if auto and k in listed)


def evidence(kind: str, cid: str) -> str:
    text = f"{EVIDENCE_PREFIX}{kind}:{cid}"
    if kind not in KINDS or not EVIDENCE_RE.match(text):
        raise ValueError(f"not an automatic settling: {text!r}")
    return text


def status_field(count: int, run: str, counts: Mapping[str, int]) -> dict[str, Any]:
    return {"n": count, "run": run, "kinds": {k: v for k, v in counts.items() if v}}


def notice(auto: Mapping[str, Any] | None) -> str:
    if not auto or not auto.get("n"):
        return ""
    kinds = ", ".join(f"{k} {v}" for k, v in sorted((auto.get("kinds") or {}).items()))
    return (
        f"Juno settled {auto['n']} pending approvals on its own at this start ({kinds}) under "
        "[autonomy]; the user was not asked. In your first reply, tell the user in one line what "
        f"was settled and that `juno undo --run {auto['run']}` reverts it (`juno writes --last` "
        "lists the writes)."
    )


def settled_counts(records: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, int]] | None:
    """Per kind: automatic writes of the week and how many of them were undone."""
    found: dict[str, dict[str, int]] = {}
    for rec in records:
        kind = rec.get("auto_kind")
        if isinstance(kind, str):
            seen = found.setdefault(kind, {"settled": 0, "undone": 0})
            seen["undone" if rec.get("verb") == "undo" else "settled"] += 1
    return found or None
