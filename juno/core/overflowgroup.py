"""Which file each moved Gotchas line goes to (#117).

Lines about one subject share one `knowledge/<repo>-<subject>.md`, whatever their number: the
block a match injects shows the lines that match (`core/knowblock.py`), so a file needs no line
cap, only the size limit of a knowledge file. A line that names a script goes to the file of the
first script it names; any other line to the subject most of the moved lines share with it. One
line makes no file: the subjects with a single line share `knowledge/<repo>-gotchas.md`."""

import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from juno.core import overflowkeys as keys
from juno.core import topics
from juno.core.extract_place import KNOWLEDGE_FILE_CHARS

NEW, GROW, HAND = "new", "grow", "hand"
HEAD_ROOM = 1500  # front matter and the triggers new lines add
SLUG_CHARS = 40
SHARED = ("gotchas", "notes", "facts")  # of the files single lines share, filled in turn
SPARE = ("notes", "gotchas", "facts")  # a word, never a number, when the plain name cannot be used


@dataclass
class Known:
    """A visible knowledge file of the same repo. `auto`: an overflow move made it."""

    file: str
    triggers: list[str]
    lines: list[str]
    size: int
    auto: bool = False
    own: bool = True  # lines may go into it: about this repo only, its lines not under a summary
    open: bool = True  # its lines are shown, not a `summary:` in their place

    @property
    def stem(self) -> str:
        return self.file.rsplit("/", 1)[-1][: -len(".md")]


@dataclass
class Group:
    file: str
    topic: str
    triggers: list[str]
    lines: list[str] = field(default_factory=list)
    into: str = NEW


def too_long(size: int, lines: Sequence[str]) -> bool:
    return size + sum(len(x) + 1 for x in lines) + HEAD_ROOM > KNOWLEDGE_FILE_CHARS


def numbered(stem: str) -> bool:
    return bool(re.search(r"\d$", stem))


def slug_of(trigger: str) -> str:
    """The end of a long path names the file, so the end is kept."""
    slug = re.sub(r"[^a-z0-9]+", "-", trigger.lower()).strip("-")
    return slug[-SLUG_CHARS:].strip("-") or SPARE[1]


def target(repo: str, trigger: str, taken: Callable[[str], bool]) -> tuple[str, str] | None:
    """A free `knowledge/<repo>-<slug>.md` whose name does not end in a number."""
    base = slug_of(trigger)
    names = [f"{base}-{word}" for word in SPARE if word != base]
    for topic in names if numbered(base) else [base, *names]:
        rel = f"knowledge/{repo}-{topic}.md"
        if topics.KNOWLEDGE_RE.match(rel[len("knowledge/") :]) and not taken(rel):
            return rel, topic
    return None


