"""Why session-end learning dropped what the model proposed: Juno sees its own learning stall.

The local vault and a 512-note work vault both held zero procedures, and the only trace of why
was a `dropped:unanchored` buried in `cards/runs.jsonl`. This check counts the drop reasons per
kind over 7 days and warns when a kind keeps proposing and never writes.
"""

from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from juno.core import procfmt
from juno.core.doctor_runs import number as num
from juno.core.proccurate import Repeats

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
                "skill folders Juno did not write, or that are links, block these procedures: "
                + ", ".join(f"juno-{s}" for s in skipped),
            )
        )
    return out


SCRIPT_STATES = {
    "changed": "is not the one you accepted",
    "stale": "was written for steps that have changed",
    "missing": "is gone from the vault",
    "stray": "is named by no procedure",
    "unaccepted": "was not accepted on this machine",
}


def script_checks(problems: Mapping[str, str], drift: Collection[str]) -> list[Check]:
    """Scripts in the vault that are not exported (#133), and exported ones that somebody changed
    in the skill folder in the last days."""
    out: list[Check] = [
        (
            "WARN",
            "procedure scripts",
            f"procedures/{slug}.py {SCRIPT_STATES[state]}; not exported: "
            f'`juno procedures script {slug} --remove --evidence "<your words>"` clears it, '
            "without --remove it shows a draft to accept",
        )
        for slug, state in sorted(problems.items())
        if state in SCRIPT_STATES
    ]
    out += [
        (
            "WARN",
            "procedure scripts",
            f"procedures/{slug}.py is a link, which Juno never follows; not exported: delete the "
            "link yourself",
        )
        for slug, state in sorted(problems.items())
        if state == "linked"
    ]
    if drift:
        out.append(
            (
                "WARN",
                "procedure scripts",
                "changed in the skill folder and put back, the changed copy is in the state "
                f"folder under backups/skills: {', '.join(sorted(drift))}",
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


def propose_checks(propose: Mapping[str, Repeats], live: Collection[str] = ()) -> list[Check]:
    """Procedures that only repeat another skill (#130): the user archives them, Juno does not.
    The archived file names the skill (#82), unless a live procedure has that name: it would be
    taken as the file the session end updates."""
    return [
        (
            "INFO",
            "procedures",
            f"procedures/{slug}.md repeats another skill ({same.why}); set it aside with "
            f"`juno procedures archive {slug} --reason copy "
            + ("" if same.skill in live else f"--covered-by {same.skill} ")
            + '--evidence "<your words>"`',
        )
        for slug, same in sorted(propose.items())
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


SHOWN = 10


def files_of(slugs: Sequence[str]) -> str:
    more = f" and {len(slugs) - SHOWN} more" if len(slugs) > SHOWN else ""
    return ", ".join(f"procedures/{s}.md" for s in slugs[:SHOWN]) + more


def unexplained_checks(slugs: Sequence[str]) -> list[Check]:
    """Files archived before an archive had a reason (#82): they count as copies until reviewed."""
    if not slugs:
        return []
    return [
        (
            "INFO",
            "procedures",
            "archived with no reason, so the session end treats an alike flow as a copy and does "
            f"not write it: {files_of(slugs)}; confirm with juno procedures archive <slug>... "
            "--reason copy (other: it may be written again)",
        )
    ]


def blocked_checks(
    rows: Sequence[Mapping[str, Any]], archived: Mapping[str, str], now: float
) -> list[Check]:
    """The flows of the last 7 days an archived file held back, while it still does. `archived`:
    slug -> reason of the archived files."""
    logged = [r["archived_copy"] for r in rows if now - num(r.get("t")) <= WINDOW
              and isinstance(r.get("archived_copy"), dict)]  # fmt: skip
    held = Counter(str(x.get("archived")) for x in logged)
    names = [s for s in sorted(held) if archived.get(s) in ("copy", "obsolete")]
    if not names:
        return []
    return [
        (
            "INFO",
            "learning drops",
            f"not written at session end, copies of archived files: {files_of(names)}; "
            "juno procedures restore <slug> brings one back",
        )
    ]


def covered_checks(
    rows: Sequence[Mapping[str, Any]], live: Collection[str], now: float
) -> list[Check]:
    """The flows of the last 7 days an installed skill covers (#131), until they are written."""
    logged = [r.get("covered_by") for r in rows if now - num(r.get("t")) <= WINDOW]
    found = {
        f"procedures/{c.get('slug')}.md ({c.get('skill')})"
        for c in logged
        if isinstance(c, dict) and c.get("slug") not in live
    }
    if not found:
        return []
    return [
        (
            "INFO",
            "learning drops",
            f"not written, an installed skill covers the flow: {', '.join(sorted(found))}; "
            "/juno:learn writes it all the same",
        )
    ]


def candidate_checks(count: int) -> list[Check]:
    if not count:
        return []
    return [
        (
            "INFO",
            "procedures",
            f"{count} flows wait to repeat on another day before they become procedures; "
            "juno procedures candidates lists them",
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
            elif status == procfmt.CANDIDATE and counts:
                proposed[kind] -= int(num(counts.get(kind)))
            elif status.startswith("dropped:"):
                reason = status.split(":", 1)[1]
                drops.setdefault(kind, Counter())[reason] += 1
                if reason in procfmt.SETTLED and counts:
                    proposed[kind] -= int(num(counts.get(kind)))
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
