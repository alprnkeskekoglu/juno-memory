"""Does the repo's knowledge already say what a moved Gotchas line says (#117)?

`SAME`: a line, or one whole sentence of it, has the same words, so a second copy adds nothing:
the profile line goes to the archive. `NEAR`: almost the same text. The difference may be the
fact itself (a limit of 3 or 5), so nobody but the user merges the two: the line stays."""

import difflib
import re
from collections.abc import Sequence

from juno.core import fold, writegate
from juno.core.overflowkeys import text_of

SENTENCE_RE = re.compile(r"(?<=[.;])\s+")
MIN_SENTENCE = 20
SAME, NEAR = "same", "near"


def plain(line: str, preset: str) -> str:
    """The words of a line: no bullet, fields, code or bold marks, or end stop."""
    text = re.sub(r"\s*\([^()]*segment [0-9a-f]{8}\)", "", text_of(line))
    return fold.fold(re.sub(r"[`*]", "", text), preset).rstrip(".; ")


def says(line: str, preset: str) -> set[str]:
    whole = plain(line, preset)
    parts = [x.rstrip(".; ") for x in SENTENCE_RE.split(whole)]
    return {whole, *(x for x in parts if len(x) >= MIN_SENTENCE)}


class Lines:
    """The knowledge lines of one repo, as (file, line)."""

    def __init__(self, rows: Sequence[tuple[str, str]], preset: str) -> None:
        self.preset = preset
        self.said: dict[str, str] = {}
        self.texts: list[tuple[str, str]] = []
        for rel, line in rows:
            if not line.startswith("- "):
                continue
            self.texts.append((rel, plain(line, preset)))
            for text in says(line, preset):
                self.said.setdefault(text, rel)

    def find(self, line: str) -> tuple[str, str] | None:
        """(SAME or NEAR, the file that says it), or None for a new fact."""
        text = plain(line, self.preset)
        if text in self.said:
            return SAME, self.said[text]
        matcher = difflib.SequenceMatcher(None, "", text, autojunk=False)
        for rel, have in self.texts:
            matcher.set_seq1(have)
            if (
                matcher.real_quick_ratio() >= writegate.NEAR_RATIO
                and matcher.quick_ratio() >= writegate.NEAR_RATIO
                and matcher.ratio() >= writegate.NEAR_RATIO
            ):
                return NEAR, rel
        return None
