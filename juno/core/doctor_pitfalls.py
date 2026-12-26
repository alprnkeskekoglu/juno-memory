"""Doctor checks for pitfalls.md: the line checks and the patterns the hooks cannot run (#126)."""

from juno.core import doctor_vault, patterns, pitfallfmt

Check = tuple[str, str, str]


def pattern_problems(text: str) -> list[Check]:
    return [
        ("WARN", "pitfalls", f"pitfalls.md:{number}: {why}; the hooks skip it, correct the line")
        for number, line in enumerate(text.splitlines(), 1)
        if pitfallfmt.parse(line) is not None and (why := patterns.line_problem(line))
    ]


def checks(text: str, preset: str = "none") -> list[Check]:
    found = doctor_vault.pitfall_checks(text, preset)
    bad = pattern_problems(text)
    return [c for c in found if c[0] != "PASS" or not bad] + bad
