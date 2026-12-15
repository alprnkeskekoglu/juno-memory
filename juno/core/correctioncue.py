"""The correction cue of UserPromptSubmit (#87): does a typed prompt correct the assistant or say
how it should work, rather than describe how a team, a tool or another person works?

Under the narrowed presets the cue words that also describe other people's habits are scoped;
every other cue matches as `fold.has_cue` matches it. Inline code spans are dropped first (fences
and pastes are already gone from the typed text). Other presets keep `fold.has_cue` unchanged.

- English "always", "never", "don't", "do not", "prefer", "from now on" count where they open a
  clause (line start, after `,;!?`, after `.` or `:` and a space, a bracket, a bullet or a spaced
  dash) or after a lead-in that addresses the assistant ("you", "please", "no", "ok", ...).
  Also: "don't" and "do not" after "but", "and", "so", "then", "just" or "also" (no subject, so
  an imperative); "always" and "never" after "sure to", "remember to", "you to", ...; "I" before
  one of the four and "want", "like", "need" or "use"; "prefer" after "I", "I'd" or "I would";
  "from now on" at the end of a clause.
- Turkish "her zaman", "asla", "bundan sonra" sit before a verb-final clause, so their place says
  little: they count unless the clause they are in ends in a describing third-person form
  (`-yor`, `-maz`, `-makta`, the past `-di` and `-miş`, with a plural ending). A second-person
  or first-person ending (folded "yapiyorsun", "kullaniyorum") and an imperative still count.
"""

import functools
import re
from collections.abc import Iterable

from juno.core import fold, prompts

NARROWED_PRESETS = frozenset({"tr", "multi"})
ENGLISH_SCOPED = ("always", "never", "don't", "do not", "prefer", "from now on")
TURKISH_SCOPED = ("her zaman", "asla", "bundan sonra")
CLAUSE_START = r"(?:^|[.:]\s+|[,;!?()\[\]{}>*\u2022\u2014\u2013]\s*|(?<!\S)-\s+)"
BEFORE = r"(?<![a-z0-9'_])"
AFTER = r"(?![a-z0-9_])"
LEAD_IN = r"(?:you(?: should| must)?|please|pls|no|ok|okay|sen|lutfen|hayir|tamam)"
CONJUNCTION = r"(?:but|and|so|then|just|also)"
TO_LEAD = r"(?:sure|remember|try|need|have|you) to"
FIRST_PERSON = r"(?:i|i'd|i would)"
WANT = r"(?:want|like|need|use)"
CLAUSE_END = re.compile(r"[.,;:!?]")
DESCRIBING_TR = re.compile(
    r"(?:yor|maz|mez|ktadir|ktedir|di|ti|du|tu|mis|mus)(?:lar|ler)?(?:di|du)?$"
)


def norm(text: str, preset: str) -> str:
    return fold.fold(text, preset).replace("\u2019", "'")


@functools.lru_cache(maxsize=64)
def english_re(cue: str) -> re.Pattern[str]:
    word = re.escape(cue)
    forms = [rf"(?:{CLAUSE_START}|{BEFORE}{LEAD_IN}\s+){word}{AFTER}"]
    if cue in ("don't", "do not"):
        forms.append(rf"{BEFORE}{CONJUNCTION}\s+{word}{AFTER}")
    if cue in ("always", "never"):
        forms.append(rf"{BEFORE}{TO_LEAD}\s+{word}{AFTER}")
    if cue in ("always", "never", "don't", "do not"):
        forms.append(rf"{BEFORE}i\s+{word}\s+{WANT}{AFTER}")
    if cue == "prefer":
        forms.append(rf"{BEFORE}{FIRST_PERSON}\s+{word}{AFTER}")
    if cue == "from now on":
        forms.append(rf"{BEFORE}{word}\s*(?:[.,;:!?]|$)")
    return re.compile("|".join(forms))


@functools.lru_cache(maxsize=16)
def turkish_re(cue: str) -> re.Pattern[str]:
    return re.compile(rf"{BEFORE}{re.escape(cue)}{AFTER}")


def turkish_hit(cue: str, line: str) -> bool:
    for found in turkish_re(cue).finditer(line):
        end = CLAUSE_END.search(line, found.end())
        words = line[found.start() : end.start() if end else len(line)].split()
        if not DESCRIBING_TR.search(words[-1]):
            return True
    return False


def addresses_assistant(text: str, cues: Iterable[str], preset: str) -> bool:
    if preset not in NARROWED_PRESETS:
        return fold.has_cue(text, cues, preset)
    text = prompts.CODE_SPAN_RE.sub(" ", text)
    english = {norm(cue, preset) for cue in ENGLISH_SCOPED}
    turkish = {norm(cue, preset) for cue in TURKISH_SCOPED}
    items = [norm(cue, preset) for cue in fold.for_text(cues, text, preset)]
    plain = [cue for cue in items if cue not in english | turkish]
    if plain and fold.has_cue(text, plain, preset):
        return True
    lines = [norm(line, preset) for line in text.splitlines()]
    return any(
        english_re(cue).search(line) if cue in english else turkish_hit(cue, line)
        for cue in items
        if cue in english | turkish
        for line in lines
    )
