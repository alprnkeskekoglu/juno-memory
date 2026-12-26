"""Which fires of the last week still speak about an item as it is now (#123).

Doctor warns about an item injected too often, and the user narrows its triggers, merges the line
away or archives the file. The fire log keeps the old rows for a week, so a row counts only when:
- the item still exists (a pitfall's name is a hash of its text: a reworded or merged line left
  its old name behind) and is not archived or private;
- it is newer than the last logged write that took a trigger from the item (`narrowed_at`; a new
  trigger makes no old fire impossible);
- one of the triggers it matched is still in the list. This covers a change the write log does not
  hold (an edit by hand, a rotated log): a call that also matched a kept trigger would still
  inject the item, so it counts.
"""

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from juno.core import topics, vaultfmt, writegate

Record = Mapping[str, Any]
Triggers = frozenset[str]


def item_file(name: str) -> str:
    """The vault file of a fire name, or "" for a name no file holds."""
    if name.startswith(topics.PITFALL_PREFIX):
        return topics.PITFALLS_FILE
    for prefix, folder in (
        (topics.KNOWLEDGE_PREFIX, "knowledge"),
        (topics.PROCEDURE_PREFIX, topics.PROCEDURE_DIR),
        ("topic-", f"rules/{topics.TOPIC_DIR}"),
    ):
        if name.startswith(prefix):
            return f"{folder}/{name[len(prefix) :]}.md"
    return ""


def pitfall_triggers(text: str, name: str, preset: str) -> list[str] | None:
    for found in topics.pitfall_lines(text, preset):
        if topics.pitfall_name(found["text"], preset) == name:
            return list(found["triggers"])
    return None


def current_triggers(
    name: str, read: Callable[[str], str], preset: str = "none"
) -> list[str] | None:
    """The triggers the item has now; None when it no longer exists or is never injected."""
    rel = item_file(name)
    text = read(rel) if rel else ""
    if not text:
        return None
    if rel == topics.PITFALLS_FILE:
        return pitfall_triggers(text, name, preset)
    if name.startswith("topic-"):
        return topics.file_triggers(text, preset)
    fields, _ = vaultfmt.parse_frontmatter(text)
    if vaultfmt.is_archived(fields) or vaultfmt.is_private(fields):
        return None
    return topics.field_list(fields.get("triggers"), preset)


def _side(lines: list[str], name: str, preset: str) -> Triggers | None:
    """The item's triggers as one side of a write shows them; None when it does not say."""
    if name.startswith(topics.PITFALL_PREFIX):
        found = pitfall_triggers("\n".join(lines), name, preset)
        return None if found is None else frozenset(found)
    row = next((x for x in lines if topics.TRIGGERS_RE.match(x)), None)
    if row is None:
        return None
    return frozenset(topics.field_list(vaultfmt.parse_fields([row]).get("triggers"), preset))


def narrowed_at(records: Sequence[Record], name: str, preset: str = "none") -> float:
    """When a logged write (an undo too) last took a trigger from the item, or 0.0."""
    rel = item_file(name)
    last = 0.0
    for rec in records:
        stamp = rec.get("t")
        if rec.get("file") != rel or not isinstance(stamp, int | float) or stamp <= last:
            continue
        hunks = writegate.decode(rec.get("hunks"))
        old = _side([x for h in hunks for x in h.old], name, preset)
        new = _side([x for h in hunks for x in h.new], name, preset)
        if old and old - (new or frozenset()):
            last = float(stamp)
    return last


def still_matches(row: Record, current: Sequence[str]) -> bool:
    raw = row.get("trigger")
    matched = [t for t in raw.split(", ") if t] if isinstance(raw, str) else []
    if not matched or matched == ["?"]:
        return True  # written before triggers were logged: nothing says it could not happen now
    return any(t in current for t in matched)


def live(
    records: Sequence[Record], read: Callable[[str], str], preset: str = "none"
) -> Callable[[Record], bool]:
    """A filter for fire rows; what it learns about an item is kept for its next row."""
    known: dict[str, tuple[list[str] | None, float]] = {}

    def keep(row: Record) -> bool:
        name = str(row["name"])
        if name not in known:
            current = current_triggers(name, read, preset)
            known[name] = (current, 0.0 if current is None else narrowed_at(records, name, preset))
        current, since = known[name]
        return current is not None and row["t"] > since and still_matches(row, current)

    return keep
