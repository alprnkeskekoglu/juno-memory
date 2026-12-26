import re

from juno.core import fold

DOTLESS_I = "\N{LATIN SMALL LETTER DOTLESS I}"
STEM_MIN = 3
PREFIX_MIN = 4
STEM_MAX_CANDIDATES = 24
MAX_SUFFIXES = 2
NORM = str.maketrans("ıüöşçğ", "iuoscg")
VOWELS = "aeiou"
NO_CLUSTER_END = "aeioubcdgkp"
SOFTEN_BACK = {"b": "p", "d": "t", "g": "k"}
# "-daki" is one ending (what is in the ...), so `dosyalardaki` still has a strip left for "-lar".
SUFFIXES = (
    "ndaki", "ndeki", "daki", "deki", "taki", "teki",
    "nin", "nun", "den", "dan", "ten", "tan",
    "ler", "lar", "si", "su", "de", "da", "te", "ta",
    "ye", "ya", "yi", "yu", "ni", "nu", "ne", "na", "in", "un",
    "e", "a", "i", "u",
)  # fmt: skip
KI_RE = re.compile(r"[dt][ae]ki$")
# "-iyor" with its person and past endings: `yaziliyor`, `cokuyordu`, `tutuyoruz`.
PROGRESSIVE_RE = re.compile(
    r"[iu]yor(?:um|sun|uz|sunuz|lar)?(?:(?:d[iu]|m[iu]s)(?:m|n|k|n[iu]z|lar|um|sun|uz)?)?$"
)


def norm(word: str) -> str:
    return word.translate(NORM)


def strip_chain(word: str) -> list[tuple[str, str]]:
    """(stem, innermost suffix) pairs for up to MAX_SUFFIXES stripped suffixes."""
    shape = norm(word)
    out: list[tuple[str, str]] = []
    layer = [(len(word), "")]
    for _ in range(MAX_SUFFIXES):
        nxt: list[tuple[int, str]] = []
        for end, _last in layer:
            for suf in SUFFIXES:
                cut = end - len(suf)
                if suf == "i" and KI_RE.search(shape[:end]):
                    continue  # the `i` of "-daki" is no ending of its own
                if cut >= STEM_MIN and shape[:end].endswith(suf):
                    nxt.append((cut, suf))
        out += [(word[:cut], suf) for cut, suf in nxt]
        layer = nxt
    return out


def verb_stems(word: str) -> list[tuple[str, str]]:
    """The verb under "-iyor", without and with the vowel before "yor": it belongs to the ending
    in `cok-uyor` and to the verb in `oku-yor`."""
    match = PROGRESSIVE_RE.search(norm(word))
    if not match:
        return []
    cuts = (match.start(), match.start() + 1)
    return [(word[:cut], "yor") for cut in cuts if cut >= STEM_MIN]


def variants(stem: str, suffix: str, preset: str) -> list[str]:
    found = [stem]
    if suffix[0] in VOWELS:
        if stem[-1] in SOFTEN_BACK:
            found.append(stem[:-1] + SOFTEN_BACK[stem[-1]])
        shape = norm(stem)
        if (
            len(shape) >= 3
            and shape[-1] not in NO_CLUSTER_END
            and shape[-2] not in VOWELS
            and sum(c in VOWELS for c in shape) == 1
        ):
            inserts = ("i", "u") if fold.turkish(preset) else ("i", DOTLESS_I, "u")
            found += [stem[:-1] + v + stem[-1] for v in inserts]
    return found


def stem_term(stem: str) -> str:
    return f'"{stem}"*' if len(stem) >= PREFIX_MIN else f'"{stem}"'


def candidates(word: str, preset: str = "none") -> list[str]:
    """Candidate Turkish stems of an inflected word (lowercase, already folded to the index form).

    Suffixes are stripped (at most two), consonant softening and vowel drop are
    undone only before a vowel-initial suffix, and a stem shorter than STEM_MIN
    is dropped, so "evde" yields nothing. Stems of PREFIX_MIN or more letters
    match as FTS5 prefixes (see stem_term), three-letter stems only as whole words.
    """
    if not word.isalpha():
        return []
    out: dict[str, None] = {}
    for stem, suffix in verb_stems(word) + strip_chain(word):
        for cand in variants(stem, suffix, preset):
            if len(cand) >= STEM_MIN and cand != word:
                out[cand] = None
    return list(out)[:STEM_MAX_CANDIDATES]
