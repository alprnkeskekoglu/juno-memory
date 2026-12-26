"""Procedures with the same purpose whose commands differ (#82): shown as a pair, never merged.

`procmatch` compares words and commands. Two write-ups of one task made in different ways (a page
published with a script and with an API call) share neither, but their titles and `when` lines name
the same action on the same thing. Deterministic and strict, since every pair asks the user to
look: the two share a repo or a specific trigger, do the same kind of action, name a common object
that is not the repo itself, do not act on two different things (a report and an invoice; a `file`
or a `page` may be either), do not qualify the thing in two ways (the Python SDK and the Go SDK, a
login flow and a login certificate), and do not differ in a place, platform or period (a deploy to
staging is not a deploy to production).
"""

import re

from juno.core import procmatch

SHARED = 1 / 3  # of the objects the shorter one names, in the titles and with the `when` lines
ENDS = re.compile(
    r"\b(?:to|on|onto|in|into|from|for|with|against|and|after|before|at|by|of|when|then)\b"
)
WORD_RE = re.compile(r"[^\W_]+")
STEM = 6
ACTIONS = (
    "publish upload post share",
    "review assess audit evaluate inspect grade",
    "deploy rollout",
    "release ship tag",
    "rollback revert undo restore",
    "test verify check validate",
    "build compile package bundle render",
    "migrate upgrade",
    "import load ingest seed",
    "export dump download backup",
    "create add open scaffold init",
    "delete remove clean purge drop",
    "fix debug diagnose investigate",
    "monitor watch",
    "rotate renew",
    "enable start",
    "disable stop",
    "sync mirror",
    "install setup",
    "uninstall",
)
CONTRASTS = (
    "staging production prod dev development preprod sandbox local",
    "android ios web desktop macos linux windows",
    "frontend backend server client",
    "daily weekly monthly quarterly yearly nightly hourly",
    "major minor patch hotfix",
    "unit integration e2e load smoke",
)
CONTAINERS = frozenset(
    "file files page pages document documents repo repository project data".split()
)
PLAIN = frozenset(  # words that name no object: grammar, containers, states
    "the and for with from into onto that this when then after before each every its new one use "
    "using via run running flow step steps tool script command file files page pages document "
    "documents repo repository project work working way needs need has have been should while must "
    "not are was will made make making get got set put out over all any their through without "
    "job task item thing change data slow fast failing failed fails broken flaky bad old latest "
    "current fresh finished whole big small first last next".split()
)


def stem(word: str) -> str:
    """`publishing`, `published` and `publishes` are one word; so are `page` and `pages`."""
    for end in ("ing", "ed"):
        if word.endswith(end) and len(word) > len(end) + 3:
            word = word[: -len(end)]
            break
    word = word.removesuffix("es") if len(word) > 5 else word.removesuffix("s")
    return word.removesuffix("e")[:STEM]


ACTION_OF = {stem(w): n for n, group in enumerate(ACTIONS) for w in group.split()}
CONTRAST_OF = {w: n for n, group in enumerate(CONTRASTS) for w in group.split()}
PLAIN_STEMS = frozenset(map(stem, PLAIN))


def raw_words(text: str) -> list[str]:
    text = re.sub(r"\broll(?:ing|ed)?\s+(back|out)\b", r"roll\1", procmatch.normal(text))
    return WORD_RE.findall(re.sub(r"\b(back|set)(?:ing)?\s+up\b", r"\1up", text))


def tokens(text: str) -> list[str]:
    return [w for w in raw_words(text) if len(w) > 2 and w not in PLAIN]


def actions(title: str) -> set[int | str]:
    """The kinds of action a title names, or its first word when it names none."""
    found: set[int | str] = {ACTION_OF[s] for w in tokens(title) if (s := stem(w)) in ACTION_OF}
    return found or {stem(w) for w in tokens(title)[:1]}


