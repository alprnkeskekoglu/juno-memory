"""Pure helpers for `juno consolidate` and `juno fix --merge`: sections, near-duplicate groups."""

import re
from collections.abc import Collection

from juno.core import dupcand, pitfalldup, sameline, writegate
from juno.core.errors import Refused

MERGE_RE = re.compile(r"^(?P<rel>[^:\n]+\.md):(?P<nums>[1-9][0-9]{0,5}(?:,[1-9][0-9]{0,5})+)$")


def section_bounds(lines: list[str], name: str | None) -> tuple[int, int]:
    """0-based [start, end) of the lines under `## name`, or of the whole file when no name."""
    if name is None:
        return 0, len(lines)
    at = next((i for i, x in enumerate(lines) if x.strip() == f"## {name}"), None)
    if at is None:
        raise Refused(f"no '## {name}' section in that file")
    end = next((i for i in range(at + 1, len(lines)) if re.match(r"#{1,2}\s", lines[i])), None)
    return at + 1, len(lines) if end is None else end


def section_of(lines: list[str], index: int) -> str:
    """The nearest heading line above lines[index] ('' before any heading)."""
    for i in range(index, -1, -1):
        if re.match(r"#{1,6}\s", lines[i]):
            return lines[i].strip()
    return ""


def same_fact(x: str, y: str, preset: str, acked: Collection[dupcand.Pair] = ()) -> bool:
    """Whether two lines say the same, by the rule the engine merges by (`sameline`)."""
    if acked and dupcand.pair_key(dupcand.text_of(x), dupcand.text_of(y)) in acked:
        return False
    if pitfalldup.split(x) and pitfalldup.split(y):
        return dupcand.same_lines(x, y, preset)
    return bool(sameline.compare(writegate.claim(x), writegate.claim(y), preset))


def alike(x: str, y: str, preset: str, acked: Collection[dupcand.Pair] = ()) -> bool:
    """Whether two lines share most of their words, for a list a person reads. Pitfalls have their
    own (`dupcand.groups`)."""
    if kept_apart(x, y, preset, acked) or pitfalldup.split(x) or pitfalldup.split(y):
        return False
    return pitfalldup.near_text(writegate.core_text(x), writegate.core_text(y), preset)


def kept_apart(x: str, y: str, preset: str, acked: Collection[dupcand.Pair] = ()) -> bool:
    """Whether a person said that the two are different lines."""
    return bool(acked) and dupcand.pair_key(dupcand.text_of(x), dupcand.text_of(y)) in acked


def near_groups(
    items: list[tuple[int, str]],
    preset: str,
    acked: Collection[dupcand.Pair] = (),
    listed: bool = False,
) -> list[list[int]]:
    """Groups (size 2+) of line numbers: lines that all say the same, or, `listed`, lines joined by
    likeness (`alike`) for a person to read."""
    group = {n: [n] for n, _ in items}
    lines = dict(items)
    near = alike if listed else same_fact
    for i, (a, x) in enumerate(items):
        for b, y in items[i + 1 :]:
            one, two = group[a], group[b]
            if one is two or not near(x, y, preset, acked):
                continue
            rest = [(lines[m], lines[n]) for m in one for n in two]
            if any(kept_apart(*p, preset, acked) for p in rest) or not (
                listed or all(same_fact(*p, preset, acked) for p in rest)
            ):
                continue
            joined = sorted([*one, *two])
            for n in joined:
                group[n] = joined
    return [g for n, g in group.items() if len(g) > 1 and g[0] == n]


MOVE_RE = re.compile(
    r"^projects/(?P<repo>[^/:\n]+)\.md:(?P<nums>[1-9][0-9]{0,5}(?:,[1-9][0-9]{0,5})*)$"
)


def split_move_ref(ref: str) -> tuple[str, list[int]]:
    """(repo, line numbers) of `projects/<repo>.md:3,7`."""
    match = MOVE_RE.match(ref.strip())
    if not match:
        raise Refused("give the lines as projects/<repo>.md:<line>[,<line>...]")
    numbers = [int(x) for x in match["nums"].split(",")]
    if len(set(numbers)) != len(numbers):
        raise Refused("the move lists a line more than once")
    return match["repo"], numbers


def split_merge_ref(ref: str, flag: str = "--merge") -> tuple[str, list[int]]:
    match = MERGE_RE.match(ref.strip())
    if not match:
        raise Refused(f"{flag} must look like <vault-relative file>.md:<line>,<line>[,<line>...]")
    rel = match["rel"].replace("\\", "/").lstrip("/")
    if ".." in rel.split("/"):
        raise Refused("ref must stay inside the vault")
    numbers = [int(x) for x in match["nums"].split(",")]
    if len(set(numbers)) != len(numbers):
        raise Refused(f"{flag} lists a line more than once")
    return rel, numbers


class Tree:
    """The tracked paths of one repo at one sha, with their directories and base names."""

    def __init__(self, paths: list[str]) -> None:
        self.paths = set(paths)
        self.dirs = {"/".join(p.split("/")[:i]) for p in paths for i in range(1, p.count("/") + 1)}
        self.names = {p.rsplit("/", 1)[-1] for p in paths}

    def has(self, token: str) -> bool:
        """A tracked file, a tracked directory, or (no '/') a tracked base name."""
        if "/" not in token:
            return token in self.names or token in self.dirs
        return token in self.paths or token in self.dirs


def gone_reason(token: str, tree: Tree, deleted: dict[str, str]) -> str | None:
    """Why `token` counts as gone, or None. Gone needs both: nothing tracked answers to it, and
    git history shows a deletion of it (that exact path, a path under that directory, or for a
    bare name a file of that base name). Without the history proof (config keys, URLs, refs,
    package names, never-tracked runtime files) it is not listed."""
    bare = token.strip("/")
    if not bare or tree.has(bare):
        return None
    for path, sha in deleted.items():
        if "/" not in bare and path.rsplit("/", 1)[-1] == bare:
            return f"no tracked file named {bare}; {path} was deleted in {sha}"
        if path == bare:
            return f"not tracked; deleted in {sha}"
        if path.startswith(bare + "/"):
            return f"nothing tracked under {bare}/; {path} was deleted in {sha}"
    return None
