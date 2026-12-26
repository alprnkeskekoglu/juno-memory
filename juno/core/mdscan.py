"""The lines of a Markdown file and which of them are code or comment (#117, #124). Pure, linear.

Every reader and writer of the vault asks here, so that they agree: a line ends at "\\n" only (a
U+2028, a form feed or a "\\r" is a character of its line), a fence closes at a mark of its own
character that is at least as long, and a comment reaches from `<!--` to `-->` over any lines. A
fence or comment that is never closed is none: a slip must not hide the rest of a file. A comment
mark in a fence is code, a fence mark in a comment is comment."""

import re
from dataclasses import dataclass

MARK_RE = re.compile(r"\s*(`{3,}|~{3,})(.*)", re.S)
OPEN, CLOSE = "<!--", "-->"


def rows(text: str) -> list[str]:
    """The lines of a text as `str.splitlines` counts them, but cut at "\\n" only."""
    lines = text.split("\n")
    if not lines[-1]:
        lines.pop()
    return lines


@dataclass(frozen=True)
class Scan:
    fences: list[tuple[int, int]]  # [first, end) rows of each closed fence, both marks included
    comments: list[tuple[int, int]]  # [first, end) rows each comment touches
    bare: list[str]  # the lines without their comments
    code: list[bool]  # a row of a fence
    hidden: list[bool]  # a row that holds nothing but comment

    @property
    def dead(self) -> list[bool]:
        """Rows that are no Markdown of their own: no heading, no item."""
        return [a or b for a, b in zip(self.code, self.hidden, strict=True)]


class Closers:
    """Where the fence opened by a mark ends. A search that failed fails for every longer mark, so
    a file of nothing but opening marks stays cheap."""

    def __init__(self, lines: list[str]) -> None:
        self.marks: dict[str, list[tuple[int, int]]] = {"`": [], "~": []}
        for i, line in enumerate(lines):
            found = MARK_RE.fullmatch(line)
            if found and not found[2].strip():
                self.marks[found[1][0]].append((i, len(found[1])))
        self.at = {"`": 0, "~": 0}
        self.never: dict[str, int] = {}

    def after(self, row: int, mark: str) -> int | None:
        char, size = mark[0], len(mark)
        marks = self.marks[char]
        if size >= self.never.get(char, size + 1):
            return None
        while self.at[char] < len(marks) and marks[self.at[char]][0] <= row:
            self.at[char] += 1
        for i in range(self.at[char], len(marks)):
            if marks[i][1] >= size:
                return marks[i][0]
        self.never[char] = size
        return None


def scan(lines: list[str]) -> Scan:
    fences: list[tuple[int, int]] = []
    comments: list[tuple[int, int]] = []
    bare = list(lines)
    code, hidden = [False] * len(lines), [False] * len(lines)
    closers = Closers(lines)
    last = next((i for i in reversed(range(len(lines))) if CLOSE in lines[i]), -1)
    row = 0
    while row < len(lines):
        found = MARK_RE.fullmatch(lines[row])
        if found and not (found[1][0] == "`" and "`" in found[2]):
            end = closers.after(row, found[1])
            if end is not None:
                fences.append((row, end + 1))
                code[row : end + 1] = [True] * (end + 1 - row)
                row = end + 1
                continue
        if OPEN not in lines[row] or row > last:
            row += 1
            continue
        row = strip(lines, bare, comments, row, last)
    for first, end in comments:
        for i in range(first, end):
            hidden[i] = not bare[i].strip()
    return Scan(fences, comments, bare, code, hidden)


def strip(
    lines: list[str], bare: list[str], comments: list[tuple[int, int]], row: int, last: int
) -> int:
    """Take the comments that open in this row out of `bare`; the row to go on with."""
    left, at, first = "", 0, row
    while (start := lines[row].find(OPEN, at)) >= 0:
        end, stop = row, lines[row].find(CLOSE, start + len(OPEN))
        while stop < 0 and end < last:
            end += 1
            stop = lines[end].find(CLOSE)
        if stop < 0:
            break  # never closed
        left += lines[row][at:start]
        if end > row:
            bare[row] = left
            bare[row + 1 : end] = [""] * (end - row - 1)
            left = ""
        row, at = end, stop + len(CLOSE)
        if comments and comments[-1][1] > first:
            comments[-1] = (comments[-1][0], end + 1)
        else:
            comments.append((first, end + 1))
    bare[row] = left + lines[row][at:]
    return row + 1


def live_rows(text: str) -> list[str]:
    """The lines of a text, an empty one for each that is only comment: every line keeps its
    number, and nobody counts, shows or merges what somebody commented out."""
    lines = rows(text)
    if OPEN not in text:
        return lines
    hidden = scan(lines).hidden
    return ["" if gone else x for x, gone in zip(lines, hidden, strict=True)]


def shown(text: str) -> str:
    """The text without comments, and without the lines that held nothing else."""
    if OPEN not in text:
        return text
    found = scan(text.split("\n"))
    kept = [x for x, gone in zip(found.bare, found.hidden, strict=True) if not gone]
    return "\n".join(kept).strip("\n")
