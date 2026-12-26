"""Whether a skill that is already installed covers a procedure (#131).

A skill is read as data: the commands in its fenced shell blocks and inline code, compared with the
procedure's by the shapes of `procmatch`. It covers the procedure when it names `COVERS` of its
commands. A skill whose steps live in a script names that script alone; it covers a procedure that
is that script: more than half of its commands call it, and from the same folder. Nothing of a
skill's text is run or shown to a model.
"""

import re
from collections.abc import Iterable, Sequence
from typing import NamedTuple

from juno.core import cmdseq, procmatch

COVERS = 0.7
MAX_CODE = 8000  # characters read of one code block
SAID = 0.8  # the share of a pitfall's words one paragraph of the skill must hold
FENCE_RE = re.compile(r"\s*(`{3,}|~{3,})\s*([\w+-]*)")
SHELLS = frozenset({"", "bash", "sh", "zsh", "shell", "console", "shell-session", "terminal"})
INLINE_RE = re.compile(r"`([^`\n]+)`")
PROMPT_RE = re.compile(r"^[ \t]*[$%>][ \t]+", re.M)
COMMENT_RE = re.compile(r"^[ \t]*#.*$", re.M)
VARIABLE_RE = re.compile(r"\$(?:\{(\w+)[^}\n]*\}|(\w+))/([^\s\"'`/]+/)?")


class Skill(NamedTuple):
    name: str  # `<skill>` or `<plugin>:<skill>`
    commands: frozenset[procmatch.Step]
    script: str = ""  # the one script it runs, when it names no other command
    one_call: bool = False  # that script is named with one subcommand, not bare
    text: str = ""


class Cover(NamedTuple):
    skill: str
    share: float  # of the procedure's commands the skill names
    script: str = ""  # the script the skill consists of, when that is why it covers

    @property
    def covers(self) -> bool:
        return bool(self.script) or self.share >= COVERS


def rooted(code: str) -> str:
    """Paths without their leading variable: `${CLAUDE_PLUGIN_ROOT}/scripts/x.py` is
    `scripts/x.py`. A file right under it gets the variable as its folder (`@root/x.py`), since
    its bare name would be any script of that name."""
    return VARIABLE_RE.sub(lambda m: m.group(3) or f"@{(m.group(1) or m.group(2)).lower()}/", code)


def plain(code: str) -> str:
    """Code without prompts, comments, blank lines, line continuations and variables before
    paths, cut at `MAX_CODE`: the shell patterns are slow on a long text made to be slow."""
    code = COMMENT_RE.sub("", PROMPT_RE.sub("", code[:MAX_CODE].replace("\\\n", " ")))
    return rooted("\n".join(x for x in code.splitlines() if x.strip()))


def found_in(code: str) -> list[procmatch.Step]:
    return [
        procmatch.located(tokens, shape)
        for tokens in cmdseq.parts(plain(code))
        if (shape := cmdseq.part_shape(tokens))
    ]


def script_of(shape: str) -> str:
    return shape.split()[0]


def is_script(shape: str) -> bool:
    return bool(procmatch.SCRIPT_RE.match(script_of(shape)))


def fences(text: str) -> tuple[list[str], str]:
    """The shell code blocks and the text outside every block, line by line: a pattern over the
    whole text goes back and forth on a long run of backticks. An open block runs to the end."""
    blocks: list[str] = []
    outside: list[str] = []
    code: list[str] = []
    mark, shell = "", False
    for line in text.split("\n"):
        if mark:
            bare = line.strip()
            if len(bare) >= len(mark) and not bare.strip(mark[0]):
                blocks += ["\n".join(code)] if shell else []
                mark, code = "", []
            else:
                code.append(line)
            continue
        found = FENCE_RE.match(line)
        if found and not (found.group(1)[0] == "`" and "`" in line[found.end(1) :]):
            mark, shell = found.group(1), found.group(2).casefold() in SHELLS
        else:
            outside.append(line)
    return blocks + (["\n".join(code)] if mark and shell else []), "\n".join(outside)


def read(name: str, text: str) -> Skill:
    fenced, outside = fences(text)
    inline = INLINE_RE.findall(outside)
    every = {step for code in [*fenced, *inline] for step in found_in(code)}
    # A single inline word (`main`, `README.md`) may be anything; only a script counts as run.
    runs = {shape for code in fenced for _, shape in found_in(code)}
    runs |= {s for c in inline for _, s in found_in(c) if len(c.split()) > 1 or is_script(s)}
    names = {script_of(shape) for shape in runs}
    calls = {shape for shape in runs if " " in shape}
    alone = len(names) == 1 and len(calls) <= 1 and is_script(next(iter(names)))
    return Skill(name, frozenset(every), min(names) if alone else "", bool(calls), text)


def commands(steps: Iterable[str]) -> list[procmatch.Step]:
    """The procedure's commands, each once."""
    return list(dict.fromkeys(procmatch.skeleton(rooted(s) for s in steps)))


def is_script_flow(mine: Sequence[procmatch.Step], skill: Skill) -> bool:
    """The flow is the skill's one script: more than half of its commands call it, from a folder
    the skill names too (or neither names one), and with one subcommand when the skill names one.
    A flow that runs the script on the way to something else is its own."""
    calls = [(folder, shape) for folder, shape in mine if script_of(shape) == skill.script]
    if not skill.script or 2 * len(calls) <= len(mine):
        return False
    theirs = {folder for folder, shape in skill.commands if script_of(shape) == skill.script}
    ours = {folder for folder, _ in calls if folder} or {""}
    one = len({shape for _, shape in calls}) == 1
    return bool(ours & theirs) and (one or not skill.one_call)


def cover(mine: Sequence[procmatch.Step], skill: Skill) -> Cover:
    """How far `skill` covers these commands. Under `SKELETON_MIN` commands the share says too
    little to refuse a flow (`git commit` and `git push` are in many skills), so it stays under
    `COVERS`; the script rule needs no minimum."""
    if is_script_flow(mine, skill):
        return Cover(skill.name, 1.0, skill.script)
    hit = sum(any(procmatch.same_step(m, s) for s in skill.commands) for m in mine)
    share = hit / len(mine) if mine else 0.0
    return Cover(skill.name, share if len(mine) >= procmatch.SKELETON_MIN else 0.0)


def best(steps: Iterable[str], skills: Iterable[Skill]) -> Cover | None:
    """The skill that covers most of the steps' commands; None when none names any."""
    mine = commands(steps)
    found = [c for s in skills if (c := cover(mine, s)).share]
    return max(found, key=lambda c: (c.covers, c.share, not c.script), default=None)


def share_text(found: Cover) -> str:
    return f"its script {found.script}" if found.script else f"{found.share:.0%} of the commands"


def says(text: str, lesson: str) -> bool:
    """The skill already tells the lesson: its words in a row, or nearly all in one paragraph."""
    want = re.findall(r"\w+", lesson.casefold())
    if not want:
        return True
    if f" {' '.join(want)} " in f" {' '.join(re.findall(r'\w+', text.casefold()))} ":
        return True
    mine = procmatch.words([lesson])
    return len(mine) >= 4 and any(
        len(mine & procmatch.words([part])) >= SAID * len(mine)
        for part in re.split(r"\n\s*\n|\n(?=\s*[-*]\s)", text)
    )
