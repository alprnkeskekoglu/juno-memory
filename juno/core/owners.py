import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from juno.core import fold, itemblock, mdscan, taskfile, vaultfmt, writegate
from juno.core.detect import Tickets

HEADING_RE = re.compile(r"^#{1,2}\s")


@dataclass(frozen=True)
class Owner:
    """Where a decision lives: `rel` is vault-relative, `kind` is profile, ticket or topic, and
    `topic` is the normalised name used for `archive/decisions/<topic>.md`."""

    rel: str
    kind: str
    topic: str


def decision_owner(topic: str, profiles: Collection[str], tickets: Tickets) -> Owner:
    """`profiles` holds the VISIBLE profile stems (projects/<stem>.md); a hidden one is absent."""
    if topic in profiles:
        return Owner(f"projects/{topic}.md", "profile", topic)
    key = topic.upper()
    if tickets.enabled and tickets.find(key) == [key]:
        return Owner(f"tasks/{key}.md", "ticket", key)
    name = taskfile.canonical_topic(topic)
    if not taskfile.TICKET_TOPIC_RE.match(name):
        name = writegate.check_slug(name, "topic")
    return Owner(f"decisions/{name}.md", "topic", name)


def legacy_decision_rels(kind: str, key_or_name: str) -> list[str]:
    """Where a not-yet-migrated decisions file for this owner may live, in lookup order."""
    if kind == "ticket":
        return [f"decisions/{taskfile.canonical_topic(key_or_name)}.md"]
    name = fold.safe_name(key_or_name)
    rels = [f"decisions/{name}.md", f"decisions/{taskfile.canonical_topic(name)}.md"]
    return list(dict.fromkeys(rels))


def merged_decisions(owner_section: str, *legacy_currents: str) -> list[str]:
    """The lines of the owner's decisions and of the legacy ones it does not have. A decision goes
    with all its lines: two of them may each say "  only on staging"."""
    legacy = [itemblock.blocks(x) for x in legacy_currents]
    return itemblock.joined(itemblock.merged(itemblock.blocks(owner_section), *legacy))


def heading_index(lines: list[str], name: str) -> int | None:
    want = re.compile(r"^##\s+" + re.escape(name) + r"\s*$")
    mask = vaultfmt.fence_mask(lines)
    return next((i for i, x in enumerate(lines) if not mask[i] and want.match(x)), None)


def ensure_section(text: str, name: str, first: bool = True) -> str:
    lines = text.split("\n")
    if heading_index(lines, name) is not None:
        return text
    start = 0
    fm_end = taskfile.frontmatter_end(lines)
    if fm_end is not None:
        start = fm_end + 1
    mask = vaultfmt.fence_mask(lines)
    nxt = next(
        (i for i in range(start, len(lines)) if not mask[i] and lines[i].startswith("## ")), None
    )
    if first and nxt is not None:
        return "\n".join([*lines[:nxt], f"## {name}", "", *lines[nxt:]])
    body = text.rstrip("\n")
    return f"{body}\n\n## {name}\n" if body.strip() else f"## {name}\n"


def set_section_lines(text: str, name: str, lines: list[str]) -> str:
    text = ensure_section(text, name)
    parts = text.split("\n")
    head = heading_index(parts, name)
    assert head is not None
    mask = vaultfmt.fence_mask(parts)
    end = next(
        (i for i in range(head + 1, len(parts)) if not mask[i] and HEADING_RE.match(parts[i])),
        len(parts),
    )
    old = parts[head + 1 : end]
    blanks = 0
    while blanks < len(old) and old[len(old) - 1 - blanks] == "":
        blanks += 1
    body = ["", *lines] if lines else []
    tail = [""] * max(blanks, 1)
    return "\n".join([*parts[: head + 1], *body, *tail, *parts[end:]])


ARCHIVE_DIR = "archive/decisions"


def archive_rel(topic: str) -> str:
    return f"{ARCHIVE_DIR}/{topic}.md"


def archive_append(text: str, topic: str, blocks: Sequence[str]) -> str:
    """Append whole items (`itemblock.blocks`) under `## History` of an archive file ("" when
    missing); idempotent."""
    if not text.strip():
        text = f"# Superseded decisions: {topic}\n\n## History\n"
    return add_blocks(ensure_section(text, "History", first=False), "History", blocks)


def add_blocks(text: str, name: str, blocks: Sequence[str]) -> str:
    """The text with the blocks its `## name` section does not have; its own lines stay as they
    are."""
    parts = text.split("\n")
    head = heading_index(parts, name)
    assert head is not None
    mask = vaultfmt.fence_mask(parts)
    end = next(
        (i for i in range(head + 1, len(parts)) if not mask[i] and HEADING_RE.match(parts[i])),
        len(parts),
    )
    tail = end
    while tail > head + 1 and parts[tail - 1] == "":
        tail -= 1
    section = parts[head + 1 : tail]
    have = set(itemblock.blocks("\n".join(section)))
    for block in dict.fromkeys(blocks):
        if block in have:
            continue
        if any(x.strip() for x in section) and itemblock.is_bullet(block):
            itemblock.insert(section, mdscan.rows(block), 0, len(section))
        else:
            section += ["", *mdscan.rows(block)]
    return "\n".join([*parts[: head + 1], *section, *(parts[tail:] or [""])])


def superseded_line(old: str, day: str, owner_rel: str, write_id: str) -> str:
    return itemblock.stamped(old, f" · superseded {day} · from {owner_rel} · {write_id}")