def objects(text: str, repos: set[str]) -> set[str]:
    """What the text is about: its words without actions, places and the repo's own name."""
    first = {stem(w) for w in tokens(text)[:1]}
    return {
        s
        for w in tokens(text)
        if w not in CONTRAST_OF
        and w not in repos
        and (s := stem(w)) not in ACTION_OF
        and s not in PLAIN_STEMS
        and s not in first - set(ACTION_OF)
    }


def thing(title: str) -> str:
    """The word the action is done to, `""` for one that may be anything (`file`, `page`)."""
    words = WORD_RE.findall(ENDS.split(" ".join(raw_words(title)), maxsplit=1)[0])
    head = words[-1] if len(words) > 1 else ""
    return "" if head in PLAIN or stem(head) in PLAIN_STEMS else stem(head)


def phrase(title: str) -> list[str]:
    """The words of what the action is done to, the action left out: `the Go SDK`."""
    return WORD_RE.findall(ENDS.split(" ".join(raw_words(title)), maxsplit=1)[0])[1:]


def qualifiers(title: str) -> set[str]:
    """What the thing is qualified with: `python` in `Release the Python SDK`. Short names (`Go`)
    count here."""
    words = [w for w in phrase(title)[:-1] if len(w) > 1 and w not in PLAIN and w != "an"]
    return {stem(w) for w in words}


def other_kind(a: str, b: str, left: str, right: str) -> bool:
    """Each title qualifies its thing with a word the other text does not have (`invoice PDF`,
    `receipt PDF`), or both qualify different things with the same word (`login flow`, `login
    certificate`); a file or a page may be any thing. `left` and `right` have the `when` lines."""
    one, two = qualifiers(a), qualifiers(b)
    if one - set(map(stem, raw_words(right))) and two - set(map(stem, raw_words(left))):
        return True
    heads = {words[-1] for t in (a, b) if (words := phrase(t))}
    known = heads.isdisjoint(CONTAINERS) and len(set(map(stem, heads))) == 2
    return known and bool(one & two)


def contrast(a: str, b: str) -> bool:
    """Each names another place, platform or period of one kind (`staging`, `production`)."""
    left, right = set(tokens(a)) & CONTRAST_OF.keys(), set(tokens(b)) & CONTRAST_OF.keys()
    groups = {CONTRAST_OF[w] for w in left} & {CONTRAST_OF[w] for w in right}
    return any(
        {w for w in left if CONTRAST_OF[w] == g}.isdisjoint(w for w in right if CONTRAST_OF[w] == g)
        for g in groups
    )


def overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


def shared(a: procmatch.Proc, b: procmatch.Proc) -> str:
    """Why the two look like one task done in two ways, or ""."""
    if a.repos and b.repos and not set(a.repos) & set(b.repos):
        return ""
    repos = set(a.repos) & set(b.repos)
    trigger = next((t for t in a.triggers if t in b.triggers and not t.isalpha()), "")
    if not (repos or trigger):
        return ""
    if not actions(a.texts[0]) & actions(b.texts[0]):
        return ""
    left, right = f"{a.texts[0]} {a.when}", f"{b.texts[0]} {b.when}"
    if contrast(a.texts[0], b.texts[0]) or contrast(left, right):
        return ""
    one, two = thing(a.texts[0]), thing(b.texts[0])
    if one and two and one != two:
        return ""
    if other_kind(a.texts[0], b.texts[0], left, right):
        return ""
    names = {w for r in (*a.repos, *b.repos) for w in WORD_RE.findall(r.casefold())}
    titles = overlap(objects(a.texts[0], names), objects(b.texts[0], names))
    lines = titles
    if a.when and b.when:
        lines = overlap(objects(left, names), objects(right, names))
    if min(titles, lines) < SHARED:
        return ""
    where = f"repo {min(repos)}" if repos else f"trigger {trigger}"
    return f"{where}, titles {titles:.2f}"
