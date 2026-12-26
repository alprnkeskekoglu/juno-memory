"""When is a vault line doubtful (#129)? Three readings of text, each strict: a wrong mark costs the
trust in every mark, and a missed one leaves the line as it was before marks existed.

- `disputes`: two lines say the same but for one value, one pair of opposites or a negation. A
  second difference (another service, staging and production, one more condition) means that both
  can be true. A name in the place of another ("uses redis", "uses postgres") says too little.
- `denies`: a prompt says that the line is wrong. A cue word alone does not ("push it again"): the
  sentence must speak about the line, and call it wrong or state the opposite.
- `answered`: a failure that no later run of the same command resolved, but whose line names
  another command that passed. "npm test fails here, use pnpm test" is a finished lesson.

English and Turkish negations are both read; `fold.stem_preset` says which language a text is in.
The counts over labelled lines are in tests/test_doubt.py."""

import re
from collections import Counter
from collections.abc import Collection, Iterable, Sequence

from juno.core import cmdseq, correctioncue, fold

NOT = "<not>"
MIN_SHARED = 2
COVERED = 0.6  # of a line's words that "don't X" must repeat to be about that line
TOKEN_RE = re.compile(r"[^\W_][\w.:/%-]*(?:'\w+)?")
VALUE_RE = re.compile(r"\d[\w.:%-]*$")
SENTENCE_RE = re.compile(r"[.!?;](?:\s+|$)|\n")
CLAUSE_RE = re.compile(r"[,:()](?:\s+|$)|\s[-\u2013\u2014]\s")
NUMBERS = frozenset(
    "one two three four five six seven eight nine ten "
    "bir iki uc dort bes alti yedi sekiz dokuz on".split()
)
# Words that change nothing about what a line claims: articles, auxiliaries, "now".
FILLER = frozenset(
    "a an the is are was were be been do does did must should can could may will would has have "
    "always now currently instead just also any at all "
    "artik simdi hep her zaman da de".split()
)
NEGATIONS = {
    "none": frozenset("not no never cannot without".split()),
    "tr": frozenset("degil asla hic yok".split()),
}
OPPOSITES = frozenset(
    frozenset(pair.split("/"))
    for pair in (
        "enabled/disabled enable/disable on/off up/down true/false open/closed allowed/forbidden "
        "allowed/denied required/optional public/private sync/async included/excluded "
        "supported/unsupported valid/invalid safe/unsafe with/without "
        "acik/kapali aktif/pasif zorunlu/opsiyonel dogru/yanlis senkron/asenkron"
    ).split()
)
# Words that say when or where a line holds. Two lines that differ in one can both be true, so they
# are no dispute, but they are two lines (`differ`). Each group: its sides, `/` between them.
QUALIFIERS = {
    "none": (
        "before/after",
        "production prod live/staging stage/development dev/local/sandbox/canary",
        "local/remote",
        "first/last",
        "minimum min/maximum max",
        "only/unless except",
        # commands and what they do: two of them are two facts, in whatever words the rest is
        "install/uninstall/publish",
        "read/write",
        "import/export",
        "push/pull",
        "upload/download",
        "create/delete",
        "start/stop",
    ),
    "tr": (
        "once oncesi oncesinde onceden/sonra sonrasi sonrasinda sonradan",
        "canli canlida canliya canlidan/test testte teste testten/yerel yerelde",
        "ilk/son",
    ),
}
SIDES = {
    language: [
        {word: n for n, side in enumerate(group.split("/")) for word in side.split()}
        for group in groups
    ]
    for language, groups in QUALIFIERS.items()
}
SIDES["none"] += [{word: n for n, word in enumerate(sorted(pair))} for pair in OPPOSITES]
VERSION_RE = re.compile(r"v?\d[\w.:%-]*$")
# Folded Turkish verbs: gerekmez, calisamaz, gerekmiyor and their positive forms to one stem.
TR_NOT_RE = re.compile(r"(?<=\w\w)(?:y?[ae])?(?:m[ae]z|m[iu]yor)(?:l[ae]r)?$")
TR_IS_RE = re.compile(r"(?<=\w\w\w)(?:y?[ae]bil)?(?:[iuae]?r|[iu]yor)(?:l[ae]r)?$")
WRONG_RE = re.compile(
    r"^(?:no )?(?:wrong|incorrect|not (?:true|right|correct))$"
    r"|(?<!something )(?<!what )\b(?:is|are|was|were|'s|'re) "
    r"(?:wrong|incorrect|false|not (?:true|right|correct))$"
)
WRONG_TR_RE = re.compile(
    r"(?:^|\b(?:bu|o|su|satir|not|bilgi|kayit) )(?:yanlis|hatali|dogru degil)$"
)
NO_RE = re.compile(r"^(?:no|nope|hayir|yok)$")


