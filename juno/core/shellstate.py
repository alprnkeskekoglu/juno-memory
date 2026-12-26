"""What is certain about the shell while a command is followed (#118): folder, variables, functions.
A value that may have been set on another way through the command is unknown."""

import os
import re
from dataclasses import dataclass, field, replace

from juno.core.shellscan import MARK, Token

VAR_RE = re.compile(r"\$(?:\{(\w+)\}|(\w+))")


@dataclass(frozen=True)
class Event:
    kind: str
    path: str  # the directory of a commit or switch, the file or directory of a write
    # The branch a switch goes to, `-` for the one before, `?` for an unknown one; of a commit the
    # branch that was named (`git push origin other`), empty for the one checked out.
    target: str = ""
    how: str = ""  # of a write, `shellfiles`
    files: tuple[str, ...] = ()  # the names a copy gets when `path` is a folder


@dataclass
class State:
    cwd: str | None
    home: str
    names: dict[str, str | None] = field(default_factory=dict)
    pushed: list[str | None] = field(default_factory=list)
    functions: dict[str, list[Token]] = field(default_factory=dict)
    depth: int = 0
    maybe: bool = False  # in a branch that may not have run
    dead: bool = False  # past an `exit`

    def copy(self, maybe: bool | None = None) -> State:
        return replace(
            self,
            names=dict(self.names),
            pushed=list(self.pushed),
            functions=dict(self.functions),
            maybe=self.maybe if maybe is None else maybe,
        )

    def become(self, other: State) -> None:
        self.cwd, self.names, self.pushed = other.cwd, other.names, other.pushed
        self.functions, self.dead = other.functions, other.dead

    def expand(self, text: str) -> str:
        """`text` with the variables that are known; a `$` that stays marks an unknown one."""

        def value(match: re.Match[str]) -> str:
            name = match.group(1) or match.group(2)
            known = {"HOME": self.home, "PWD": self.cwd, **self.names}.get(name)
            return match.group() if known is None else known

        return VAR_RE.sub(value, text)

    def path(self, text: str) -> str | None:
        """The absolute path a word names, or None when it cannot be known."""
        if text == "~" or text.startswith("~/"):
            text = self.home + text[1:]
        text = self.expand(text)
        if not text or "$" in text or MARK in text or text.startswith("~"):
            return None
        if not self.cwd and not text.startswith("/"):
            return None
        return os.path.normpath(os.path.join(self.cwd or "/", text))

    def move(self, text: str | None) -> None:
        relative = text is not None and not text.startswith(("/", "~", "."))
        unknown = text in (None, "-") or self.maybe or (relative and "CDPATH" in self.names)
        self.cwd = None if unknown or text is None else self.path(text)

    def name(self, name: str, value: str | None) -> None:
        self.names[name] = None if self.maybe or value is None or "$" in value else value


def merged(a: State | None, b: State) -> State:
    """What is certain after two ways a command may have gone; one that ended in `exit` is out."""
    if a is None or a.dead:
        return b.copy()
    if b.dead:
        return a.copy()
    out = a.copy(maybe=a.maybe and b.maybe)
    out.cwd = a.cwd if a.cwd == b.cwd else None
    out.pushed = list(a.pushed) if a.pushed == b.pushed else []
    for name in a.names.keys() | b.names.keys():
        value = a.names.get(name)
        out.names[name] = value if value == b.names.get(name) else None
    out.functions |= b.functions
    return out
