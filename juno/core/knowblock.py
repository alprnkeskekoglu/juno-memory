"""The block a matched knowledge file injects: its title and the lines that match (#117).

A file may hold every fact about one script, so the first lines say little about the call at hand:
the block shows the lines whose own text holds a trigger that fired. The rarer that trigger is in
the file, the sooner the line is picked; `BLOCK_CHARS` (or less, when the hook has less room)
bounds them, they stand in file order, and a last line says how many lines of the file are not
shown: the file is injected once per segment, so a later call on another line has to read it.
When no line holds a fired trigger (a word of the title, say), the first `SUMMARY_LINES` lines
stand in for the file, as before.

A `summary:` still wins over the lines: a person wrote it to be shown in their place."""

from collections.abc import Collection, Mapping
from typing import NamedTuple

from juno.core import fold, linekey, trigshape, vaultfmt
from juno.core.inject import neutralize
from juno.core.procblock import short
from juno.core.view import VaultView

SUMMARY_LINES = 2
BLOCK_CHARS = 2000
HEAD_CHARS = 400  # the title line and the last one


class Block(NamedTuple):
    text: str
    lines: list[str]  # the `linekey.key` of every vault line it shows; none under a `summary:`


def shown_line(line: str, marks: Mapping[str, str] | None) -> str:
    mark = marks.get(linekey.key(line)) if marks else ""
    return neutralize(short(line)) + (f" ({mark})" if mark else "")


def names(trigger: str) -> tuple[str, ...]:
    """A path trigger is also said by its file name: `tools/run.py`, `run.py`."""
    base = trigger.rsplit("/", 1)[-1]
    return (trigger, base) if base != trigger and "." in base else (trigger,)


def says(line: str, trigger: str) -> bool:
    return any(n in line and trigshape.pattern(n).search(line) for n in names(trigger))


def matching(lines: list[str], found: Collection[str]) -> list[int]:
    """The indices of the lines that hold a fired trigger, best first. Triggers are folded with
    the configured preset, which a view does not know: a line is read both ways."""
    said = [line.partition(" · src: ")[0] for line in lines]
    texts = [f"{fold.fold(x)}\n{fold.fold(x, 'tr')}" for x in said]
    score = [0.0] * len(lines)
    for trigger in found:
        hits = [i for i, text in enumerate(texts) if trigger and says(text, trigger)]
        for i in hits:
            score[i] += 1 / len(hits)
    return sorted((i for i, s in enumerate(score) if s), key=lambda i: (-score[i], i))


def picked(
    lines: list[str],
    found: Collection[str],
    relpath: str,
    room: int,
    marks: Mapping[str, str] | None,
) -> tuple[list[str], list[int]]:
    """What the block says after its title, and the indices of the lines it shows."""
    ranked = matching(lines, found)
    if not ranked:
        first = list(range(len(lines)))[:SUMMARY_LINES]
        return [shown_line(lines[i], marks) for i in first], first
    shown: dict[int, str] = {}
    used = 0
    for i in ranked:
        text = shown_line(lines[i], marks)
        if shown and used + len(text) + 1 > min(BLOCK_CHARS, room):
            break
        shown[i] = text
        used += len(text) + 1
    left = len(lines) - len(shown)
    more = [f"({left} more lines in {relpath})"] if left else []
    return [shown[i] for i in sorted(shown)] + more, sorted(shown)


def block(
    view: VaultView,
    relpath: str,
    found: Collection[str] = (),
    marks: Mapping[str, str] | None = None,
    *,
    budget: int = BLOCK_CHARS * 2,
) -> Block:
    """`found`: the triggers that matched the call; `marks`: line key (`core/linekey`) -> the
    suffix of a doubtful line; `budget`: the characters the hook has left."""
    text = view.read(relpath)
    if view.hidden(relpath, text):
        return Block("", [])
    fields, body = vaultfmt.parse_frontmatter(text)
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    title = str(fields.get("title") or "").strip()
    if not title:
        title = next((ln[2:].strip() for ln in lines if ln.startswith("# ")), "")
    title = title or relpath.rsplit("/", 1)[-1][:-3]
    summary = fields.get("summary")
    if isinstance(summary, str) and summary.strip():
        said, shown = [neutralize(short(summary))], []
    else:
        body_lines = [ln for ln in lines if not ln.startswith(("#", "Links:"))]
        said, at = picked(body_lines, found, relpath, budget - HEAD_CHARS, marks)
        shown = [linekey.key(body_lines[i]) for i in at]
    head = f"[Knowledge · {relpath}{view.stale_mark(relpath)}] {neutralize(short(title))}"
    return Block("\n".join([head, *said]), shown)


def knowledge_block(
    view: VaultView,
    relpath: str,
    found: Collection[str] = (),
    marks: Mapping[str, str] | None = None,
    *,
    budget: int = BLOCK_CHARS * 2,
) -> str:
    return block(view, relpath, found, marks, budget=budget).text