def words(text: str, preset: str) -> list[str]:
    """The words of a text in order, folded; a negation of any form is NOT."""
    language = fold.stem_preset(text, preset)
    out: list[str] = []
    for raw in TOKEN_RE.findall(fold.fold(text, "tr").replace("\u2019", "'")):
        word = raw.rstrip(".:-/")
        if word in NEGATIONS["none"] or word.endswith("n't") or word in NEGATIONS["tr"]:
            out.append(NOT)
            continue
        base = word.partition("'")[0]
        if language == "tr" and base not in NUMBERS:
            stem = TR_NOT_RE.sub("", base)
            if stem != base:
                out += [plain(stem), NOT]
                continue
            base = TR_IS_RE.sub("", base)
        out.append(base if base in FILLER else plain(base))
    return [w for w in out if w]


def plain(word: str) -> str:
    """`needs` and `need`, `approvals` and `approval` are one word."""
    return word[:-1] if len(word) > 3 and word.endswith("s") and word[-2] not in "su" else word


def value(word: str) -> bool:
    return bool(VALUE_RE.match(word)) or word in NUMBERS


def content(text: str, preset: str) -> list[str]:
    return [w for w in words(text, preset) if w not in FILLER and w != NOT]


def negative(text: str, preset: str) -> bool:
    return words(text, preset).count(NOT) % 2 == 1


def names_subject(text: str, word: str, preset: str) -> bool:
    """`Migration 0042 adds ...`: the number is part of the name, not what the line claims."""
    found = [w for w in words(text, preset) if w not in ("a", "an", "the")]
    return word in found[:2]


def disputes(new: str, old: str, preset: str, stopwords: Collection[str] = ()) -> bool:
    """Two statements that cannot both hold. `stopwords` is not needed: a dropped word may be the
    one difference that makes both true."""
    a, b = Counter(content(new, preset)), Counter(content(old, preset))
    if len(a & b) < MIN_SHARED:
        return False
    only_a, only_b = list((a - b).elements()), list((b - a).elements())
    if negative(new, preset) != negative(old, preset):
        return not only_a and not only_b
    if len(only_a) != 1 or len(only_b) != 1:
        return False
    x, y = only_a[0], only_b[0]
    if value(x) and value(y):
        return not (names_subject(new, x, preset) or names_subject(old, y, preset))
    return frozenset((x, y)) in OPPOSITES


def differ(a: str, b: str, preset: str) -> bool:
    """Whether two lines, however alike, are about different cases: other numbers or versions, the
    other of two opposites, another place or time (`QUALIFIERS`), a word that only one of
    them negates ("X, not Y" and "Y, not X"). What one line only adds is no difference."""
    language = "tr" if "tr" in (fold.stem_preset(a, preset), fold.stem_preset(b, preset)) else ""
    one, two = ([w for w in words(t, preset) if w not in FILLER] for t in (a, b))
    no_one, no_two = (Counter(negated_words(t, language)) for t in (one, two))
    if says(two, no_one - no_two) or says(one, no_two - no_one):
        return True
    if language and forbids_other(a, b):
        return True
    sides = SIDES["none"] + (SIDES["tr"] if language else [])
    if any(
        not in_order([g[w] for w in one if w in g], [g[w] for w in two if w in g]) for g in sides
    ):
        return True
    numbers = NUMBERS if language else NUMBERS - {"on"}
    x, y = ([w for w in t if VERSION_RE.match(w) or w in numbers] for t in (one, two))
    return not in_order(x, y)


def forbids_other(a: str, b: str) -> bool:
    """Whether a Turkish verb of one text stands negated in the other: calistir and calistirma,
    yapilmali and yapilmamali, kullanacak and kullanmayacak. Alone, `calistirma` may be a noun."""
    one, two = (set(fold.WORD_RE.findall(fold.fold(text, "tr"))) for text in (a, b))
    return bool(without_ma(one - two) & {w.replace("t", "d") for w in two - one}) or bool(
        without_ma(two - one) & {w.replace("t", "d") for w in one - two}
    )


def without_ma(found: Iterable[str]) -> set[str]:
    """Each word with one `ma` or `me` taken out, `t` written `d` (calisti, calismadi)."""
    return {
        (w[: at.start()] + w[at.end() - cut :]).replace("t", "d")
        for w in found
        for at in re.finditer("m[ae]y?", w)
        if at.start() > 1
        for cut in ((0, 1) if at[0].endswith("y") else (0,))
    }


