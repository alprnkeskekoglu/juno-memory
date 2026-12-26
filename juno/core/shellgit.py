"""What the arguments of a `git` or `gh` call say about branches (#118). `HEAD` stands for the
branch that is checked out; a name that cannot be known is `UNKNOWN`."""

import re

from juno.core.shellscan import MARK

HEAD = "HEAD"
UNKNOWN = "?"
HEAD_RE = re.compile(r"^(?:HEAD|@)(?:[~^][\d~^]*)?$")
PUSH_VALUES = frozenset({"-o", "--push-option", "--repo", "--receive-pack", "--exec"})
PUSH_OTHER = frozenset({"--delete", "-d", "--all", "--branches", "--mirror", "--dry-run", "--help"})
PUSH_SHORT_RE = re.compile(r"^-[a-zA-Z]*[ndh]")  # -n is --dry-run, -d is --delete
PR_VALUES = frozenset(
    "-t --title -b --body -F --body-file -B --base -a --assignee -l --label -m --milestone "
    "-p --project -r --reviewer -T --template --recover".split()
)


def unknown(text: str) -> bool:
    return not text or "$" in text or MARK in text


def pushed_branches(args: list[str]) -> list[str]:
    """The local branches a `git push` sends: the source side of each refspec, `HEAD` without one.
    None for a delete, tags alone, `--all`, `--mirror` and a dry run; an unknown name is left
    out."""
    names: list[str] = []
    skip = tags = False
    for arg in args:
        if skip:
            skip = False
        elif arg in PUSH_OTHER or PUSH_SHORT_RE.match(arg):
            return []
        elif arg.startswith("-") and len(arg) > 1:
            skip = arg in PUSH_VALUES
            tags = tags or arg == "--tags"
        else:
            names.append(arg)
    specs = names[1:]  # the first one is the remote
    if not specs:
        return [] if tags else [HEAD]
    found: list[str] = []
    after_tag = False
    for spec in specs:
        if spec == "tag" or after_tag:  # `git push origin tag v1`
            after_tag = not after_tag
            continue
        source = spec.removeprefix("+").partition(":")[0]
        if unknown(source) or source.startswith("refs/tags/"):
            continue
        found.append(HEAD if HEAD_RE.match(source) else source.removeprefix("refs/heads/"))
    return list(dict.fromkeys(found))


def pr_branches(args: list[str]) -> list[str]:
    """The branch a `gh pr create` is opened for; none for another repo or a dry run."""
    head = HEAD
    i = 0
    while i < len(args):
        flag, eq, value = args[i].partition("=")
        if flag in ("--repo", "--dry-run", "--help", "-h") or re.match(r"^-R", flag):
            return []
        if flag in ("--head", "-H"):
            head = value if eq else args[i + 1] if i + 1 < len(args) else ""
        elif flag.startswith("-H"):
            head = args[i][2:]
        i += 2 if not eq and (flag in PR_VALUES or flag in ("--head", "-H")) else 1
    head = head.rpartition(":")[2]  # `owner:branch`
    return [] if unknown(head) else [head]


def switch_target(verb: str, args: list[str]) -> str:
    """The branch a git call leaves checked out, `-` for the one before, `UNKNOWN` when it cannot
    be told; empty when it stays on the branch."""
    names = [a for a in args if a == "-" or not a.startswith("-")]
    if verb == "stash":
        return UNKNOWN if names[:1] == ["branch"] else ""
    if verb == "symbolic-ref":
        return UNKNOWN if names[:1] == [HEAD] and len(names) > 1 else ""
    if verb == "branch":  # a rename: the work before it was on the old name
        moves = any(re.match(r"^(?:-[a-zA-Z]*[mM]|--move$)", a) for a in args)
        return UNKNOWN if moves and names else ""
    if verb not in ("checkout", "switch") or "--" in args:
        return ""
    for i, arg in enumerate(args):
        if arg in ("-b", "-B", "-c", "-C", "--create", "--force-create", "--orphan"):
            names = args[i + 1 : i + 2]
            break
    if len(names) != 1:
        return UNKNOWN if not names and {"--detach", "-d"} & set(args) else ""
    return UNKNOWN if unknown(names[0]) else names[0]
