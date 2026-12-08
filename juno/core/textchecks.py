import re

from juno.core import fold

SECOND_PERSON_RE = re.compile(r"(?i)(?<![\w-])you(?:r|rs|rself)?(?![\w-])")
ANCHOR_RE = re.compile(r"[\w./-]{4,}")
# Quoted spans on one line ("...", “...”, `...`) and `>` quote lines: a drafted message the card
# quotes may say "you"; the card's own words may not. Apostrophes are not quote marks.
QUOTED_RE = re.compile(r'"[^"\n]*"|“[^”\n]*”|`[^`\n]*`|^[ \t]*>.*$', re.M)


def unquoted(text: str) -> str:
    """The text with its quoted spans and quote lines blanked out."""
    return QUOTED_RE.sub(" ", text)


def text_field(value: object) -> str:
    return " ".join(fold.nfc(value).split()) if isinstance(value, str) else ""


def as_list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def anchored(evidence: str, digest: str) -> bool:
    haystack = (digest or "").casefold()
    tokens = [t for t in ANCHOR_RE.findall(evidence) if re.search(r"[\d/._-]", t)]
    return any(t.casefold() in haystack for t in tokens) or (
        " ".join(evidence.split()).casefold() in haystack
    )
