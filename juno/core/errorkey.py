"""A key for "the same error": a hash of the normalised last line of a failed command's output.

Words stay and everything else (paths, numbers, names with other characters) becomes one mark, so
`no matches found: --include=*.py` and `no matches found: *.ts` share a key. Only the hash is
kept; the error text can hold secrets."""

import hashlib
import re

LINE_CHARS = 300
WORDS_KEPT = 12
MIN_WORDS = 2
WORD_RE = re.compile(r"[^\W\d_]{2,}")
EXIT_RE = re.compile(r"\s*Exit code \d+\s*")


def signature(error: str) -> str:
    """The normalised last line, "" when it says too little to compare."""
    lines = [line for line in error[-20000:].splitlines() if line.strip()]
    if not lines or EXIT_RE.fullmatch(lines[-1]):
        return ""
    out: list[str] = []
    words = 0
    for token in lines[-1][-LINE_CHARS:].split():
        bare = token.strip("'\"`().,:;!?[]").casefold()
        if WORD_RE.fullmatch(bare):
            out.append(bare)
            words += 1
        elif not out or out[-1] != "#":
            out.append("#")
    return " ".join(out[:WORDS_KEPT]) if words >= MIN_WORDS else ""


def of(error: str) -> str:
    found = signature(error)
    return hashlib.sha256(found.encode("utf-8")).hexdigest()[:12] if found else ""
