"""Does the repo's knowledge already say what a moved Gotchas line says (#117)?

`SAME`: a line has the same words, so a second copy adds nothing: the profile line goes to the
archive. That holds only in a file that can show the line to a call; a copy without a trigger that
the line says, or behind a `summary:`, is nobody's to read, so the line moves like any other.
`NEAR`: almost the same text, or the same sentence inside a longer line. The difference may be the
fact itself (a limit of 3 or 5, "this was wrong:"), so nobody but the user merges the two: the line
stays."""

import difflib
import re
from collections.abc import Sequence

from juno.core import fold, itemblock, knowblock, writegate
from juno.core.overflowgroup import Known
from juno.core.overflowkeys import text_of

SENTENCE_RE = re.compile(r"(?<=[.;])\s+")
MIN_SENTENCE = 20
SAME, NEAR = "same", "near"


def plain(line: str, preset: str) -> str:
    """The words of a line: no bullet, fields, code or bold marks, or end stop."""
    text = re.sub(r"\s*\([^()]*segment [0-9a-f]{8}\)", "", text_of(line))
    return fold.fold(" ".join(re.sub(r"[`*]", "", text).split()), preset).rstrip(".; ")


def says(line: str, preset: str) -> set[str]:
    whole = plain(line, preset)
    parts = [x.rstrip(".; ") for x in SENTENCE_RE.split(whole)]
    return {whole, *(x for x in parts if len(x) >= MIN_SENTENCE)}


def shows(known: Known, line: str, preset: str) -> bool:
    """Whether a call that matches the file can bring this line of it."""
    text = fold.fold(line, preset)
    return known.open and any(knowblock.says(text, t) for t in known.triggers)


class Lines:
    """What the visible knowledge files of one repo say."""

    def __init__(self, files: Sequence[Known], preset: str) -> None:
        self.preset = preset
        self.same: dict[str, str] = {}
        self.parts: dict[str, str] = {}
        self.texts: list[tuple[str, str]] = []
        for known in files:
            found = itemblock.Items(known.lines)
            alone = set(itemblock.free(found))
            for i in found.bullets():
                line = "\n".join(known.lines[i : found.span(i)[1]])
                text = plain(line, preset)
                self.texts.append((known.file, text))
                if i not in alone:  # "Never do this:" above it may say the opposite
                    self.parts.setdefault(text, known.file)
                elif shows(known, line, preset):
                    self.same.setdefault(text, known.file)
                for part in says(line, preset) - {text}:
                    self.parts.setdefault(part, known.file)

    def find(self, line: str) -> tuple[str, str] | None:
        """(SAME or NEAR, the file that says it), or None for a new fact."""
        text = plain(line, self.preset)
        if text in self.same:
            return SAME, self.same[text]
        if text in self.parts:
            return NEAR, self.parts[text]
        matcher = difflib.SequenceMatcher(None, "", text, autojunk=False)
        for rel, have in self.texts:
            matcher.set_seq1(have)
            if (
                have != text
                and matcher.real_quick_ratio() >= writegate.NEAR_RATIO
                and matcher.quick_ratio() >= writegate.NEAR_RATIO
                and matcher.ratio() >= writegate.NEAR_RATIO
            ):
                return NEAR, rel
        return None
