"""A reply that says it saved something to memory when no vault write ran in that turn.

The model can write "saved to memory" without calling `juno`; the Stop hook catches the claim
so the next turn either makes the write or corrects the claim.
"""

import re

from juno.core import textchecks

# "the memory module", "the vault path": code being talked about, not a save
CODE_NOUN = (
    r"(?!\s+(?:module|file|code|tests?|class|function|layer|system|plugin|repo|folder|path|"
    r"index|search|feature|tool|hook|limit|usage|leak)\b)"
)
EN_MEMORY = r"(?:the\s+|your\s+|my\s+)?(?:memory|vault)\b" + CODE_NOUN
TR_MEMORY = r"\b(?:vault|hafıza|bellek)'?(?:y?a|e)\b"  # noqa: RUF001
TR_VERB = r"(?:kaydettim|ekledim|yazdım|not ettim|not aldım)"  # noqa: RUF001
CLAIM_RE = re.compile(
    r"\bI(?:'ve| have)?\s+(?:also\s+|just\s+)?"
    r"(?:saved|stored|added|noted|recorded|written|wrote|logged)\b[^.\n]{0,40}?"
    r"\b(?:to|in|into)\s+" + EN_MEMORY + r"|"
    r"^\s*(?:saved|noted|added|stored)\b[^.\n]{0,40}?\b(?:to|in|into)\s+" + EN_MEMORY + r"|"
    r"\bI(?:'ll| will) remember\b|"
    + TR_MEMORY
    + r"\s+(?:da\s+|de\s+)?(?:(?!\w+(?:arak|erek)\b)\w+\s+)?"
    + TR_VERB
    + r"|"
    + TR_VERB
    + r"\s*\(?"
    + TR_MEMORY,
    re.I | re.M,
)
WRITE_ID_RE = re.compile(r"\bw-[0-9a-f]{8}\b")


def claims_save(message: str) -> bool:
    """True when the reply claims a memory save and quotes no write id."""
    plain = textchecks.unquoted(message)
    return bool(CLAIM_RE.search(plain)) and not WRITE_ID_RE.search(message)


NOTE = (
    "Juno: your last reply says it saved something to memory, but no `juno` write ran in that "
    "turn, so nothing was saved. Make the write now with the right `juno` verb (it prints a "
    "write id), or tell the user it was not saved."
)
