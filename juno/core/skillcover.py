"""Whether a skill that is already installed covers a procedure (#131).

A skill is read as data: the commands in its fenced shell blocks and inline code, compared with the
procedure's by the shapes of `procmatch`. It covers the procedure when it names `COVERS` of its
commands. A skill whose steps live in a script names that script alone; it covers a procedure that
calls the script. Nothing of a skill's text is run or shown to a model.
"""

import re
from collections.abc import Iterable, Sequence
from typing import NamedTuple

from juno.core import cmdseq, procmatch

COVERS = 0.7
MAX_CODE = 8000  # characters read of one code block
SAID = 0.8  # the share of a pitfall's words one paragraph of the skill must hold
FENCE_RE = re.compile(
    r"^[ \t]*(```+|~~~+)[ \t]*([\w+-]*)[^\n]*\n(.*?)(?:^[ \t]*\1[ \t]*$|\Z)", re.M | re.S
)
SHELLS = frozenset({"", "bash", "sh", "zsh", "shell", "console", "shell-session", "terminal"})
INLINE_RE = re.compile(r"`([^`\n]+)`")
PROMPT_RE = re.compile(r"^[ \t]*[$%>][ \t]+", re.M)
COMMENT_RE = re.compile(r"^[ \t]*#.*$", re.M)
VARIABLE_RE = re.compile(r"\$(?:\{\w+[^}\n]*\}|\w+)/")  # `${CLAUDE_PLUGIN_ROOT}/scripts/x.py`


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


def plain(code: str) -> str:
    """Code without prompts, comments, blank lines, line continuations and leading `$VAR/` of
    paths, cut at `MAX_CODE`: the shell patterns are slow on a long text made to be slow."""
    code = COMMENT_RE.sub("", PROMPT_RE.sub("", code[:MAX_CODE].replace("\\\n", " ")))
    return VARIABLE_RE.sub("", "\n".join(x for x in code.splitlines() if x.strip()))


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


def read(name: str, text: str) -> Skill:
    fenced = [m.group(3) for m in FENCE_RE.finditer(text) if m.group(2).casefold() in SHELLS]
    inline = INLINE_RE.findall(FENCE_RE.sub("\n", text))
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
    return list(dict.fromkeys(procmatch.skeleton(VARIABLE_RE.sub("", s) for s in steps)))


def cover(mine: Sequence[procmatch.Step], skill: Skill) -> Cover:
    """How far `skill` covers these commands. Under `SKELETON_MIN` commands the share says too
    little to refuse a flow (`git commit` and `git push` are in many skills), so it stays under
    `COVERS`; the script rule needs no minimum."""
    if skill.script:
        named = [(f, script_of(shape)) for f, shape in skill.commands]
        calls = {
            shape
            for folder, shape in mine
            if script_of(shape) == skill.script
            and any(procmatch.same_step((folder, script_of(shape)), n) for n in named)
        }
        if calls and (len(calls) == 1 or not skill.one_call):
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
