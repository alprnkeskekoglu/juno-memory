"""Gotchas overflow (#85): the `## Gotchas` lines of a repo profile that the pack cuts, planned as
a move into triggered knowledge files. Pure: the adapter (adapters/overflowio.py) reads the vault,
vets the triggers and queues the plan as one pending `overflow` item of the rule queue; nothing
moves until the user accepts it (`juno rule accept`) or `[autonomy]` settles it.

Lines about one subject share one file (core/overflowgroup.py, #117), and the block a match
injects shows the lines that match it (core/knowblock.py), so a moved line comes back when one of
its own triggers matches. A line the repo's knowledge already holds is not copied
(core/overflowdup.py): it goes from the profile to the archive.

A "line" here is a `- ` item with all that belongs to it (core/itemblock.py), as one string; one
under a heading or label inside the section stays, since it would lose that."""

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from juno.core import itemblock, knowunits, overflowdup, overflowgroup, packfit, vaultfmt
from juno.core.overflowgroup import GROW, HAND, NEW, Group, Known
from juno.core.packs import Caps
from juno.core.view import VaultView

SECTION = "Gotchas"
HEADING_RE = re.compile(r"##\s+" + SECTION + r"\s*")
MAX_ROUNDS = 6
VERSION = 2  # of a queued plan; one without it is from before the lines were grouped by subject

Vet = Callable[[str], tuple[list[str], str]]


@dataclass
class Plan:
    profile: str
    size: int
    groups: list[Group]
    kept: list[tuple[str, str]]
    drops: list[tuple[str, str]] = field(default_factory=list)  # (line, the file that says it)

    @property
    def moved(self) -> int:
        return sum(len(g.lines) for g in self.groups)


def bounds(lines: list[str]) -> tuple[int, int]:
    """[start, end) of the lines under `## Gotchas` (fenced lines are not headings)."""
    mask = vaultfmt.fence_mask(lines)
    start = next((i for i, x in enumerate(lines) if not mask[i] and HEADING_RE.fullmatch(x)), None)
    if start is None:
        return 0, 0
    after = range(start + 1, len(lines))
    end = next((i for i in after if not mask[i] and re.match(r"#{1,2}\s", lines[i])), len(lines))
    return start + 1, end


def gotchas_spans(lines: list[str]) -> list[tuple[int, int]]:
    """[start, end) of each `- ` item under `## Gotchas`, with all its lines (core/itemblock.py)."""
    start, end = bounds(lines)
    part = lines[start:end]
    mask = knowunits.fences(part)
    found: list[tuple[int, int]] = []
    for i, line in enumerate(part):
        if line.startswith("- ") and not mask[i]:
            found.append((start + i, start + itemblock.span(part, i)[1]))
    return found


def items_of(text: str) -> list[str]:
    lines = text.split("\n")
    return ["\n".join(lines[a:b]) for a, b in gotchas_spans(lines)]


def under(text: str) -> dict[str, str]:
    """Item -> the heading, label or "..:" line inside the section it stands under."""
    lines = text.split("\n")
    first, end = bounds(lines)
    units = knowunits.read(lines[first:end])
    parents = {first + u.rows[0]: units[u.parent] for u in units if u.parent >= 0}
    found: dict[str, str] = {}
    for a, b in gotchas_spans(lines):
        above = parents.get(a)
        if above and (above.kind == "head" or above.lines[-1].endswith(":")):
            found["\n".join(lines[a:b])] = above.lines[-1]
    return found


def without_lines(text: str, moved: Collection[str]) -> tuple[str, list[str]]:
    """The profile text without the moved Gotchas items, and the moved items it did not hold."""
    lines = text.split("\n")
    want = list(moved)
    drop: set[int] = set()
    for a, b in gotchas_spans(lines):
        if (item := "\n".join(lines[a:b])) in want:
            want.remove(item)
            drop.update(range(a, b))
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


