"""Bare wikilinks made exact where a file name is shared.

A repo has `projects/<repo>.md`, `handoffs/<repo>.md` and often `rules/repos/<repo>.md` and a hub;
a ticket has `tasks/<KEY>.md` and `handoffs/<KEY>.md`. A bare `[[<repo>]]` names all of them:
Juno resolves it by its folder order (`links.bare_rank`), another reader of the vault may pick
any. A bare link whose name more than one file shares is written as the path Juno resolves it
to, with the old text kept as the shown alias: `[[alpha]]` becomes
`[[projects/alpha|alpha]]`. Every reader resolves it to the same file, and the text reads the
same. Generated, archived and rule files are never rewritten.
"""

import re

from juno.core import links

SKIPPED = ("rules/", "protocol/", "archive/", "_generated/", ".")
SKIPPED_FILES = frozenset({"core.md"})
CODE_RE = re.compile(r"(`+)(.*?)\1")


def applies(rel: str) -> bool:
    return rel.endswith(".md") and rel not in SKIPPED_FILES and not rel.startswith(SKIPPED)


def _exact(raw: str, index: links.LinkIndex) -> str | None:
    """The new inside of `[[raw]]`, or None to leave it."""
    sep = "\\|" if "\\|" in raw else "|"
    head, _, alias = raw.partition(sep)
    target = links.link_target(raw)
    if not target or "/" in target or "\\" in target:
        return None
    stem = links.key_of(target).removesuffix(".md")
    if len(index["stems"].get(stem, [])) < 2:
        return None
    found = links.resolve_link(target, index)
    if found is None:
        return None
    anchor = head.partition("#")[2]
    path = found.removesuffix(".md") + (f"#{anchor}" if anchor else "")
    return f"{path}{sep}{alias or head.rstrip(chr(92)).strip()}"


def _line(line: str, index: links.LinkIndex) -> tuple[str, int]:
    count = 0

    def swap(match: re.Match[str]) -> str:
        nonlocal count
        new = _exact(match.group(1), index)
        if new is None:
            return match.group(0)
        count += 1
        return f"[[{new}]]"

    pieces: list[str] = []
    pos = 0
    for code in CODE_RE.finditer(line):  # inline code stays as written
        pieces.append(links.LINK_RE.sub(swap, line[pos : code.start()]))
        pieces.append(code.group(0))
        pos = code.end()
    pieces.append(links.LINK_RE.sub(swap, line[pos:]))
    return "".join(pieces), count


def exact(text: str, index: links.LinkIndex) -> tuple[str, int]:
    """The text with its shared-name bare links made exact, and how many changed. Front matter
    and fenced code are left alone."""
    lines = text.split("\n")
    fence: str | None = None
    total = 0
    for number in range(links.body_start(lines), len(lines)):
        line = lines[number]
        mark = links.FENCE_RE.match(line)
        if mark:
            fence = (
                mark.group(1)
                if fence is None
                else (None if mark.group(1)[0] == fence[0] else fence)
            )
            continue
        if fence is not None or "[[" not in line:
            continue
        lines[number], count = _line(line, index)
        total += count
    return "\n".join(lines), total
