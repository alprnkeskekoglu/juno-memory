"""Doctor checks of the SessionStart output (avenoxai/avenoxbeyin#1318, #1288, #1239).

`rules size` counts only RULES; these measure what is left for CONTEXT. `rules caps` checks the
two rule caps against the hook cap; `start fit` renders the real start for the current folder
without side effects (`session_start.dry_start`) and names each block kept whole, cut or dropped.
"""

import os

from juno import config
from juno.core import inject
from juno.core.doctor_vault import Check

WARNED = ("cut", "dropped")


def rules_caps_check(cfg: config.Config) -> list[Check]:
    core = cfg.get_int("caps", "core_chars")
    glob = cfg.get_int("caps", "global_rules_chars")
    cap = cfg.get_int("caps", "hook_output_chars")
    need = inject.RULES_OVERHEAD + inject.CONTEXT_MIN
    over = core + glob + need - cap
    detail = (
        f"core_chars {core} + global_rules_chars {glob} + {need} for the RULES headings and the "
        f"CONTEXT head lines"
    )
    if over > 0:
        return [
            (
                "WARN",
                "rules caps",
                f"{detail} exceed hook_output_chars {cap} by {over}; rule files at their caps "
                "are cut at session start to keep the segment id line. Lower core_chars or "
                "global_rules_chars in [caps]",
            )
        ]
    return [("PASS", "rules caps", f"{detail} fit hook_output_chars {cap}")]


def where(cfg: config.Config, cwd: str, repos_found: list[str]) -> str:
    from juno.adapters import repos

    if repos_found:
        return "repo " + ", ".join(repos_found)
    return "overview" if repos.is_overview_dir(cfg, cwd) else "no repo here"


def start_fit_check(cfg: config.Config, cwd: str | None = None) -> list[Check]:
    from juno.adapters import repos
    from juno.handlers import delivery, session_start

    try:
        cwd = cwd or os.getcwd()
    except OSError:
        return [("INFO", "start fit", "the current folder is gone; run doctor from a folder")]
    found = list(repos.repos_for(cfg, [cwd], remember=False))
    try:
        blocks, fates, size = session_start.dry_start(cfg, cwd)
    except OSError as exc:  # a vault file the render cannot read is the `unreadable` finding
        return [("INFO", "start fit", f"the session start could not be rendered ({exc!r:.120})")]
    parts: list[str] = []
    warned = False
    for (name, text), fate in zip(blocks, fates, strict=True):
        if name == "pack" and fate == "dropped" and not text:
            parts.append("pack dropped (deferred: the first prompt delivers it)")
        elif name == "pack" and fate == "whole" and delivery.DEFERRED in text:
            parts.append("pack deferred (a pointer; the first prompt delivers the pack)")
        elif fate:
            parts.append(f"{name} {fate}")
        warned = warned or fate in WARNED
    cap = cfg.get_int("caps", "hook_output_chars")
    detail = f"{where(cfg, cwd, found)}: {size}/{cap} chars; " + ", ".join(parts)
    if warned:
        return [
            (
                "WARN",
                "start fit",
                f"{detail}. A cut or dropped block does not reach the session start; shorten "
                "core.md, rules/global.md or the blocks before it, or lower their caps",
            )
        ]
    return [("PASS", "start fit", detail)]