def plan(
    view: VaultView,
    caps: Caps,
    repo: str,
    vet: Vet,
    taken: Callable[[str], bool],
    known: Sequence[Known] = (),
    preset: str = "none",
) -> Plan | None:
    """The move plan for a visible profile whose Gotchas section is over `pack_chars`, else None.
    The lines are the ones the pack cuts; when a planned move still leaves a cut (another block
    took the room back), the next cut lines join, up to MAX_ROUNDS times. A cut line without a
    usable trigger stays and is listed with the reason, even when the move makes room for it.
    `known`: the visible knowledge files of the repo."""
    rel = f"projects/{repo}.md"
    text = view.read(rel)
    if not text or view.hidden(rel, text):
        return None
    size = len(vaultfmt.section(text, SECTION))
    if size <= caps.pack_chars:
        return None
    order = items_of(text)
    heads = under(text)
    said = overflowdup.Lines(known, preset)
    verdicts: dict[str, tuple[list[str], str]] = {}
    repeated: dict[str, str] = {}

    def judged(line: str) -> tuple[list[str], str]:
        if line not in verdicts:
            verdicts[line] = weighed(line)
        return verdicts[line]

    def weighed(line: str) -> tuple[list[str], str]:
        if line in heads:  # "- run `x`" under "### Never" says the opposite anywhere else
            return [], f'it stands under "{heads[line]}" and would lose that'
        have = said.find(line)
        if have is None:
            return vet(line)
        if have[0] == overflowdup.SAME:
            repeated[line] = have[1]
            return [], ""
        return [], f"{have[1]} has nearly the same line; compare the two and keep one"

    moved: list[str] = []
    seen: set[str] = set()  # every line a round cut: the movable move, the rest stay with a reason
    current = view
    for _ in range(MAX_ROUNDS):
        cut = packfit.cut_items(current, caps, repo, SECTION, items_of(current.read(rel)))
        seen.update(cut)
        new = [x for x in cut if x not in moved and (judged(x)[0] or x in repeated)]
        if not new:
            break
        moved += new
        current = Overlay(view, rel, without_lines(text, moved)[0])
    seen.update(packfit.cut_items(current, caps, repo, SECTION, items_of(current.read(rel))))
    out = Plan(rel, size, [], [])
    found: dict[str, list[str]] = {}
    texts: set[str] = set()
    for line in order:
        if line not in seen:
            continue
        triggers, reason = judged(line)
        words = overflowdup.plain(line, preset)
        if line in repeated or (triggers and words in texts):
            out.drops.append((line, repeated.get(line, "")))
        elif triggers:
            found[line] = triggers
            texts.add(words)
        else:
            out.kept.append((line, reason))
    out.groups, full = overflowgroup.build(repo, found, known, taken)
    out.kept += full
    return out if out.groups or out.drops else None


def groups_in(item: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [g for g in item.get("groups") or [] if isinstance(g, dict)]


def drops_in(item: Mapping[str, Any]) -> list[tuple[str, str]]:
    rows = [d for d in item.get("drops") or [] if isinstance(d, dict)]
    return [(str(d.get("line") or ""), str(d.get("in") or "")) for d in rows if d.get("line")]


def summary(item: Mapping[str, Any]) -> str:
    """One line for the pending list and the start nudge."""
    groups = groups_in(item)
    kept = list(item.get("kept") or [])
    hand = sum(g.get("into") == HAND for g in groups)
    drops = len(drops_in(item))
    moved = sum(len(g.get("lines") or []) for g in groups)
    said = (
        f"move {moved} {SECTION} lines of {item.get('file')} that the pack cuts into "
        f"{len(groups)} triggered knowledge files"
    )
    said += f" ({hand} made by hand: only you can accept that)" if hand else ""
    said += f"; {drops} lines that knowledge already holds go to the archive" if drops else ""
    return said + (f"; {len(kept)} lines stay (see the reasons)" if kept else "")


INTO = {
    NEW: "to",
    GROW: "to the existing",
    HAND: "to the file you made,",
}


def indented(item: object) -> str:
    return str(item).replace("\n", "\n    ")


def plan_lines(item: Mapping[str, Any]) -> list[str]:
    """Each target file with its triggers and lines, the lines that go to the archive because
    knowledge holds them, then the lines that stay and why."""
    out: list[str] = []
    for group in groups_in(item):
        triggers = ", ".join(group.get("triggers") or [])
        to = INTO.get(str(group.get("into") or NEW), "to")
        out.append(f"  {to} {group.get('file')} (triggers: {triggers})")
        out += [f"    {indented(line)}" for line in group.get("lines") or []]
    for line, rel in drops_in(item):
        out.append(
            f"  to the archive: {indented(line)} ({rel or 'another line of this move'} says it)"
        )
    for kept in item.get("kept") or []:
        if isinstance(kept, dict):
            out.append(f"  stays: {indented(kept.get('line'))} ({kept.get('reason')})")
    return out


def pending_lines(item: Mapping[str, Any]) -> list[str]:
    """`juno rule pending` for a move."""
    head = f"{item['id']} · {item.get('file')} · {item.get('rule')} · src: the pack budget"
    return [head, *plan_lines(item)]
