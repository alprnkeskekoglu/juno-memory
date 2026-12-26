"""The procedure curator: which procedures go stale, ask for review or get archived.

Deterministic, no model. A procedure's last signal is the later of its `updated` day and its
last tracked run (fired, invoked, judged). Pinned procedures are exempt from everything here.
- stale: no signal for `stale_days`; still injected by its triggers, no longer a skill.
- review: the last runs failed on the same text (`procrun.review`), or at least `retire_runs`
  judged runs with a fail share of 2/3 or more and no ok among the last three.
- archived (the only vault write): no signal for `archive_days`, in review for `review_days`,
  or beyond `max_active` active procedures (the longest idle first).
- proposed for the archive, never archived here: `led_runs` runs led by the same other skill and
  none that its own skill led clean (#130; off by default).
A missing command is reported, never archived on its own: the vault may come from a machine
that has the tool.
"""

import datetime
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from juno.core import cmdseq, procrun

DAY = 86400.0
CODE_RE = re.compile(r"`([^`]+)`")
PREFIXES = frozenset({"sudo", "env", "time", "nice", "command", "exec", "do", "then", "else"})
BUILTIN = frozenset(
    cmdseq.NOISE | cmdseq.LEADS | cmdseq.SHELL_WORDS | {"sudo", "env", "time", "nice"}
)


@dataclass
class Proc:
    slug: str
    fields: Mapping[str, object]
    body: str
    sha: str | None = None  # the current text's; runs of an older text do not count

    @property
    def pinned(self) -> bool:
        return str(self.fields.get("pinned") or "").casefold() == "true"


@dataclass
class Limits:
    stale_days: int = 30
    archive_days: int = 90
    review_days: int = 30
    max_active: int = 50
    retire_runs: int = 3
    review_fails: int = 2
    led_runs: int = 0  # 0: no archive proposals for procedures that repeat another skill


class Repeats(NamedTuple):
    """A procedure that only repeats another skill (#130)."""

    skill: str
    runs: int

    @property
    def why(self) -> str:
        return f"{self.runs} runs led by the skill {self.skill}, none by its own"


@dataclass
class Plan:
    stale: set[str] = field(default_factory=set)
    review: set[str] = field(default_factory=set)
    archive: dict[str, str] = field(default_factory=dict)  # slug -> reason
    review_since: dict[str, float] = field(default_factory=dict)
    propose: dict[str, Repeats] = field(default_factory=dict)  # the user archives these


def day_time(value: object) -> float:
    try:
        day = datetime.date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return 0.0
    return datetime.datetime(day.year, day.month, day.day, tzinfo=datetime.UTC).timestamp()


def last_signal(proc: Proc, runs: Sequence[Mapping[str, Any]], floor: float = 0.0) -> float:
    """`floor`: the curator's first pass, a restore, or the procedure's last trigger fire. An
    `irrelevant` run is no sign of use, nor is one another skill led."""
    used = [float(r.get("t") or 0) for r in runs if r.get("outcome") not in procrun.NO_USE]
    times = [day_time(proc.fields.get("updated")), floor, *used]
    return max(times)


def retiring(runs: Sequence[Mapping[str, Any]], min_runs: int, sha: str | None = None) -> bool:
    mine = [r for r in runs if sha is None or r.get("sha") == sha]
    judged = [r["outcome"] for r in mine if r.get("outcome") in procrun.JUDGED]
    if len(judged) < min_runs:
        return False
    return judged.count("failed") * 3 >= 2 * len(judged) and "ok" not in judged[-3:]


def led_by(runs: Sequence[Mapping[str, Any]]) -> Counter[str]:
    """Other skill -> how many of the runs it led (#130). A plugin's skill is `<plugin>:<skill>`,
    as in the skill catalog (#131); one the user typed by its short name counts with it."""
    names = [str(r.get("led")) for r in runs if r.get("outcome") == procrun.LED]
    full: dict[str, set[str]] = {}
    for name in names:
        full.setdefault(name.rsplit(":", 1)[-1], set()).add(name)
    longer = {short: found - {short} for short, found in full.items()}
    return Counter(next(iter(longer[n])) if len(longer.get(n, ())) == 1 else n for n in names)


