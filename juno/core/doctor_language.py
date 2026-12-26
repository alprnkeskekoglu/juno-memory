"""Doctor check: vault text is written in English (core.md, schema 10); quotes stay verbatim.

A line counts only by its own text: the first ` · ` segment that is not a date (the rest of a
rule, pitfall or card line is metadata and evidence), with quoted, parenthesised, backticked and
linked parts removed. What is left is flagged when it looks Turkish (`fold.looks_turkish`), the
same test `multi` uses. The check only lists; `juno fix` corrects a line.
"""

import re
from collections.abc import Mapping

from juno.core import fold, mdscan

Check = tuple[str, str, str]
SHOWN = 5
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\b")
# Single quotes only as whole quotes, never the apostrophe of user's or deploy'u.
QUOTED_RE = re.compile(r"\"[^\"]*\"|“[^”]*”|(?<!\w)'[^'\n]{12,}'(?!\w)")
PAREN_RE = re.compile(r"\([^()]*\)")
CODE_RE = re.compile(r"`[^`]*`")
LINK_RE = re.compile(r"\[\[[^\]]*\]\]|https?://[^\s)]+")
# Names and identifiers are not prose: slugs and paths (kahve-makinesi-ayarlari) and
# capitalised words (Ayşe, Çelik) never make a line Turkish.
IDENT_RE = re.compile(r"[\w']*[-_/.][\w'./-]*")
NAME_RE = re.compile(r"(?<![\w'])[A-ZÇĞİÖŞÜ][\w'\u2019]*")
# Generated from the user's own text and kept verbatim on purpose: the voice examples must stay
# in the language the user writes in, or drafting could not copy it.
VERBATIM_FILES = frozenset({"self/voice.md"})
BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(?:\[[ xX]\]\s+)?")


def own_text(line: str) -> str:
    """The part of a line that is the vault's own writing, not a quote or evidence."""
    text = BULLET_RE.sub("", line.strip())
    segments = [s.strip() for s in text.split(" · ")]
    body = next((s for s in segments if s and not DATE_RE.match(s)), "")
    for pattern in (CODE_RE, LINK_RE, QUOTED_RE):
        body = pattern.sub(" ", body)
    while PAREN_RE.search(body):
        body = PAREN_RE.sub(" ", body)
    for pattern in (IDENT_RE, NAME_RE):
        body = pattern.sub(" ", body)
    return body


def lines_of(text: str) -> list[tuple[int, str]]:
    """Numbered lines outside the front matter and code fences."""
    out: list[tuple[int, str]] = []
    lines = mdscan.rows(text)
    start = 0
    if lines and lines[0].strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), 0)
        start = end + 1
    fenced = False
    for number, line in enumerate(lines[start:], start + 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced or not line.strip():
            continue
        if line.startswith("#") and " · " in line:
            continue  # a card heading: date, key, label, segment
        out.append((number, line))
    return out


def not_english(files: Mapping[str, str]) -> list[str]:
    """`file:line` of every line whose own text looks Turkish, in file order."""
    found: list[str] = []
    for rel, text in sorted(files.items()):
        if rel in VERBATIM_FILES:
            continue
        found += [f"{rel}:{n}" for n, line in lines_of(text) if fold.looks_turkish(own_text(line))]
    return found


def language_checks(files: Mapping[str, str]) -> list[Check]:
    found = not_english(files)
    if not found:
        return [("PASS", "language", "vault text is in English (quotes aside)")]
    more = f", and {len(found) - SHOWN} more" if len(found) > SHOWN else ""
    shown = ", ".join(found[:SHOWN]) + more
    return [
        (
            "WARN",
            "language",
            f"{len(found)} line{'s' if len(found) > 1 else ''} not in English outside quotes "
            f"(core.md: vault text is English, quotes verbatim): {shown}; rewrite one with "
            '`juno fix <file>:<line> --was "<part>" --evidence E "<English line>"`, a rules/ '
            "line with `juno rule add` (the English line) then `juno rule remove` (the old one)",
        )
    ]
