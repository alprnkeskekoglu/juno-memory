"""The knowledge files of one hook call share `KNOWLEDGE_CHARS` characters (#117). Pure.

Each file gets an equal part of what is left, `FILE_CHARS` at least, and leaves what it does not
use to the next. Files for which that is not enough are named in one line, not claimed: the next
call that matches them can still show them."""

from collections.abc import Collection, Mapping

from juno.core import knowblock
from juno.core.view import VaultView

KNOWLEDGE_CHARS = knowblock.KNOWLEDGE_CHARS
FILE_CHARS = 240
NAMES_CHARS = 300  # the line that names the files without room


class Room:
    def __init__(self, files: int) -> None:
        """`files`: how many of them matched the call."""
        self.files = files
        self.left = KNOWLEDGE_CHARS
        self.named: list[str] = []

    def block(
        self,
        view: VaultView,
        relpath: str,
        found: Collection[str],
        marks: Mapping[str, str] | None,
        budget: int,
    ) -> knowblock.Block:
        tight = self.named or self.files * FILE_CHARS > self.left
        free = self.left - (NAMES_CHARS if tight else 0)
        share = max(free // max(self.files, 1), FILE_CHARS)
        self.files -= 1
        if free >= FILE_CHARS:
            made = knowblock.block(view, relpath, found, marks, budget=min(budget, share))
            if made.missed and share < KNOWLEDGE_CHARS:
                # A block that cannot say its lines even alone names the file for good.
                alone = knowblock.block(view, relpath, found, marks)
                made = made if alone.missed else knowblock.Block("", [])
            if made.text and len(made.text) < free:
                return made
        if not view.hidden(relpath, view.read(relpath)):
            self.named.append(relpath)
        return knowblock.Block("", [])

    def shown(self, block: str) -> None:
        self.left -= len(block) + 1

    def line(self) -> str:
        """The files without room: how many and as many paths as fit."""
        if not self.named:
            return ""
        count = len(self.named)
        head = f"[Knowledge] {count} more matching file{'s' if count > 1 else ''} not shown: "
        tail = f" (and {count} more)"
        paths: list[str] = []
        for path in self.named:
            if len(head) + len(", ".join([*paths, path])) + len(tail) >= NAMES_CHARS:
                break
            paths.append(path)
        rest = count - len(paths)
        return head + ", ".join(paths) + (f" (and {rest} more)" if rest else "")