def repeats_skill(
    runs: Sequence[Mapping[str, Any]],
    led: Sequence[Mapping[str, Any]],
    last: Mapping[str, Any] | None,
    least: int,
) -> Repeats | None:
    """The other skill a procedure only repeats: `least` of the `led` runs are its and none of
    the `runs` was led clean by the procedure's own skill. None when it does not, or when `least`
    is 0 (off)."""
    name, count = next(iter(led_by(led).most_common(1)), ("", 0))
    own = [r for r in runs if r.get("outcome") == "ok" and r.get("how") == "skill"]
    if least <= 0 or count < least or own or (last or {}).get("src") == "skill":
        return None
    return Repeats(name, count)


def plan(
    procs: Sequence[Proc],
    runs: Mapping[str, Sequence[Mapping[str, Any]]],
    since: Mapping[str, float],
    now: float,
    limits: Limits,
    floors: Mapping[str, float] | None = None,
    clean: Mapping[str, Mapping[str, Any]] | None = None,
    led: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
) -> Plan:
    """`clean` and `led`: the last clean run and the runs other skills led per slug, which the
    run window may no longer hold."""
    out = Plan()
    idle: list[tuple[float, str]] = []
    for proc in procs:
        if proc.pinned:
            continue
        mine = runs.get(proc.slug, [])
        quiet = now - last_signal(proc, mine, (floors or {}).get(proc.slug, 0.0))
        failing = procrun.review(mine, limits.review_fails, proc.sha)
        if failing or retiring(mine, limits.retire_runs, proc.sha):
            out.review.add(proc.slug)
            out.review_since[proc.slug] = since.get(proc.slug) or now
        if quiet >= limits.archive_days * DAY:
            out.archive[proc.slug] = f"no use in {limits.archive_days} days"
        elif (
            proc.slug in out.review
            and now - out.review_since[proc.slug] >= limits.review_days * DAY
        ):
            out.archive[proc.slug] = f"in review for {limits.review_days} days"
        else:
            if quiet >= limits.stale_days * DAY:
                out.stale.add(proc.slug)
            idle.append((quiet, proc.slug))
    pinned = sum(1 for p in procs if p.pinned)
    over = len(idle) + pinned - limits.max_active
    for _, slug in sorted(idle, reverse=True)[: max(over, 0)]:
        out.archive[slug] = f"over {limits.max_active} active procedures"
    for proc in procs:
        mine, others = runs.get(proc.slug, []), (led or {}).get(proc.slug, [])
        same = repeats_skill(mine, others, (clean or {}).get(proc.slug), limits.led_runs)
        if same and not proc.pinned and proc.slug not in out.archive:
            out.propose[proc.slug] = same
    return out


def commands(body: str) -> list[str]:
    """Executable names the steps run in backticks (not paths, not shell builtins)."""
    out: list[str] = []
    for code in CODE_RE.findall("\n".join(procrun.steps_of(body))):
        for part in cmdseq.SPLIT_RE.split(code.strip()):
            tokens = [t for t in part.split() if not cmdseq.ENV_RE.match(t)]
            while tokens and tokens[0] in PREFIXES:
                tokens = tokens[1:]
            if not tokens:
                continue
            name = tokens[0]
            if "/" in name or not cmdseq.NAME_RE.match(name) or name in BUILTIN:
                continue
            if name not in out:
                out.append(name)
    return out


def missing(body: str, which: Callable[[str], str | None] | None = None) -> list[str]:
    if which is None:
        import shutil  # late: the hooks that import this module must not load it

        which = shutil.which
    return [name for name in commands(body) if which(name) is None]