class Builder:
    def __init__(
        self,
        repo: str,
        found: dict[str, list[str]],
        known: Sequence[Known],
        taken: Callable[[str], bool],
    ) -> None:
        self.repo, self.found, self.taken = repo, found, taken
        self.known = [k for k in known if k.own]
        words = [t for ts in found.values() for t in ts]
        words += [t for k in self.known for t in k.triggers]
        self.names = keys.canonical(words)
        self.share = Counter(k for ts in found.values() for k in {self.name(t) for t in ts})
        self.groups: dict[str, Group] = {}  # by the subject they were made for
        self.sizes: dict[str, int] = {}

    def name(self, trigger: str) -> str:
        return self.names.get(trigger, trigger)

    def subjects(self, line: str) -> list[str]:
        """What the line can be filed under, best first."""
        own = list(dict.fromkeys(self.name(t) for t in self.found[line]))
        files = [t for t in own if keys.kind(t) == keys.FILE]
        rest = [t for t in own if t not in files]
        rest.sort(key=lambda t: (-self.share[t], keys.kind(t), own.index(t)))
        return files + rest

    def shared(self, known: Known) -> bool:
        return known.auto and known.stem in {f"{self.repo}-{word}" for word in SHARED}

    def about(self, known: Known, subject: str) -> bool:
        """A file about the subject: named after it, or led by it. A name that is no file
        may stand anywhere in the triggers; a file name there only says that a line mentions it.
        The shared file is about none."""
        if self.shared(known):
            return False
        if known.stem == f"{self.repo}-{slug_of(subject)}":
            return True
        have = [self.name(t) for t in known.triggers]
        lead = known.auto and keys.kind(subject) == keys.FILE
        return subject in (have[:1] if lead else have)

    def home(self, subject: str) -> Group | None:
        if subject in self.groups:
            return self.groups[subject]
        if keys.kind(subject) != keys.FILE:
            for group in self.groups.values():
                if any(subject == self.name(t) for x in group.lines for t in self.found[x]):
                    return group
        fits = [k for k in self.known if self.about(k, subject)]
        fits = [k for k in fits if not (k.auto and numbered(k.stem))]
        fits.sort(key=lambda k: (not k.auto, k.stem != f"{self.repo}-{slug_of(subject)}", k.file))
        made: Group | None = None
        if fits:
            moves = fits[0].auto and fits[0].stem.startswith(self.repo + "-")  # not renamed since
            into = GROW if moves else HAND
            topic = fits[0].stem.removeprefix(self.repo + "-") if into == GROW else fits[0].stem
            made = Group(fits[0].file, topic, list(fits[0].triggers), [], into)
            self.sizes.setdefault(made.file, fits[0].size)
        else:
            spot = target(self.repo, subject, self.taken)
            made = Group(spot[0], spot[1], []) if spot else None
        if made is not None:  # two subjects can lead to one file: one group per file
            made = next((g for g in self.groups.values() if g.file == made.file), made)
        return made

    def together(self, lines: list[str]) -> tuple[list[Group], list[str]]:
        """Groups for the lines that would each make a file, one file after the other as each is
        full, and the lines none has room for."""
        have = {k.file: k for k in self.known if self.shared(k)}
        made: list[Group] = []
        for word in SHARED:
            rel = f"knowledge/{self.repo}-{word}.md"
            known = have.get(rel)
            if not lines or (known is None and self.taken(rel)):
                continue
            group = Group(rel, word, list(known.triggers) if known else [], [], NEW)
            group.into = GROW if known else NEW
            left: list[str] = []
            triggers = set(group.triggers)
            for line in lines:
                wanted = triggers | {self.found[line][0]}  # what `shared_out` gives it first
                size = known.size if known else 0
                if len(wanted) > topics.MAX_TRIGGERS or too_long(size, [*group.lines, line]):
                    left.append(line)
                    continue
                triggers = wanted
                group.lines.append(line)
            made += [group] if group.lines else []
            lines = left
        return made, lines

    def place(self, line: str) -> str:
        """File the line; returns "" or why no file takes it."""
        reason = "no free knowledge file name"
        for subject in self.subjects(line):
            group = self.home(subject)
            if group is None:
                continue
            size = self.sizes.get(group.file, 0)
            if too_long(size, [line]):
                reason = (
                    f"{group.file} is full ({KNOWLEDGE_FILE_CHARS} characters); shorten or split it"
                )
                continue
            self.sizes[group.file] = size + len(line) + 1
            self.groups[subject] = group
            group.lines.append(line)
            lead = [t for t in self.found[line] if self.name(t) == subject]
            group.triggers += [t for t in lead if t not in group.triggers]
            return ""
        return reason


def shared_out(group: Group, found: dict[str, list[str]]) -> list[str]:
    """The group's triggers: its subject first, then each line's next one in turn, so a cap cuts
    no line's triggers before another has had its own."""
    out = list(group.triggers)
    queues = [[t for t in found[x] if t not in out] for x in group.lines]
    while any(queues):
        for queue in queues:
            if queue and (trigger := queue.pop(0)) not in out:
                out.append(trigger)
    return out[: topics.MAX_TRIGGERS]


def build(
    repo: str,
    found: dict[str, list[str]],
    known: Sequence[Known],
    taken: Callable[[str], bool],
) -> tuple[list[Group], list[tuple[str, str]]]:
    """`found`: line -> its triggers, in profile order. Returns the groups and the lines no file
    takes, with the reason."""
    builder = Builder(repo, found, known, taken)
    order = list(found)
    scripts = [x for x in order if any(keys.kind(t) == keys.FILE for t in found[x])]
    left = {x: builder.place(x) for x in [*scripts, *(x for x in order if x not in scripts)]}
    groups = list({g.file: g for g in builder.groups.values()}.values())
    singles = [g for g in groups if g.into == NEW and len(g.lines) == 1]
    alone = sorted((g.lines[0] for g in singles), key=order.index)
    shared, over = builder.together(alone)
    groups = [*(g for g in groups if g not in singles), *shared]
    left |= dict.fromkeys(over, f"the files for single lines ({repo}-{SHARED[0]}.md, ..) are full")
    for group in groups:
        group.lines.sort(key=order.index)
        group.triggers = shared_out(group, found)
        for line in [x for x in group.lines if not set(found[x]) & set(group.triggers)]:
            group.lines.remove(line)  # in the file, no call would ever bring it back
            left[line] = f"{group.file} has no room for its triggers ({topics.MAX_TRIGGERS})"
    groups = [g for g in groups if g.lines]
    groups.sort(key=lambda g: order.index(g.lines[0]))
    return groups, [(x, left[x]) for x in order if left[x]]
