"""Files left without content: a `knowledge/` file whose last fact went, a topic or repo rule file
whose last rule went (#124; `notes/` has its own rule, `core/notebody.py`, #27).

They still match calls and look like knowledge in a list, so the write that takes the last line
takes the file too. A file is empty only when nothing is left but its front matter, its title (one
`# ` heading), the `triggers:` line of a rule file and text Juno wrote itself: a `Links:` line with
engine reasons only, a `juno:` marker comment. Every other line may be somebody's words (a comment,
a `## Never on fridays` heading, a link with a reason, a `summary:`), so it keeps the file. The
archive keeps the whole text of a file that goes, as a JSON string."""

import json
import re
from collections.abc import Iterable

from juno.core import linkline, mdscan, notebody, topics
from juno.core.linkreasons import ENGINE_REASONS, ENTRY_RE

MARKER_RE = re.compile(r"<!--\s*/?juno:[a-z:]+\s*-->")
SUMMARY_RE = re.compile(r"^summary:[ \t]*(\S|\n[ \t]+\S|\n- )", re.M)
KNOWLEDGE = "knowledge/"
RULE_DIRS = ("rules/topics/", "rules/repos/")
# What the archive says about a file that left with its last line; doctor reads it back so a
# link to such a file is not called broken.
LEFT_RE = re.compile(
    r" · from ((?:notes|knowledge|rules)/[^·\n]+?\.md) · (?:w-[0-9a-f]{8} · )?"
    r"(?:note frontmatter|knowledge file|rule file): "
)
REMOVED_RE = re.compile(r"^- \d{4}-\d\d-\d\d · removed file (rules/[^·\n]+?\.md) · ", re.M)


def generated(line: str) -> bool:
    """A line only Juno writes: a marker comment, or links whose reasons are all the engine's."""
    if MARKER_RE.fullmatch(line):
        return True
    entries = linkline.entries_of(line) if line.startswith("Links:") else None
    found = [ENTRY_RE.match(x) for x in entries or ()]
    return entries is not None and all(m and m.group(2) in ENGINE_REASONS for m in found)


def bare(text: str, rules: bool) -> bool:
    front, body = notebody.split(text)
    if SUMMARY_RE.search("\n".join(front)):
        return False
    lines = [x.strip() for x in body if x.strip()]
    title = next((i for i, x in enumerate(lines) if x.startswith("# ")), None)
    rest = [x for i, x in enumerate(lines) if i != title and not generated(x)]
    return all(rules and topics.TRIGGERS_RE.match(x) for x in rest)


def knowledge_empty(text: str) -> bool:
    return bare(text, False)


def rules_empty(text: str) -> bool:
    return bare(text, True)


def empty(rel: str, text: str) -> bool:
    """Whether the file at `rel` would leave the vault with this text."""
    if rel.startswith("notes/"):
        return notebody.bodyless(text)
    if rel.startswith(KNOWLEDGE):
        return knowledge_empty(text)
    return rel.startswith(RULE_DIRS) and rules_empty(text)


def whole(text: str) -> str:
    """The text on one line; `json.loads` gives it back."""
    return json.dumps(text, ensure_ascii=False)


def archive_line(gone: str, verb: str, day: str, rel: str, wid: str | None, text: str) -> str:
    """The archive line of a line that took its file along; `text` is what the file still held."""
    if rel.startswith("notes/"):
        return notebody.archive_line(gone, verb, day, rel, wid, text)
    kind = "knowledge" if rel.startswith(KNOWLEDGE) else "rule"
    by = [wid] if wid else []
    return " · ".join([gone, f"{verb} {day}", f"from {rel}", *by, f"{kind} file: {whole(text)}"])


def archived(archive: str, rel: str, text: str) -> bool:
    """Whether the archive already holds this file with this text: a step stopped between the
    archive write and the removal does not write it twice."""
    kept = whole(text)
    names = (f" · from {rel} · ", f" · removed file {rel} · ")
    return any(x.endswith(kept) and any(n in x for n in names) for x in mdscan.rows(archive))


def left(archives: Iterable[str]) -> set[str]:
    """The files the archive texts say left the vault with their last line."""
    return {rel for text in archives for rx in (LEFT_RE, REMOVED_RE) for rel in rx.findall(text)}
