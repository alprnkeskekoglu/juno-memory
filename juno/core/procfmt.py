"""The procedure file: front matter, numbered steps, and optional Pitfalls and Verification.

`origin` says where it was learned (`session`, `notes`, `web <url>`, `folder <path>`) and
`verified` how sure Juno is that it works (`test`, `user`, `none`). `origin` stays out of a file
the card run writes; the card run always writes `verified` (`test` when a check passed, else
`none`). Exported skills key off `verified`.

An archived file says why in `archived_reason` (`copy`, `obsolete`, `other`, `idle`; none counts as
`copy`) and may name what covers its flow in `covered_by`: archiving is a decision that lasts, so
the session-end run reads both before it writes an alike flow (`core/procarchive.py`, #82).
"""

import re
from collections.abc import Mapping

ORIGINS = ("session", "notes", "web", "folder")
VERIFIED = ("test", "user", "none")
WHEN_CHARS = (20, 200)
MAX_PITFALLS, MAX_CHECKS = 5, 3
REASON, COVERED_BY = "archived_reason", "covered_by"  # front matter of an archived file
CHOSEN_REASONS = ("copy", "obsolete", "other")  # what the user may give; `idle` is the curator's
REASONS = (*CHOSEN_REASONS, "idle")
# what the session-end run says of an item it did not write and that is no failed proposal
CANDIDATE = "candidate"  # waits for its flow to repeat (#131)
SETTLED = frozenset({"archived_copy", "covered_by"})  # as `dropped:<this>`: a decision
HEADING_RE = re.compile(r"^##\s+(\w+)", re.M)


def procedure_text(
    title: str,
    day: str,
    sid8: str,
    steps: list[str],
    triggers: list[str],
    repos: list[str],
    origin: str = "",
    verified: str = "",
    when: str = "",
    pitfalls: list[str] | None = None,
    checks: list[str] | None = None,
    pinned: bool = False,
) -> str:
    """A legacy file (no `when`, pitfalls or checks) keeps its bare numbered list, so a card run
    that rewrites one changes nothing else."""
    fields = {"title": title, "updated": day, "source": sid8}
    if when:
        fields["when"] = when
    if origin:
        fields["origin"] = origin
    if verified:
        fields["verified"] = verified
    if triggers:
        fields["triggers"] = f"[{', '.join(triggers)}]"
    if repos:
        fields["repos"] = f"[{', '.join(repos)}]"
    if pinned:
        fields["pinned"] = "true"
    head = "---\n" + "".join(f"{k}: {v}\n" for k, v in fields.items()) + "---\n"
    numbered = "\n".join(f"{n}. {s}" for n, s in enumerate(steps, 1))
    if not (pitfalls or checks):
        return head + "\n" + numbered + "\n"
    parts = [head, "## Steps\n\n" + numbered + "\n"]
    if pitfalls:
        parts.append("## Pitfalls\n\n" + "".join(f"- {p}\n" for p in pitfalls))
    if checks:
        parts.append("## Verification\n\n" + "".join(f"- {c}\n" for c in checks))
    return "\n".join(parts)


def section(body: str, name: str) -> list[str]:
    """The `- ` bullets under `## <name>`, in order."""
    out: list[str] = []
    inside = False
    for line in body.splitlines():
        heading = HEADING_RE.match(line)
        if heading:
            inside = heading.group(1).casefold() == name.casefold()
            continue
        if inside and line.startswith("- "):
            out.append(line[2:].strip())
    return out


def stronger(one: str, two: str) -> str:
    """The stronger verified level: test > user > none > absent."""
    order = {"test": 3, "user": 2, "none": 1}
    return max(one, two, key=lambda v: order.get(v, 0)) if one or two else ""


def kept(fields: Mapping[str, object]) -> tuple[str, str, bool]:
    """What a rewrite keeps from the file it replaces: origin, verified level, pin."""
    return (
        str(fields.get("origin") or ""),
        str(fields.get("verified") or ""),
        str(fields.get("pinned") or "").casefold() == "true",
    )


def rewritten(was: str, now: str) -> str:
    """The level of a rewritten text: a user's word carries over, a test only when rerun."""
    return stronger("user" if was == "test" else was, now)


def archived_reason(fields: Mapping[str, object]) -> str:
    """Why it was archived; `copy` when the file does not say (archived before #82)."""
    found = str(fields.get(REASON) or "").strip().casefold()
    return found if found in REASONS else "copy"
