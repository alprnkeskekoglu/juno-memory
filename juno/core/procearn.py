"""What a procedure's last clean run is still worth after its text was edited (#72).

`last_ok` lives outside the window of ten runs, so noise never pushes it out. It keeps the text's
sha, a hash of its steps and its command skeleton: per step each command as its script folder and
its words (`words_of`: the program and every plain word after it, so `npm run build` is not
`npm run clean`), both hashed, since the state file holds no command text, and the kinds of its
flags that make it only look or do more (`core/cmdflags.py`). One hash per command, not one of
the whole, tells one changed step from two. The current text is compared with it:
- the same steps, or the same commands in order (wording, other flags, paths, numbers, `X=1`,
  placeholders, a pitfall, `when`, triggers, `asks` may differ, and a `--dry-run` may come or a
  `--force` go): still earned;
- one step changed, added or removed: `provisional`, until a clean run earns it or a failed one
  breaks it;
- more than one, or nothing to compare: it must be earned again.

A step without a command is told apart only by the files it names (their hash): rewording,
adding or dropping plain prose changes no command, and no run could judge it either.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple

from juno.core import cmdflags, cmdseq, procmatch, procrun, skillfmt

Entry = dict[str, Any]  # t, sid, sha, src, steps, v, skeleton, bad, lapsed, was
VERSION = 4  # of the skeleton; one hashed another way compares to nothing

EARNED = "earned"
PROVISIONAL = "provisional"
BROKEN = "broken"  # the provisional text failed

PLAIN_RE = re.compile(r"[A-Za-z][\w:-]*")
MASKED = frozenset({"Q", "HEREDOC", procmatch.PLACEHOLDER})  # stand for text, are no words
NEST = frozenset({"run", "exec", "compose"})  # the word that says what runs comes after these
FILE_RE = re.compile(r"[\w.~<>-]*/[\w./<>-]*\w|\b[\w-]{2,}\.[A-Za-z]\w{0,5}\b")
NOT_PATHS = frozenset({"and/or", "either/or", "yes/no", "on/off", "his/her"})
BAD_KEEP = 10


class Command(NamedTuple):
    folder: str  # hashed, "" when the command names none
    words: str  # hashed
    flags: cmdflags.Flags = cmdflags.Flags()


Unit = list[Command]


class Change(NamedTuple):
    size: int  # steps changed, added or removed
    step: int = 0  # the number of the one changed or added step, 0 when a step was removed


class Standing(NamedTuple):
    level: str = ""  # EARNED, PROVISIONAL, BROKEN or "" (never earned, or not by this text)
    step: int = 0


def steps_sha(steps: Sequence[str]) -> str:
    return skillfmt.sha("\n".join(" ".join(s.split()) for s in steps))[:16]


def commands_sha(steps: Sequence[str]) -> str:
    """What failed, however the prose around its commands is put later."""
    said = [" ; ".join(procmatch.CODE_RE.findall(s)) or s for s in steps]
    return steps_sha(said)


def mark(text: str) -> str:
    return skillfmt.sha(text)[:12] if text else ""


def words_of(tokens: Sequence[str], shape: str, prose: bool = False) -> str:
    """The program and the plain words after it (`e2e` is one, `7` and `a.yml` are not), and
    whatever comes right after a `run`, a script's path too. Not the shape itself, which may name
    fewer of them. In prose, which goes on after the command, only up to the word that says what
    runs."""
    name = shape.split()[0]
    at = next((i for i, t in enumerate(tokens) if cmdseq.name_of(t) == name), 0)
    found = [name]
    for before, token in zip(tokens[at:], tokens[at + 1 :], strict=False):
        named = before in NEST and token[0] not in "-<" and "=" not in token
        if (named or PLAIN_RE.fullmatch(token)) and token not in MASKED:
            found.append(token.casefold())
            if prose and found[-1] not in NEST:
                break
    return " ".join(found)


def command_unit(tokens: list[str], shape: str, prose: bool = False) -> Command:
    folder = mark(procmatch.located(tokens, shape)[0])
    return Command(folder, mark(words_of(tokens, shape, prose)), cmdflags.of(tokens))


def removals(step: str) -> Unit:
    """`rm` has no shape, since it says nothing about a flow, but what it removes does. `find` is
    look-around until it deletes or runs something."""
    parts = [t for code in procmatch.CODE_RE.findall(step) for t in cmdseq.parts(code)]
    return [
        Command("", mark("rm " + " ".join(a for a in t[1:] if a[0] != "-")), cmdflags.of(t))
        for t in parts
        if cmdseq.name_of(t[0]) == "rm"
    ] + [
        Command("", mark("find"), cmdflags.of(t))
        for t in parts
        if cmdseq.name_of(t[0]) == "find" and cmdflags.of(t).force
    ]


def unit(step: str) -> Unit:
    """What one step runs, or the files a step without a command names."""
    prose = not procmatch.CODE_RE.search(step)
    step = procmatch.PLACEHOLDER_RE.sub("<p>", step)
    units = [command_unit(tokens, shape, prose) for tokens, shape in procmatch.step_tokens(step)]
    if units := units + removals(step):
        return units
    files = {f.casefold() for f in FILE_RE.findall(step)} - NOT_PATHS
    return [Command("", mark("files " + " ".join(sorted(files))))] if files else []


def skeleton(steps: Sequence[str]) -> list[Unit]:
    return [unit(s) for s in steps]


def entry(row: Mapping[str, Any], steps: Sequence[str] | None = None) -> Entry:
    """`last_ok` of a clean run; without `steps` (the old text is gone) nothing compares to it."""
    out: Entry = {k: row[k] for k in ("t", "sid", "sha", "src") if k in row}
    if steps is not None:
        out |= {"steps": steps_sha(steps), "v": VERSION}
        out["skeleton"] = [
            [[c.folder, c.words, c.flags.dry, sorted(c.flags.force)] for c in u]
            for u in skeleton(steps)
        ]
    return out


def newest_ok(runs: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    clean = (r for r in reversed(runs) if r.get("outcome") == "ok" and not r.get("lapsed"))
    return next((r for r in clean if r.get("sha")), None)


def sound(raw: Mapping[str, Any]) -> Entry:
    """An entry as read from JSON, without the parts of it that are broken."""
    types = {"bad": list, "was": dict}
    return {k: v for k, v in raw.items() if k not in types or isinstance(v, types[k])}


def stored(last: Mapping[str, Any]) -> list[Unit]:
    """The skeleton as read from JSON; [] when it is missing, broken or of another version."""
    raw = last.get("skeleton")
    if not isinstance(raw, list) or last.get("v") != VERSION:
        return []
    try:
        return [
            [
                Command(str(folder), str(words), cmdflags.Flags(dry is True, frozenset(force)))
                for folder, words, dry, force in u
            ]
            for u in raw
        ]
    except TypeError, ValueError:
        return []


def edits[T](old: Sequence[T], new: Sequence[T], same: Callable[[T, T], bool]) -> list[int]:
    """The shortest edit from `old` to `new`: the index in `new` of each changed or added item,
    -1 per removed one."""
    rows, cols = len(old) + 1, len(new) + 1
    cost = [[max(i, j) if not i or not j else 0 for j in range(cols)] for i in range(rows)]
    for i in range(1, rows):
        for j in range(1, cols):
            swap = cost[i - 1][j - 1] + (not same(old[i - 1], new[j - 1]))
            cost[i][j] = min(swap, cost[i - 1][j] + 1, cost[i][j - 1] + 1)
    out: list[int] = []
    i, j = rows - 1, cols - 1
    while i or j:
        kept = i and j and same(old[i - 1], new[j - 1])
        if i and j and cost[i][j] == cost[i - 1][j - 1] + (not kept):
            out += [] if kept else [j - 1]
            i, j = i - 1, j - 1
        elif j and cost[i][j] == cost[i][j - 1] + 1:
            out.append(j - 1)
            j -= 1
        else:
            out.append(-1)
            i -= 1
    return out


def same_command(old: Command, new: Command) -> bool:
    """The same words, and not riskier than it was."""
    return procmatch.same_step(old[:2], new[:2]) and not cmdflags.riskier(old.flags, new.flags)


def same_unit(old: Unit, new: Unit) -> bool:
    return len(old) == len(new) and all(map(same_command, old, new, strict=True))


def compare(last: Mapping[str, Any], steps: Sequence[str]) -> Change | None:
    """How far `steps` are from the last clean run's; None when that cannot be told."""
    if last.get("steps") == steps_sha(steps):
        return Change(0)
    old = [u for u in stored(last) if u]
    if not old:
        return None
    new = [(n, u) for n, u in enumerate(skeleton(steps), 1) if u]
    by_step = edits(old, [u for _, u in new], same_unit)
    # One step split in two, or two joined, runs the same commands: count those as well.
    flat = [(n, s) for n, u in new for s in u]
    by_command = edits([s for u in old for s in u], [s for _, s in flat], same_command)
    if len(by_command) < len(by_step):
        found, numbers = by_command, [n for n, _ in flat]
    else:
        found, numbers = by_step, [n for n, _ in new]
    if not found:
        return Change(0)
    return Change(len(found), numbers[found[0]] if len(found) == 1 and found[0] >= 0 else 0)


