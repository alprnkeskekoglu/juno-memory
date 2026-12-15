"""Gotchas overflow (#85): the `## Gotchas` lines of a repo profile that the pack cuts, planned as
a move into triggered knowledge files. Pure: the adapter (adapters/overflowio.py) reads the vault,
vets the triggers and queues the plan as one pending `overflow` item of the rule queue; nothing
moves until the user accepts it (`juno rule accept`) or `[autonomy]` settles it.

A knowledge file injects its title and its first `topics.SUMMARY_LINES` lines when a trigger
matches, so a planned file holds at most that many lines: every moved line comes back when one of
its own triggers matches."""

import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Any

from juno.core import packfit, topics, vaultfmt
from juno.core.packs import Caps
from juno.core.view import VaultView

SECTION = "Gotchas"
HEADING_RE = re.compile(r"##\s+" + SECTION + r"\s*")
PER_FILE = topics.SUMMARY_LINES
MAX_ROUNDS = 6
SLUG_CHARS = 40
# The line's own date: a ` · YYYY-MM-DD` field, never a date written inside its text.
LINE_DATE_RE = re.compile(r" · (20\d\d-[01]\d-[0-3]\d)(?= · |$)")

Vet = Callable[[str], tuple[list[str], str]]


@dataclass
class Group:
    file: str
    topic: str
    triggers: list[str]
    lines: list[str] = field(default_factory=list)


@dataclass
class Plan:
    profile: str
    size: int
    groups: list[Group]
    kept: list[tuple[str, str]]

    @property
    def moved(self) -> int:
        return sum(len(g.lines) for g in self.groups)


def gotchas_indices(lines: list[str]) -> list[int]:
    """Indices of the `- ` lines under `## Gotchas` (fenced lines are not headings)."""
    mask = vaultfmt.fence_mask(lines)
    start = next((i for i, x in enumerate(lines) if not mask[i] and HEADING_RE.fullmatch(x)), None)
    if start is None:
        return []
    found: list[int] = []
    for i in range(start + 1, len(lines)):
        if not mask[i] and re.match(r"#{1,2}\s", lines[i]):
            break
        if lines[i].startswith("- "):
            found.append(i)
    return found


def without_lines(text: str, moved: Collection[str]) -> tuple[str, list[str]]:
    """The profile text without the moved Gotchas lines, and the moved lines it did not hold."""
    lines = text.split("\n")
    want = list(moved)
    drop: set[int] = set()
    for i in gotchas_indices(lines):
        if lines[i] in want:
            want.remove(lines[i])
            drop.add(i)
    return "\n".join(x for i, x in enumerate(lines) if i not in drop), want


class Overlay:
    """A vault view with one file's text replaced (to render the pack after a planned move)."""

    def __init__(self, base: VaultView, rel: str, text: str) -> None:
        self.base, self.rel, self.text = base, rel, text

    def read(self, rel: str) -> str:
        return self.text if rel == self.rel else self.base.read(rel)

    def exists(self, rel: str) -> bool:
        return self.base.exists(rel)

    def names(self, directory: str) -> list[str]:
        return self.base.names(directory)

    def mtime(self, rel: str) -> float:
        return self.base.mtime(rel)

    def hidden(self, rel: str, text: str | None = None) -> bool:
        return self.base.hidden(rel, self.read(rel) if text is None else text)

    def stale_mark(self, rel: str) -> str:
        return self.base.stale_mark(rel)

    def linked_titles(self, kind: str, key: str, exclude: Collection[str] = ()) -> str:
        return self.base.linked_titles(kind, key, exclude)

    def linked_paths(self, kind: str, key: str, exclude: Collection[str] = ()) -> list[str]:
        return self.base.linked_paths(kind, key, exclude)


def line_text(line: str) -> str:
    """What a Gotchas line says, for its triggers: no bullet, no ` · ` fields, code unquoted."""
    return line[2:].split(" · ", 1)[0].replace("`", " ")


