import datetime
import re
from typing import Any

JOB = "stale-weekly"
ACTOR = f"job:{JOB}"
RUNS_DIR = ("jobs", JOB)
RUNS_FILE = "runs.jsonl"
OVERDUE_DAYS = 8
CACHE_OLD_DAYS = 14
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def current_since(entry: object, sig: object) -> str | None:
    """The `since` date of a stale.json entry that flags its file stale, or None when it does not
    or the file changed after the check (its size and mtime no longer match `sig`). Doctor and
    the dashboard both read the cache through this one check (#69)."""
    if not isinstance(entry, dict) or entry.get("stale") is not True:
        return None
    since, have = entry.get("since"), entry.get("sig")
    valid = isinstance(have, list) and len(have) == 2 and all(type(v) is int for v in have)
    if not isinstance(since, str) or not DATE_RE.fullmatch(since) or not valid:
        return None
    return since if have == sig else None


def unsure_id(rel: str, text: str) -> str:
    """A line's identity across runs: line numbers shift, its file and text do not."""
    import hashlib

    return hashlib.sha256(f"{rel}\x00{' '.join(text.split())}".encode()).hexdigest()[:12]


def week_of(day: datetime.date) -> str:
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def row_line(row: dict[str, Any]) -> str:
    day = str(row.get("day", ""))
    status = row.get("status")
    if status in ("failed", "refused"):
        return f"Juno: stale fixer {day} {status}: {str(row.get('reason', ''))[:120]}"
    return (
        f"Juno: stale fixer {day}: {row.get('fixed', 0)} lines fixed, {row.get('archived', 0)} "
        f"archived, {row.get('unsure', 0)} unsure (juno undo --run {row.get('run', '')}; "
        "juno stale for the rest)"
    )


def unsure_runs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fixer runs that checked files and kept their unsure lines, oldest first."""
    return [
        r
        for r in rows
        if r.get("status") in ("ok", "budget", "dry-run")
        and isinstance(r.get("unsure_lines"), list)
    ]


def render_unsure(row: dict[str, Any] | None) -> str:
    if row is None:
        return "Juno: no fixer run with unsure lines yet (juno stale --fix)"
    lines = [x for x in row["unsure_lines"] if isinstance(x, dict)]
    head = f"Juno: {len(lines)} unsure lines in the stale fixer run of {row.get('day', '-')}"
    body = [f"{x.get('file')}:{x.get('line')}  {x.get('text')}" for x in lines]
    return "\n".join([head, *body])


def repeated_unsure(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The unsure lines of the last real run that the run before it was also unsure about."""
    real = [r for r in unsure_runs(rows) if r.get("status") != "dry-run"]
    if len(real) < 2:
        return []
    before = {x.get("id") for x in real[-2]["unsure_lines"] if isinstance(x, dict)}
    return [x for x in real[-1]["unsure_lines"] if isinstance(x, dict) and x.get("id") in before]