def standing(
    runs: Sequence[Mapping[str, Any]],
    last: Mapping[str, Any] | None,
    sha: str,
    steps: Sequence[str],
) -> Standing:
    """What the current text (`sha`, `steps`) is worth."""
    if procrun.earned(runs, sha):
        return Standing(EARNED)
    if not last:
        return Standing()
    lapsed = last.get("lapsed") is True  # only what failed since is still known
    if last.get("sha") == sha and not lapsed:
        return Standing(EARNED)
    change = compare(last, steps)
    if change is None or change.size > 1:
        return Standing()
    if change.size == 0:
        return Standing() if lapsed else Standing(EARNED)
    failed = any(r.get("outcome") == "failed" and r.get("sha") == sha for r in runs)
    if failed or commands_sha(steps) in (last.get("bad") or ()):
        return Standing(BROKEN, change.step)
    if lapsed:
        return Standing()
    return Standing(PROVISIONAL, change.step)


def settle(
    last: Entry | None, row: Mapping[str, Any], sha: str, steps: Sequence[str]
) -> Entry | None:
    """`last_ok` after one judged run of the current text. A clean run replaces it. When a later
    card of the same segment takes that clean run back, the one before it counts again. A failed
    run of a provisional text is remembered by its commands, so an edit of the prose around them
    does not bring the skill back."""
    if row.get("sha") != sha:
        return last  # an older text's verdict was kept: nothing new about this one
    if row.get("outcome") == "ok":
        before = last.get("was") if last and last.get("sid") == row.get("sid") else last
        was = {k: v for k, v in (before or {}).items() if k != "was"}
        return entry(row, steps) | ({"was": was} if was else {})
    if last and last.get("sid") == row.get("sid") and row.get("outcome") != "unused":
        last = last.get("was")
    if not last:
        return last
    if not last.get("lapsed") and procrun.lapsed(last, [row]):
        last = {**last, "lapsed": True}  # nobody knows who led that run; this one says otherwise
    if row.get("outcome") == "failed":
        change = compare(last, steps)
        if change is not None and change.size == 1:
            mine = commands_sha(steps)
            bad = [b for b in last.get("bad") or () if b != mine]
            return {**last, "bad": [*bad, mine][-BAD_KEEP:]}
    return last if last.get("bad") or not last.get("lapsed") else None


def renamed(sha: str, steps: Sequence[str], gone: Mapping[str, Mapping[str, Any]]) -> str | None:
    """The slug this procedure had before: the one `gone` entry with the same text or steps."""
    mine = steps_sha(steps)
    found = [s for s, e in gone.items() if e.get("sha") == sha or e.get("steps") == mine]
    return found[0] if len(found) == 1 else None