def slug_of(trigger: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", trigger.lower()).strip("-")[:SLUG_CHARS].strip("-")


def target(repo: str, trigger: str, taken: Callable[[str], bool]) -> tuple[str, str] | None:
    """A free knowledge/<repo>-<slug>[-N].md for a group (a regrown section gets a new one)."""
    base = slug_of(trigger) or "gotchas"
    for n in range(1, 100):
        topic = base if n == 1 else f"{base}-{n}"
        rel = f"knowledge/{repo}-{topic}.md"
        if topics.KNOWLEDGE_RE.match(rel[len("knowledge/") :]) and not taken(rel):
            return rel, topic
    return None


def group(repo: str, lines: list[str], vet: Vet, taken: Callable[[str], bool]) -> Plan:
    """Lines that share a trigger go to one file (at most PER_FILE lines); a line with no trigger
    that passes the vetting stays in the profile with the reason."""
    groups: list[Group] = []
    kept: list[tuple[str, str]] = []
    used: set[str] = set()
    for line in lines:
        found, reason = vet(line)
        if not found:
            kept.append((line, reason))
            continue
        home = next(
            (g for g in groups if len(g.lines) < PER_FILE and set(g.triggers) & set(found)), None
        )
        if home is not None:
            home.lines.append(line)
            home.triggers += [t for t in found if t not in home.triggers]
            home.triggers = home.triggers[: topics.MAX_TRIGGERS]
            continue
        spot = target(repo, found[0], lambda rel: rel in used or taken(rel))
        if spot is None:
            kept.append((line, "no free knowledge file name"))
            continue
        used.add(spot[0])
        groups.append(Group(spot[0], spot[1], list(found), [line]))
    return Plan(f"projects/{repo}.md", 0, groups, kept)


def plan(
    view: VaultView, caps: Caps, repo: str, vet: Vet, taken: Callable[[str], bool]
) -> Plan | None:
    """The move plan for a visible profile whose Gotchas section is over `pack_chars`, else None.
    The lines are the ones the pack cuts; when a planned move still leaves a cut (another block
    took the room back), the next cut lines join, up to MAX_ROUNDS times. A cut line without a
    usable trigger stays and is listed with the reason, even when the move makes room for it."""
    rel = f"projects/{repo}.md"
    text = view.read(rel)
    if not text or view.hidden(rel, text):
        return None
    size = len(vaultfmt.section(text, SECTION))
    if size <= caps.pack_chars:
        return None
    order = [text.split("\n")[i] for i in gotchas_indices(text.split("\n"))]
    verdicts: dict[str, tuple[list[str], str]] = {}

    def judged(line: str) -> tuple[list[str], str]:
        if line not in verdicts:
            verdicts[line] = vet(line)
        return verdicts[line]

    moved: list[str] = []
    seen: set[str] = set()  # every line a round cut: the movable move, the rest stay with a reason
    current = view
    for _ in range(MAX_ROUNDS):
        cut = packfit.cut_lines(current, caps, repo, SECTION)
        seen.update(cut)
        new = [x for x in cut if x not in moved and judged(x)[0]]
        if not new:
            break
        moved += new
        current = Overlay(view, rel, without_lines(text, moved)[0])
    seen.update(packfit.cut_lines(current, caps, repo, SECTION))
    picked = [x for x in order if x in seen]
    found = group(repo, picked, judged, taken)
    found.size = size
    return found if found.groups else None


def moved_provenance(
    profile: list[str], moved: list[str], src: str, today: str
) -> tuple[str, str, list[str]]:
    """valid_from, verified and sources of a file made from moved Gotchas lines: the lines keep
    the age and provenance they had in the profile (a move is not a new check)."""
    fields, _ = vaultfmt.parse_frontmatter("\n".join(profile))
    verified = vaultfmt.field_str(fields, "verified") or today
    dates = [d for line in moved for d in LINE_DATE_RE.findall(line.rstrip())]
    valid_from = min([*dates, verified])
    sources = [*vaultfmt.field_items(fields, "sources"), src]
    return valid_from, verified, list(dict.fromkeys(x for x in sources if x))


def summary(item: Mapping[str, Any]) -> str:
    """One line for the pending list and the start nudge."""
    groups = [g for g in item.get("groups") or [] if isinstance(g, dict)]
    kept = list(item.get("kept") or [])
    moved = sum(len(g.get("lines") or []) for g in groups)
    said = (
        f"move {moved} {SECTION} lines of {item.get('file')} that the pack cuts into "
        f"{len(groups)} triggered knowledge files"
    )
    return said + (f"; {len(kept)} lines stay (see the reasons)" if kept else "")


def pending_lines(item: Mapping[str, Any]) -> list[str]:
    """`juno rule pending` for a move: each target file with its triggers and lines, then the
    lines that stay and why."""
    out = [f"{item['id']} · {item.get('file')} · {item.get('rule')} · src: the pack budget"]
    for group in item.get("groups") or []:
        if isinstance(group, dict):
            triggers = ", ".join(group.get("triggers") or [])
            out.append(f"  to {group.get('file')} (triggers: {triggers})")
            out += [f"    {line}" for line in group.get("lines") or []]
    for kept in item.get("kept") or []:
        if isinstance(kept, dict):
            out.append(f"  stays: {kept.get('line')} ({kept.get('reason')})")
    return out
