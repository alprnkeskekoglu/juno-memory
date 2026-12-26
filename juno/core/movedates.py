"""What a knowledge file made from moved Gotchas lines says about its age (#120).

A move is not a check, so it never makes a `verified` date: the file takes the profile's, or says
with `updated` when its oldest line was written, so `juno stale` counts from there. A date the
calendar does not have, or one after today, counts as no date."""

import re
from collections.abc import Iterable, Mapping
from typing import Any

from juno.core import mdscan, stale, vaultfmt, writegate

# The line's own date: a ` · YYYY-MM-DD` field, never a date written inside its text.
LINE_DATE_RE = re.compile(r" · (20\d\d-\d\d-\d\d)(?= · |$)")
AUTO_SOURCE = "auto:overflow:"


def day_of(fields: Mapping[str, Any], name: str) -> str:
    """A front matter date as written, or "" when it is missing or not a date."""
    found = stale.parse_date(fields.get(name))
    return found.isoformat() if found else ""


def past_day(fields: Mapping[str, Any], name: str, today: str) -> str:
    """`day_of`, never after today: a file dated in the future would not get old before that day.
    A check that lies ahead has not been made, so it is no `verified`."""
    day = day_of(fields, name)
    return day if day <= today else "" if name == "verified" else today


def line_days(lines: Iterable[str], today: str) -> list[str]:
    found = [
        d for x in lines for line in x.split("\n") for d in LINE_DATE_RE.findall(line.rstrip())
    ]
    return [d for d in found if stale.parse_date(d) and d <= today]


def moved_provenance(profile: list[str], moved: list[str], src: str, today: str) -> dict[str, str]:
    """The `sources`, `valid_from` and `verified` or `updated` fields of a file made from moved
    lines. `updated` is the oldest line date (a mixed file is checked early rather than late),
    else the profile's own; today only when the profile has no date at all."""
    fields, _ = vaultfmt.parse_frontmatter("\n".join(profile))
    verified = past_day(fields, "verified", today)
    days = line_days(moved, today)
    written = (
        min(days, default="")
        or past_day(fields, "updated", today)
        or past_day(fields, "valid_from", today)
    )
    known = [d for d in (*days, verified) if d] or [written or today]
    sources = [*vaultfmt.field_items(fields, "sources"), src]
    checked = {"verified": verified} if verified else {"updated": written or today}
    return {
        "sources": f"[{', '.join(dict.fromkeys(x for x in sources if x))}]",
        "valid_from": min(known),
        **checked,
    }


def absorbed(
    fields: Mapping[str, Any], profile: list[str], moved: list[str], src: str, today: str
) -> dict[str, str]:
    """The front matter dates and sources of a file that takes moved lines (#120): `verified` stays
    only when no moved line is newer than it ("" says to take it out), and `updated` then names
    the oldest date known, so the file is checked early rather than late. An undated line is as
    new as its profile's `updated`; with no date there either it may be newer than any check."""
    came = moved_provenance(profile, moved, src, today)
    own, _ = vaultfmt.parse_frontmatter("\n".join(profile))
    dated = [line_days([line], today) for line in moved]
    unknown = past_day(own, "updated", today) or today
    newest = max(max(days, default=unknown) for days in dated)
    old = {k: past_day(fields, k, today) for k in ("verified", "updated", "valid_from")}
    written = min(line_days(moved, today), default="") or came.get("updated") or unknown
    sources = [*vaultfmt.field_items(dict(fields), "sources"), *came["sources"][1:-1].split(", ")]
    out = {
        "sources": f"[{', '.join(dict.fromkeys(x for x in sources if x))}]",
        "valid_from": min(d for d in (old["valid_from"], came["valid_from"]) if d),
    }
    if old["verified"] and newest <= old["verified"]:
        return out
    return {
        **out,
        "verified": "",
        "updated": min(d for d in (old["verified"], old["updated"], written) if d),
    }


def auto_ids(fields: Mapping[str, Any]) -> list[str]:
    """The queue ids of the automatic overflow moves a file names as its source."""
    found = [str(x) for x in vaultfmt.field_items(dict(fields), "sources")]
    return [x[len(AUTO_SOURCE) :] for x in found if x.startswith(AUTO_SOURCE)]


def checked_later(
    records: list[Mapping[str, Any]], undone: set[str], rel: str, verified: str
) -> bool | None:
    """Whether someone set `verified` after the move wrote it, as the write log tells: a later
    live write of that field (the stale fixer's `verify`, `juno fix`), or another date than the
    move wrote (an edit by hand). None when the log no longer holds the move."""
    made = ""
    for rec in records:
        if rec.get("file") != rel or str(rec.get("id")) in undone or rec.get("verb") == "undo":
            continue
        new = [x for h in writegate.decode(rec.get("hunks")) for x in h.new]
        field = next((x for x in new if x.startswith("verified:")), None)
        if rec.get("verb") == "move-knowledge":
            made = (field or "").partition(":")[2].strip()
        elif field is not None:
            return True
    return made != verified if made else None


def unchecked(text: str, today: str, profile: Mapping[str, Any]) -> str:
    """The text with the move's `verified` line replaced in place by `updated`; every other byte
    is kept. "" when the front matter has no such line."""
    fields, _ = vaultfmt.parse_frontmatter(text)
    old = past_day(fields, "verified", today)
    days = line_days(mdscan.rows(text), today)
    day = min(days, default="") or past_day(profile, "updated", today)
    day = day or past_day(fields, "valid_from", today) or old or today
    have = past_day(fields, "updated", today)
    lines = text.splitlines(keepends=True)
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), 0)
    at = next((i for i in range(1, end) if lines[i].startswith("verified:")), None)
    if at is None:
        return ""
    row = lines[at]
    ending = row[len(row.rstrip("\r\n")) :]
    lines[at] = f"updated: {min(day, have) if have else day}{ending}"
    keep = [x for i, x in enumerate(lines) if i == at or i >= end or not x.startswith("updated:")]
    return "".join(keep)
