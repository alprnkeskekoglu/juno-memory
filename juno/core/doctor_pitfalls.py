"""Doctor checks for pitfalls.md: the line checks and the patterns the hooks cannot run (#126)."""

from collections.abc import Collection

from juno.core import doctor_vault, mdscan, patterns, pitfallfmt
from juno.core.dupcand import Pair

Check = tuple[str, str, str]


def pattern_problems(text: str) -> list[Check]:
    return [
        ("WARN", "pitfalls", f"pitfalls.md:{number}: {why}; the hooks skip it, correct the line")
        for number, line in enumerate(mdscan.live_rows(text), 1)
        if pitfallfmt.parse(line) is not None and (why := patterns.line_problem(line))
    ]


def checks(text: str, preset: str = "none", acked: Collection[Pair] = ()) -> list[Check]:
    found = doctor_vault.pitfall_checks(text, preset, acked)
    bad = pattern_problems(text)
    return [c for c in found if c[0] != "PASS" or not bad] + bad
