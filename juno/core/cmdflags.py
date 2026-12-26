"""The flags that decide what a command does to the world, in one table.

Most flags are arguments: `--out dist` or `-v` changes no step. Two kinds are more than that. A
`DRY` flag makes the command only show what it would do, a `FORCE` flag makes it do more, or do it
without asking. Direction matters: a step that loses its dry flag or gains a force flag is another
step (#72), the other way round it only got safer.
"""

from collections.abc import Sequence
from typing import NamedTuple

from juno.core import cmdseq

DRY = frozenset(
    {"--dry-run", "--dryrun", "--check", "--plan", "--diff", "--no-act", "--just-print"}
)
FORCE = {
    "--force": "force",
    "--force-with-lease": "force-with-lease",
    "--yes": "yes",
    "-y": "yes",
    "--assume-yes": "yes",
    "--auto-approve": "yes",
    "-auto-approve": "yes",
    "--no-verify": "no-verify",
    "--delete": "delete",
    "--recursive": "recursive",
    "--prune": "prune",
    "--hard": "hard",
    "--mirror": "mirror",
    "--admin": "admin",
    "-delete": "delete",  # of `find`, like the next ones
    "-exec": "exec",
    "-execdir": "exec",
}
OFF = frozenset({"none", "false", "no", "0"})  # `kubectl --dry-run=none` does it for real

# What a short flag means depends on the program: `make -f` names a file, `git commit -n` skips
# the hooks. A name is the program, or the program and its first plain word.
SHORT = {
    "make": {"n": "dry"},
    "gmake": {"n": "dry"},
    "just": {"n": "dry"},
    "rsync": {"n": "dry"},
    "rm": {"f": "force", "r": "recursive", "R": "recursive"},
    "cp": {"f": "force", "r": "recursive", "R": "recursive"},
    "git push": {"n": "dry", "f": "force", "d": "delete"},
    "git clean": {"n": "dry", "f": "force", "d": "recursive"},
    "git rm": {"n": "dry", "f": "force", "r": "recursive"},
    "git add": {"n": "dry", "f": "force"},
    "git mv": {"n": "dry", "f": "force"},
    "git checkout": {"f": "force"},
    "git branch": {"f": "force", "d": "delete", "D": "delete"},
    "git tag": {"f": "force", "d": "delete"},
    "git commit": {"n": "no-verify"},
}
GIT_VALUE_FLAGS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})


class Flags(NamedTuple):
    dry: bool = False
    force: frozenset[str] = frozenset()


def program(tokens: Sequence[str]) -> str:
    """`git push` for `git -C web push`, else the program alone."""
    name = cmdseq.name_of(tokens[0]) if tokens else ""
    if name != "git":
        return name
    skip = False
    for token in tokens[1:]:
        if skip or token.startswith("-"):
            skip = not skip and token in GIT_VALUE_FLAGS
            continue
        return f"git {token.casefold()}"
    return name


def of(tokens: Sequence[str]) -> Flags:
    """The dry and force flags of one command, as `cmdseq.parts` splits it."""
    name = program(tokens)
    short = SHORT.get(name, {})
    found: set[str] = set()
    for token in tokens[1:]:
        flag, _, value = token.partition("=")
        if value.casefold() in OFF:
            continue
        if flag in DRY:
            found.add("dry")
        elif flag in FORCE:
            found.add(FORCE[flag])
        elif flag.startswith("-") and not flag.startswith("--"):
            found |= {short[c] for c in flag[1:] if c in short}
        elif name == "git push" and len(token) > 1 and token[0] in "+:":
            found.add("force" if token[0] == "+" else "delete")  # `+main`, `:old-branch`
    return Flags("dry" in found, frozenset(found - {"dry"}))


def riskier(old: Flags, new: Flags) -> bool:
    """`new` does more than `old`: a dry flag went away or a force flag came."""
    return (old.dry and not new.dry) or bool(new.force - old.force)
