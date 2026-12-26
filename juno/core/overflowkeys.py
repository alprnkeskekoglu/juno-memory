"""What a Gotchas line is about (#117): the specific names in its text, in reading order.

A knowledge file made by the overflow move needs one trigger that is specific by what it is: a
file, a path, a flag, a command or an identifier. A word of prose never counts, however often it
occurs, so a line that has only `number` and `public` stays in the profile. This looks at the
shape of a word and at how it is written (in backticks or not), not at a list of common words."""

import re
from collections.abc import Iterable
from dataclasses import replace

from juno.core import fold, topics, triggerprop

FILE, PATH, FLAG, COMMAND, NAME = range(5)  # most specific first
EXTENSIONS = frozenset(
    """bash bat c cc cfg cjs conf cpp cs css csv db env go gradle graphql h hpp html ini ipynb
    j2 java js json jsx kt kts lock log lua md mjs mk php plist proto ps1 py rb rs scss sh sql
    sqlite sqlite3 svelte swift tf toml tpl ts tsx txt vue xml yaml yml zsh""".split()
)
PRODUCTS = frozenset("node.js next.js vue.js nuxt.js three.js d3.js".split())  # not files
USUAL_FLAGS = frozenset("--help --version --verbose --quiet".split())
SPAN_RE = re.compile(r"`([^`\n]+)`")
FLAG_RE = re.compile(r"(?<![\w-])--[A-Za-z0-9][\w-]{2,}")
COMMAND_RE = re.compile(r"[\w./-]+(?: [\w./:@=-]+){1,3}")
CAMEL_RE = re.compile(r"[a-z]\w*[A-Z]")
FIELD_RE = re.compile(r"(?:[a-z]+:? )?20\d\d-\d\d-\d\d|pinned|src: .*")
KEYS_MAX = 8
# A token in a quarter of the knowledge files is "common" (triggerprop). In a small vault that is
# two files, which says nothing against a file or path name: those need this many.
COMMON_FILES = 8


def kind(trigger: str) -> int:
    """The class of a trigger, by its shape."""
    if " " in trigger:
        return COMMAND
    if trigger.startswith("-"):
        return FLAG
    stem, dot, ext = trigger.rsplit("/", 1)[-1].rpartition(".")
    if dot and stem and ext in EXTENSIONS and trigger not in PRODUCTS:
        return FILE
    return PATH if "/" in trigger else NAME


def text_of(line: str) -> str:
    """What the line says: no bullet, date, source or pin field at its end; a ` · ` inside the
    text is part of the text. An item of several lines may have the fields after any of them."""
    if "\n" in line:
        return "\n".join(text_of(x) for x in line.split("\n"))
    parts = line.removeprefix("- ").rstrip().split(" · ")
    while len(parts) > 1 and FIELD_RE.fullmatch(parts[-1].strip()):
        parts.pop()
    return " · ".join(parts)


def specific(word: str, raw: str, coded: bool) -> bool:
    """`word` is folded, `raw` as written, `coded` whether it stands in backticks."""
    if len(word) < triggerprop.MIN_SPECIFIC or word in topics.GENERIC_TRIGGERS:
        return False
    shape = kind(word)
    if shape == FILE:
        return True
    if word[0].isdigit() or not any(c.isalpha() for c in word) or word in PRODUCTS:
        return False  # a size, a range, a version
    if shape == PATH:  # `and/or` is prose; `src/api` in backticks or three parts are not
        return coded or word.count("/") > 1 or not word.replace("/", "").isalpha()
    if word.replace("-", "").isalpha():  # `disk-cleanup` as code; "read-only" is prose
        return coded and ("-" in word or bool(CAMEL_RE.match(raw)))
    return re.fullmatch(r"v[\d.x]+", word) is None


def found_words(text: str) -> Iterable[tuple[int, str, bool]]:
    """(position, word as written, in backticks) of every candidate."""
    spans = [(m.start(1), m.end(1)) for m in SPAN_RE.finditer(text)]
    for m in SPAN_RE.finditer(text):
        if COMMAND_RE.fullmatch(m.group(1)):
            yield m.start(1), m.group(1), True
    for m in FLAG_RE.finditer(text):
        yield m.start(), m.group(), True
    for m in triggerprop.WORD_RE.finditer(text):
        lead = len(m.group()) - len(m.group().lstrip("./-_"))
        at = m.start() + lead
        yield at, m.group().strip("./-_"), any(a <= at < b for a, b in spans)


def line_triggers(line: str, preset: str, vocab: triggerprop.Vocab) -> list[str]:
    """The specific names of one line, first named first, each once."""
    names = frozenset(w for w in vocab.common if vocab.docs.get(w, 0) >= COMMON_FILES)
    paths = replace(vocab, common=names)
    found: list[tuple[int, str]] = []
    for at, raw, coded in found_words(text_of(line)):
        word = fold.fold(raw, preset)
        shape = kind(word)
        if shape == FLAG:
            ok = word not in USUAL_FLAGS and topics.trigger_problem(word) is None
        elif shape == COMMAND:
            ok = topics.is_specific(word) and topics.trigger_problem(word) is None
            ok = ok and not any(triggerprop.path_noise(w, w, vocab) for w in word.split())
        else:
            known = vocab if shape == NAME else paths
            ok = specific(word, raw, coded) and triggerprop.usable(word, known, raw)
            base, raw_base = word.rsplit("/", 1)[-1], raw.rsplit("/", 1)[-1]
            if (
                not ok
                and shape == FILE
                and base != word
                and triggerprop.usable(base, paths, raw_base)
            ):
                word, ok = base, True  # `tasks/run.py` reads like a vault path; its name does not
        if ok and word not in [w for _, w in found]:
            found.append((at, word))
    found.sort(key=lambda p: p[0])
    return [w for _, w in found][:KEYS_MAX]


def canonical(words: Iterable[str]) -> dict[str, str]:
    """File name -> the name its subject goes by: `tools/run.py` and `run.py` are one file unless
    two folders hold a `run.py`; then each path is its own and the bare name stays bare."""
    files = {w for w in words if kind(w) == FILE}
    longest: dict[str, set[str]] = {}
    for word in files:
        longest.setdefault(word.rsplit("/", 1)[-1], set()).add(word)
    out: dict[str, str] = {}
    for base, forms in longest.items():
        top = max(forms, key=len)
        one = all(top == f or top.endswith("/" + f) for f in forms)
        out.update({f: base if one else f for f in forms})
    return out
