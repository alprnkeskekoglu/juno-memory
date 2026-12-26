"""Doctor rows for the procedure skills Juno exports: how many, folders it did not write, and the
skill listing they add to every session against `[skills] listing_chars`; and the archived
procedures that hold a session-end flow back (#82) and the flows that wait to repeat (#131)."""

from collections.abc import Mapping, Sequence
from typing import Any

from juno import config
from juno.core import doctor_learning
from juno.core.doctor_vault import Check


def listing_checks(chars: int, listed: int, exported: int, budget: int) -> list[Check]:
    """Claude Code lists the name and description of each model-invocable skill in context (about
    1% of the context window in all); Juno keeps its own share within the budget."""
    if not exported:
        return []
    manual = exported - listed
    if chars > budget:
        return [
            (
                "WARN",
                "skills",
                f"procedure skill listing is {chars} chars, over the {budget} of "
                "[skills] listing_chars; juno procedures sync re-renders the skills to fit",
            )
        ]
    return [
        (
            "INFO",
            "skills",
            f"procedure skill listing: {chars} of {budget} chars ([skills] listing_chars), "
            f"{listed} model-invocable, {manual} by /juno-<slug> only",
        )
    ]


def skill_checks(cfg: config.Config) -> list[Check]:
    from juno.adapters import procscripts, skillsync  # late: doctor reads them only here

    data = skillsync.load(cfg)
    skipped = [str(s) for s in data.get("skipped") or []]
    export = cfg.get_bool("skills", "export")
    out = doctor_learning.skill_checks(sorted(data["skills"]), skipped, export)
    if export:
        out += listing_checks(*skillsync.listing(cfg), cfg.get_int("skills", "listing_chars"))
    out += doctor_learning.script_checks(procscripts.problems(cfg), skillsync.drift(data))
    return out


def archive_checks(
    cfg: config.Config, rows: Sequence[Mapping[str, Any]], now: float
) -> list[Check]:
    from juno.adapters import proccandio, procpool  # late: doctor reads them only here

    reasons = {slug: item.reason for slug, item in procpool.archived(cfg).items()}
    return (
        doctor_learning.unexplained_checks(procpool.unexplained(cfg))
        + doctor_learning.blocked_checks(rows, reasons, now)
        + doctor_learning.covered_checks(rows, procpool.pool(cfg), now)
        + doctor_learning.candidate_checks(len(proccandio.load(cfg, now)))
    )
