"""Files left without content: a `knowledge/` file whose last fact went, a topic or repo rule file
whose last rule went (#124; `notes/` has its own rule, `core/notebody.py`, #27).

They still match calls and look like knowledge in a list, so the write that takes the last line
takes the file too. Content is any line that says something: a fact, a rule, a hand-written
paragraph, a `summary:` field. A heading, a `Links:` line, a comment or the `triggers:` line only
describes the file."""

import re
from collections.abc import Iterable

from juno.core import notebody, topics, vaultfmt

COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
KNOWLEDGE = "knowledge/"
RULE_DIRS = ("rules/topics/", "rules/repos/")
# What the archive says about a file that left with its last line; doctor reads it back so a
# link to such a file is not called broken.
LEFT_RE = re.compile(
    r" · from ((?:notes|knowledge)/[^·\n]+?\.md) · (?:w-[0-9a-f]{8} · )?"
    r"(?:note|knowledge) frontmatter: "
)
REMOVED_RE = re.compile(r"^- \d{4}-\d\d-\d\d · removed file (rules/[^·\n]+?\.md) · ", re.M)


def rest(text: str) -> list[str]:
    """The lines of a body that only describe the file: headings and `Links:` lines."""
    lines = COMMENT_RE.sub("", "\n".join(notebody.split(text)[1])).splitlines()
    return [x.strip() for x in lines if x.strip()]


def describes(line: str) -> bool:
    return bool(re.match(r"#{1,6}\s", line)) or line.startswith("Links:")


def knowledge_empty(text: str) -> bool:
    if str(vaultfmt.parse_frontmatter(text)[0].get("summary") or "").strip():
        return False
    return all(describes(x) for x in rest(text))


def rules_empty(text: str) -> bool:
    lines = [x.strip() for x in COMMENT_RE.sub("", text).splitlines() if x.strip()]
    return all(describes(x) or topics.TRIGGERS_RE.match(x) for x in lines)


def empty(rel: str, text: str) -> bool:
    """Whether the file at `rel` would leave the vault with this text."""
    if rel.startswith("notes/"):
        return notebody.bodyless(text)
    if rel.startswith(KNOWLEDGE):
        return knowledge_empty(text)
    return rel.startswith(RULE_DIRS) and rules_empty(text)


def archive_line(gone: str, verb: str, day: str, rel: str, wid: str | None, text: str) -> str:
    """The archive line of a line that took its file along: what `notebody.archive_line` keeps,
    and for a knowledge file its headings and links."""
    line = notebody.archive_line(gone, verb, day, rel, wid, text)
    if not rel.startswith(KNOWLEDGE):
        return line
    line = line.replace(" · note frontmatter: ", " · knowledge frontmatter: ")
    kept = [x for x in rest(text) if describes(x)]
    return line + (f" · rest: {'; '.join(kept)}" if kept else "")


def left(archives: Iterable[str]) -> set[str]:
    """The files the archive texts say left the vault with their last line."""
    return {rel for text in archives for rx in (LEFT_RE, REMOVED_RE) for rel in rx.findall(text)}
