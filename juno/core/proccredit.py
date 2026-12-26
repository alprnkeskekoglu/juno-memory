"""Who led a procedure's run: its own skill, its injected steps, another skill, or nobody (#130).

The commands alone do not say why they ran. The leader of a command is the skill invoked last
before it; without one, the steps the hook injected before it. The first matching command the
procedure leads starts its own run: what ran before (another skill's run, or the model on its
own, such as the command that set the trigger off) is not credited to it, what follows is, as
long as it meets the bar. A run that another skill led is `led`, with that skill's name.

A skill's influence ends at the next prompt the user types that does not mention it. The
procedure's own skill keeps its influence: its steps stay in the session. Skills a subagent
calls lead only that subagent, whose commands are never judged, and Juno's own plugin skills
(search, backlog, learn) lead no flow.
"""

import re
from collections.abc import Callable, Sequence
from typing import NamedTuple

from juno.core import fold, procrun, skillfmt
from juno.core.ledger import Segment

BY_SKILL, BY_STEPS, BY_OTHER = "skill", "steps", "other"
UNKNOWN_TIME = float("inf")  # a command without a time ran after everything the ledger holds


class Skill(NamedTuple):
    name: str
    start: float
    end: float


class Sources(NamedTuple):
    uses: Sequence[float] = ()  # when the procedure's own skill was invoked
    steps: Sequence[float] = ()  # when its steps, not a pointer, were injected
    others: Sequence[Skill] = ()


class Verdict(NamedTuple):
    outcome: str
    src: str = ""  # who led it: BY_SKILL, BY_STEPS, BY_OTHER, or "" for nobody
    led: str = ""  # the other skill's name


def mentions(text: str, name: str) -> bool:
    """The prompt names the skill: `plugin:cut-release`, `cut-release` or `cut release`."""
    folded = fold.fold(text)
    bare = name.rsplit(":", 1)[-1]
    forms = {fold.fold(f) for f in (name, bare, re.sub(r"[-_]+", " ", bare))}
    return any(re.search(rf"(?<![\w-]){re.escape(f)}(?![\w-])", folded) for f in forms)


def others(seg: Segment, own: Callable[[str], bool]) -> list[Skill]:
    """The main session's skills but `own` ones, each with the time its influence ended."""
    typed = [(seg.prompt_t.get(pid, 0.0), text) for pid, text in seg.prompts.items()]
    out = []
    for call in seg.skills:
        if call.agent or own(call.name) or skillfmt.juno_own(call.name):
            continue
        ends = (t for t, text in typed if t > call.t and not mentions(text, call.name))
        out.append(Skill(call.name, call.t, min(ends, default=UNKNOWN_TIME)))
    return out


def leader(t: float, src: Sources) -> tuple[str, str]:
    """(who, the other skill's name) for a command that started at `t`."""
    own = max((u for u in src.uses if u <= t), default=None)
    active = [s for s in src.others if s.start <= t and (t < s.end or s.end == UNKNOWN_TIME)]
    last = max(active, key=lambda s: s.start, default=None)
    if last and (own is None or last.start > own):
        return BY_OTHER, last.name
    if own is not None:
        return BY_SKILL, ""
    return (BY_STEPS, "") if any(s <= t for s in src.steps) else ("", "")


def judge(
    steps: Sequence[str],
    checks: Sequence[str],
    commands: Sequence[procrun.Run],
    times: Sequence[float],
    src: Sources,
    min_grounded: int = 2,
    share: float = 0.5,
) -> Verdict:
    """`procrun.outcome` of the commands the procedure led, `led` when another skill's commands
    meet the bar instead, else `unused`."""
    first: dict[str, tuple[int, str]] = {}
    for i, command in enumerate(commands):
        if procrun.touched(steps, checks, [command]):
            who, name = leader(times[i] or UNKNOWN_TIME, src)
            first.setdefault(BY_STEPS if who == BY_SKILL else who, (i, name or who))
    if BY_STEPS in first:  # the procedure's own run, by its skill or its injected steps
        start, who = first[BY_STEPS]
        found = procrun.outcome(steps, checks, commands[start:], min_grounded, share)
        if found != "unused":
            return Verdict(found, who)
    if BY_OTHER in first:
        start, name = first[BY_OTHER]
        if procrun.followed(steps, commands[start:], min_grounded, share):
            return Verdict(procrun.LED, BY_OTHER, name)
    return Verdict("unused")
