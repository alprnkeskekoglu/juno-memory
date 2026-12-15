"""Autonomy (spec 12.15): which pending approvals Juno settles itself, and how it says so.

Kinds: `triggers` (knowledge trigger proposals), `import` (native-memory candidates), `threads`
(thread close suggestions), `staged` (refused writes whose evidence was already anchored: refused
for the run cap or a busy vault), `prefs` (a rule candidate quoting a sentence the user typed is
noted as a learned preference, CONTEXT only), `promote` (a preference the user was shown and
kept becomes a rule) and `overflow` (the Gotchas lines a repo pack cuts move into triggered
knowledge files, #85). `backfill` is a name only: its queue does not exist yet. A rule candidate
is never accepted as a rule directly: the user is asked, or it goes through `prefs` first."""

import os
import re
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from juno.core import fold

KINDS = (
    "triggers",
    "import",
    "threads",
    "staged",
    "prefs",
    "promote",
    "backfill",
    "procedures",
    "overflow",
)
SETTLED = ("triggers", "import", "threads", "staged", "prefs", "promote", "overflow")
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


def verbatim(quote: str, typed: Mapping[str, str], pid: str, preset: str) -> bool:
    """The folded quote is part of the prompt the user typed that `pid` (8 chars) names."""
    folded = fold.fold(quote, preset)
    return bool(folded) and any(
        folded in fold.fold(text, preset) for p, text in typed.items() if p[:8] == pid
    )


def status_field(count: int, run: str, counts: Mapping[str, int]) -> dict[str, Any]:
    return {"n": count, "run": run, "kinds": {k: v for k, v in counts.items() if v}}


def merge_status(auto: Mapping[str, Any], counts: Mapping[str, int], run: str) -> dict[str, Any]:
    """The status field with the learned and promoted preferences of the start added."""
    more = {k: v for k, v in counts.items() if v}
    if not more:
        return dict(auto)
    kinds = {**(auto.get("kinds") or {}), **more}
    return {
        "n": int(auto.get("n") or 0) + sum(more.values()),
        "run": auto.get("run") or run,
        "kinds": kinds,
    }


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
