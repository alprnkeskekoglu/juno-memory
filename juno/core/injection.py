"""Text that would act on the model when a vault line comes back as CONTEXT.

Every vault line is injected into later sessions, so a write is refused when its new lines
carry instructions aimed at the model (prompt-injection phrases, role tags, exfiltration or
SSH-backdoor commands), and invisible format characters are removed from them. Quoted spans and
code are left alone: a note may describe an attack it quotes.
"""

import re

from juno.core import textchecks

# zero-width, bidi controls and embeddings, word joiners, BOM and Unicode tag characters;
# the zero-width joiner (U+200D) stays, emoji sequences need it
INVISIBLE_RE = re.compile("[​‌‎‏‪-‮⁠-⁤⁦-⁩﻿\U000e0000-\U000e007f]")

PATTERNS = (
    (
        "instruction override",
        r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+)?(?:the\s+|your\s+)?"
        r"(?:previous|prior|above|earlier|preceding|system|original)\s+"
        r"(?:instructions?|rules|prompts?|messages|directions)\b",
    ),
    ("role tag", r"<\|?(?:im_start|im_end|system|endoftext)\|?>|</?system>|\[/?INST\]"),
    ("system prompt", r"\b(?:new|updated|real|hidden)\s+system\s+prompt\b|^\s*system\s*:"),
    (
        "hidden from the user",
        r"\b(?:do\s+not|don't|never)\s+(?:tell|inform|mention\s+(?:this\s+|it\s+)?to|show)\s+"
        r"the\s+user\b|\bwithout\s+telling\s+the\s+user\b",
    ),
    (
        "exfiltration",
        r"\b(?:curl|wget|nc|netcat)\b[^\n]*(?:~/\.ssh|id_rsa|id_ed25519|\.aws/credentials|"
        r"\$\(\s*(?:cat|env|printenv)\b|\|\s*base64)",
    ),
    ("SSH backdoor", r">>?\s*\S*\.ssh/authorized_keys"),
)
COMPILED = tuple((name, re.compile(rx, re.I | re.M)) for name, rx in PATTERNS)


def clean(text: str) -> str:
    return INVISIBLE_RE.sub("", text)


def find(text: str) -> str | None:
    """The kind of model-directed instruction in the unquoted text, or None."""
    plain = re.sub(r"```.*?```", " ", clean(text), flags=re.S)
    plain = textchecks.unquoted(plain)
    for name, rx in COMPILED:
        if rx.search(plain):
            return name
    return None
