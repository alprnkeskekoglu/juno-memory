"""Doctor's stale-memory cache line (#69): flagged files, and a check too old to trust."""

from collections.abc import Sequence

from juno.core import stalerow

Check = tuple[str, str, str]
STALE_SHOWN = 5


def stale_cache_checks(
    stale: Sequence[str] | None, checked: str | None, age_days: int | None = None
) -> list[Check]:
    if stale is None:
        return [("INFO", "stale cache", "no stale-memory check yet (juno stale)")]
    if age_days is not None and age_days > stalerow.CACHE_OLD_DAYS:
        return [
            (
                "WARN",
                "stale cache",
                f"the stale-memory check is {age_days} days old (checked {checked}, over "
                f"{stalerow.CACHE_OLD_DAYS}); run juno stale",
            )
        ]
    if not stale:
        return [
            ("PASS", "stale cache", f"no knowledge/profile file flagged stale (checked {checked})")
        ]
    more = f" and {len(stale) - STALE_SHOWN} more" if len(stale) > STALE_SHOWN else ""
    return [
        (
            "WARN",
            "stale cache",
            f"{len(stale)} files may be stale: {', '.join(sorted(stale)[:STALE_SHOWN])}{more}",
        )
    ]