def negated_words(found: list[str], language: str) -> list[str]:
    """The word each negation belongs to: the next one, in Turkish the one before."""
    step = -1 if language else 1
    padded = ["", *found, ""]
    return [padded[i + step] for i, w in enumerate(padded) if w == NOT and padded[i + step]]


def says(found: list[str], negated: Iterable[str]) -> bool:
    """Whether a text has one of the words the other one negates; endings may differ."""
    return any(w.startswith(n) or (len(w) > 2 and n.startswith(w)) for n in negated for w in found)


def in_order(a: Sequence[object], b: Sequence[object]) -> bool:
    """Whether the shorter sequence is a part of the longer one, in its order."""
    short, long = sorted((a, b), key=len)
    rest = iter(long)
    return all(any(x == y for y in rest) for x in short)


def pieces(text: str) -> list[list[str]]:
    """The sentences of a prompt, each as its clauses."""
    found = [[c.strip() for c in CLAUSE_RE.split(s) if c.strip()] for s in SENTENCE_RE.split(text)]
    return [s for s in found if s]


def calls_wrong(clause: str) -> bool:
    text = fold.fold(clause, "tr").replace("\u2019", "'").strip(" .!?")
    text = re.sub(r"(?<=\w)'(s|re)\b", r" '\1", text).replace(" 's", "'s").replace(" 're", "'re")
    text = re.sub(r"'s\b", " is", re.sub(r"'re\b", " are", text))
    text = re.sub(r"\bisn't\b", "is not", text)
    return bool(WRONG_RE.search(text) or WRONG_TR_RE.search(text))


def says_no(clause: str) -> bool:
    return bool(NO_RE.match(fold.fold(clause, "tr").strip(" .!?")))


def denies(prompt: str, line: str, cues: Iterable[str], preset: str) -> bool:
    """Whether a prompt typed after the line was written says that the line is wrong. `cues`:
    the configured `correction_cues`, for "don't use the staging queue" after "Use the staging
    queue"."""
    cues = list(cues)
    about = set(content(line, preset))
    negated = negative(line, preset)
    before: list[str] = []
    for sentence in pieces(prompt):
        said = " ".join(sentence)
        # "That's wrong. The push needs ...": a short verdict speaks about the next sentence too.
        verdicts = [*before, *sentence]
        shared = about & set(content(said, preset))
        if len(shared) >= MIN_SHARED:
            if any(calls_wrong(c) for c in verdicts):
                return True
            rest = ", ".join(c for c in sentence if not says_no(c))
            opposite = negative(rest, preset) != negated or other_value(rest, line, preset)
            if opposite and any(says_no(c) for c in verdicts):
                return True
            if any(forbids(c, about, negated, cues, preset) for c in sentence):
                return True
        before = sentence if len(sentence) == 1 and not shared else []
    return False


def other_value(said: str, line: str, preset: str) -> bool:
    have = {w for w in content(said, preset) if value(w)}
    had = {w for w in content(line, preset) if value(w)}
    return bool(have and had) and not have & had


def forbids(
    clause: str, about: set[str], negated: bool, cues: Collection[str], preset: str
) -> bool:
    """`don't use X` where the line says to use X: the clause repeats the line and adds nothing.
    "don't push before the remote is configured" adds a condition, so it is no denial."""
    if negated or not correctioncue.addresses_assistant(clause, cues, preset):
        return False
    folded = fold.fold(clause, "tr")
    turkish = [w for w in fold.WORD_RE.findall(folded) if w in {fold.fold(c, "tr") for c in cues}]
    if not negative(clause, preset) and not any(w.endswith(("ma", "me")) for w in turkish):
        return False
    said = set(content(clause, preset)) - set(turkish) - {"for", "in", "to", "icin"}
    return said <= about and len(said) >= COVERED * len(about - {"for", "in", "to", "icin"})


def answered(failed: str, passed: str, line: str, stopwords: Collection[str]) -> bool:
    """`passed` is another command than `failed`, and the line names it: by a word of its name
    (`pnpm`, `deploy.sh`) that the failed command does not have, or as a whole (`make test`)."""
    said = [raw.rstrip(".:-/") for raw in TOKEN_RE.findall(fold.fold(line, "tr"))]
    text = f" {' '.join(said)} "
    stop = {fold.fold(w, "tr") for w in stopwords}
    old = {w for name in cmdseq.names(failed) for w in name.split()}
    for name in cmdseq.names(passed):
        new = [w for w in name.split() if w not in old]
        if new and (f" {name} " in text or any(w in said and w not in stop for w in new)):
            return True
    return False
