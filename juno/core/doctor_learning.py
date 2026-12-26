"""Why session-end learning dropped what the model proposed: Juno sees its own learning stall.

The local vault and a 512-note work vault both held zero procedures, and the only trace of why
was a `dropped:unanchored` buried in `cards/runs.jsonl`. This check counts the drop reasons per
kind over 7 days and warns when a kind keeps proposing and never writes.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from juno.core.doctor_runs import number as num

Check = tuple[str, str, str]
WINDOW = 7 * 86400
STALL = 3  # proposals with no write before a kind counts as stalled


def skill_checks(owned: Sequence[str], skipped: Sequence[str], export: bool) -> list[Check]:
    """Skills generated from procedures, and `juno-<slug>` folders Juno found but did not write."""
    if not export:
        return [("INFO", "skills", "procedures are not exported as skills ([skills] export off)")]
    out: list[Check] = [("PASS", "skills", f"{len(owned)} procedures exported as skills")]
    if skipped:
        out.append(
            (
                "WARN",
                "skills",
                "skill folders Juno did not write block these procedures: "
                + ", ".join(f"juno-{s}" for s in skipped),
            )
        )
    return out


def missing_checks(missing: Mapping[str, Sequence[str]]) -> list[Check]:
    """Commands a procedure runs that this machine does not have (a hint, never archived)."""
    if not missing:
        return []
    names = "; ".join(f"procedures/{s}.md: {', '.join(m)}" for s, m in sorted(missing.items()))
    return [("INFO", "procedures", f"commands not found on this machine: {names}")]


def review_checks(review: Sequence[str]) -> list[Check]:
    """Procedures whose last runs failed on the same text."""
    if not review:
        return []
    names = ", ".join(f"procedures/{s}.md" for s in sorted(review))
    return [("WARN", "procedures", f"last runs failed, fix or archive: {names}")]


def propose_checks(propose: Mapping[str, str]) -> list[Check]:
    """Procedures that only repeat another skill (#130): the user archives them, Juno does not."""
    return [
        (
            "INFO",
            "procedures",
            f"procedures/{slug}.md repeats another skill ({why}); set it aside with "
            f'`juno procedures archive {slug} --evidence "<your words>"`',
        )
        for slug, why in sorted(propose.items())
    ]


def literal_id_checks(repeated: Mapping[str, Sequence[str]]) -> list[Check]:
    """Procedures whose steps repeat a literal run id (#92), with the placeholders a rewrite
    would use. Only the slugs and names are shown, never the id."""
    if not repeated:
        return []
    names = "; ".join(
        f"procedures/{slug}.md ({', '.join(found)})" for slug, found in sorted(repeated.items())
    )
    return [
        (
            "INFO",
            "procedures",
            f"steps repeat a literal run id: {names}; rewrite them with /juno:learn (or "
            "juno procedure --slug <slug>), which writes the placeholders",
        )
    ]


def drop_checks(rows: Sequence[Mapping[str, Any]], now: float) -> list[Check]:
    recent = [r for r in rows if now - num(r.get("t")) <= WINDOW]
    drops: dict[str, Counter[str]] = {}
    proposed: Counter[str] = Counter()
    written: Counter[str] = Counter()
    for row in recent:
        sections = row.get("sections")
        if not isinstance(sections, dict):
            continue
        counts = row.get("proposed") if isinstance(row.get("proposed"), dict) else {}
        for kind, status in sections.items():
            if kind == "card" or not isinstance(status, str):
                continue
            proposed[kind] += int(num(counts.get(kind))) if counts else 0
            if status == "ok":
                written[kind] += 1
            elif status.startswith("dropped:"):
                drops.setdefault(kind, Counter())[status.split(":", 1)[1]] += 1
    if not drops:
        return [("PASS", "learning drops", "nothing proposed at session end was dropped (7 days)")]
    parts = [
        f"{kind} " + ", ".join(f"{n} {why}" for why, n in reasons.most_common())
        for kind, reasons in sorted(drops.items())
    ]
    out: list[Check] = [
        ("INFO", "learning drops", "dropped at session end (7 days): " + "; ".join(parts))
    ]
    for kind in sorted(drops):
        if proposed[kind] >= STALL and not written[kind]:
            out.append(
                (
                    "WARN",
                    "learning drops",
                    f"{kind}: {proposed[kind]} proposed in 7 days and none written "
                    f"(top reason: {drops[kind].most_common(1)[0][0]})",
                )
            )
    head = next(
        (
            str(r["procedure_dropped_head"])
            for r in reversed(recent)
            if r.get("procedure_dropped_head")
        ),
        "",
    )
    if head:
        out.append(("INFO", "learning drops", f"last dropped procedure: {head}"))
    alike = next(
        (str(r["procedure_alike"]) for r in reversed(recent) if r.get("procedure_alike")), ""
    )
    if alike:
        out.append(
            (
                "INFO",
                "learning drops",
                f"a session-end procedure ran the same commands as procedures/{alike}.md and was "
                "not written; if it is another flow, save it with /juno:learn and --new",
            )
        )
    return out
