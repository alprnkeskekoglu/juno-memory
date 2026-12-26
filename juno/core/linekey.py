"""The name of a vault line: a hash of what it says, not of its triggers, source or date (#129).

A new trigger or a move to another file keeps the line's evidence and its doubtful mark, and an
edit of the text ends the mark. The hooks load this module on every tool call, so it stays small."""

import hashlib
import re

from juno.core import fold, pitfallfmt

SOURCE_RE = re.compile(r"; segment [0-9a-f]{8}\)\.?$")
SHOWN_RE = re.compile(r"unconfirmed; check with juno evidence (w-[0-9a-f]{8}) before use")


def source_start(line: str) -> int:
    """Where the `(evidence; segment 1234abcd).` of a fact line starts, or its length."""
    found = SOURCE_RE.search(line)
    if not found:
        return len(line)
    depth = 0
    for at in range(line.rindex(")"), -1, -1):
        depth += (line[at] == ")") - (line[at] == "(")
        if not depth:
            return at
    return len(line)


def statement(line: str) -> str:
    """What a line says: no bullet, triggers, source or date."""
    text = line[2:] if line.startswith("- ") else line
    text = text.split(pitfallfmt.SEP)[0]
    return text[: source_start(text)].strip().rstrip(".").strip()


def key(line: str) -> str:
    return hashlib.sha256(fold.fold(statement(line)).encode("utf-8")).hexdigest()[:16]


def suffix(wid: str) -> str:
    return f"unconfirmed; check with juno evidence {wid} before use"
