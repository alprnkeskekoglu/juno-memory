"""The procedure file: front matter, numbered steps, and optional Pitfalls and Verification.

`origin` says where it was learned (`session`, `notes`, `web <url>`, `folder <path>`) and
`verified` how sure Juno is that it works (`test`, `user`, `none`). `origin` stays out of a file
the card run writes; the card run always writes `verified` (`test` when a check passed, else
`none`). Exported skills key off `verified`. `asks` holds up to four phrases the user typed to
start the flow (`core/procasks.py`, #132).

An archived file says why in `archived_reason` (`copy`, `obsolete`, `other`, `idle`; none counts as
`copy`) and may name what covers its flow in `covered_by`: archiving is a decision that lasts, so
the session-end run reads both before it writes an alike flow (`core/procarchive.py`, #82).
"""

import re
from collections.abc import Mapping, Sequence

ORIGINS = ("session", "notes", "web", "folder")
VERIFIED = ("test", "user", "none")
WHEN_CHARS = (20, 200)
MAX_PITFALLS, MAX_CHECKS = 5, 3
MAX_ASKS, ASK_CHARS = 4, 60
ASK_DROP_RE = re.compile('["`\\\\\\x00-\\x1f\\x7f-\\x9f\u201c\u201d\u2028\u2029]')
REASON, COVERED_BY = "archived_reason", "covered_by"  # front matter of an archived file
CHOSEN_REASONS = ("copy", "obsolete", "other")  # what the user may give; `idle` is the curator's
REASONS = (*CHOSEN_REASONS, "idle")
# what the session-end run says of an item it did not write and that is no failed proposal
CANDIDATE = "candidate"  # waits for its flow to repeat (#131)
COPIED = "copied"  # ran in the session this one was forked from
# as `dropped:<this>`: a decision, or phrases that may not be kept (#132), and no failed flow
OWN_SCRIPT = "own_script"  # a step calls the script made from the steps (#133)
SETTLED = frozenset({"archived_copy", "covered_by", COPIED, "asks", OWN_SCRIPT})
SCRIPT = "script"  # front matter: the sha256 of `procedures/<slug>.py`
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
    asks: list[str] | None = None,
    script: str = "",
) -> str:
    """A legacy file (no `when`, pitfalls or checks) keeps its bare numbered list, so a card run
    that rewrites one changes nothing else."""
    fields = {"title": title, "updated": day, "source": sid8}
    if when:
        fields["when"] = when
    if asks:
        fields["asks"] = asks_value(asks)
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
    if script:
        fields[SCRIPT] = script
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


def asks_value(asks: Sequence[str]) -> str:
    return f"[{', '.join(asks)}]"


def asks_of(fields: Mapping[str, object]) -> list[str]:
    """The phrases of the front matter. A hand-written one is held to what may stand in a quoted
    description: one line, no quote marks or backslashes, at most `ASK_CHARS`."""
    raw = fields.get("asks")
    items = raw if isinstance(raw, list) else str(raw or "").strip("[]").split(",")
    found = [" ".join(ASK_DROP_RE.sub(" ", str(v)).split()) for v in items]
    return [f for f in found if f and len(f) <= ASK_CHARS][:MAX_ASKS]


def script_of(fields: Mapping[str, object]) -> str:
    """The sha256 of the script the user accepted for this procedure (#133), "" when none."""
    sha = str(fields.get(SCRIPT) or "").strip()
    return sha if re.fullmatch(r"[0-9a-f]{64}", sha) else ""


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


def with_pitfalls(text: str, lines: Sequence[str]) -> str:
    """The file with more bullets at the end of its Pitfalls section, made before Verification or
    at the end when it has none; everything else stays as it is."""
    rows = text.rstrip("\n").split("\n")
    new = [f"- {line}" for line in lines]
    heads = [(n, m.group(1).casefold()) for n, r in enumerate(rows) if (m := HEADING_RE.match(r))]
    at = next((k for k, (_, name) in enumerate(heads) if name == "pitfalls"), None)
    if at is not None:
        end = heads[at + 1][0] if at + 1 < len(heads) else len(rows)
        while not rows[end - 1].strip():
            end -= 1
        rows[end:end] = new
    else:
        end = next((n for n, name in heads if name == "verification"), len(rows))
        rows[end:end] = [*([""] if end == len(rows) else []), "## Pitfalls", "", *new,
                         *([""] if end < len(rows) else [])]  # fmt: skip
    return "\n".join(rows) + "\n"


def one_name(value: object) -> str:
    """`covered_by` as a slug or skill name, however a hand wrote it: `[b]`, a list below the
    key, `procedures/b.md` or `[[b]]`."""
    first = next(iter(value), "") if isinstance(value, list | tuple) else value
    name = str(first or "").strip().strip("[]'\" ")
    return name.removeprefix("procedures/").removesuffix(".md")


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
    found = one_name(fields.get(REASON)).casefold()
    return found if found in REASONS else "copy"
