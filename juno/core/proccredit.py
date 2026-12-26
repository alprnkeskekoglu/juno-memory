"""Who led a procedure's run: its own skill, its injected steps, another skill, or nobody (#130).

The commands alone do not say why they ran. The leader of a command is the skill invoked last
before it; without one, the steps the hook injected before it. The first matching command the
procedure leads starts its own run: what ran before (another skill's run, or the model on its
own, such as the command that set the trigger off) is not credited to it, what follows is, as
long as it meets the bar. A run that another skill led is `led`, with that skill's name.

Steps injected while another skill was at work, which had already run the first of them, are part
of that skill's run: "go on" from the user ends its influence but starts no run of the procedure.
A command the transcript gives no time for is credited to nobody.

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
FOREVER = float("inf")  # the end of an influence nothing ended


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


def others(
    seg: Segment, own: Callable[[str], bool], known: Callable[[str], bool] = lambda name: True
) -> list[Skill]:
    """The main session's skills but `own` ones, each with the time its influence ended. A typed
    `/name` is one only when it is `known`: `/checkout returns 500` is a sentence."""
    typed = [(seg.prompt_t.get(pid, 0.0), text) for pid, text in seg.prompts.items()]
    out = []
    for call in seg.skills:
        if call.agent or own(call.name) or skillfmt.juno_own(call.name):
            continue
        if call.typed and not known(call.name):
            continue
        ends = (t for t, text in typed if t > call.t and not mentions(text, call.name))
        out.append(Skill(call.name, call.t, min(ends, default=FOREVER)))
    return out


def leader(t: float, src: Sources) -> tuple[str, str]:
    """(who, the other skill's name) for a command that started at `t`, 0.0 when unknown."""
    if not t:
        return "", ""
    own = max((u for u in src.uses if u <= t), default=None)
    active = [s for s in src.others if s.start <= t and t < s.end]
    last = max(active, key=lambda s: s.start, default=None)
    if last and (own is None or last.start > own):
        return BY_OTHER, last.name
    if own is not None:
        return BY_SKILL, ""
    return (BY_STEPS, "") if any(s <= t for s in src.steps) else ("", "")


def taken_over(first: dict[str, tuple[int, str]], times: Sequence[float], src: Sources) -> bool:
    """The other skill ran the first step, and all the steps the procedure's run could follow
    were injected during that skill's influence."""
    start, who = first[BY_STEPS]
    if who != BY_STEPS or BY_OTHER not in first or first[BY_OTHER][0] > start:
        return False
    spans = [s for s in src.others if s.name == first[BY_OTHER][1]]
    given = [t for t in src.steps if t <= times[start]]
    return all(any(s.start <= t < s.end for s in spans) for t in given)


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
            who, name = leader(times[i], src)
            first.setdefault(BY_STEPS if who == BY_SKILL else who, (i, name or who))
    if BY_STEPS in first and not taken_over(first, times, src):
        start, who = first[BY_STEPS]  # its own run, by its skill or its injected steps
        found = procrun.outcome(steps, checks, commands[start:], min_grounded, share)
        if found != "unused":
            return Verdict(found, who)
    if BY_OTHER in first:
        start, name = first[BY_OTHER]
        if procrun.followed(steps, commands[start:], min_grounded, share):
            return Verdict(procrun.LED, BY_OTHER, name)
    return Verdict("unused")
