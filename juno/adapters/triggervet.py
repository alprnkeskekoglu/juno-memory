"""Write-time trigger vetting (#67): a stoplist word is dropped (or the list refused when nothing
else is left), and a trigger that matched a large share of the user's recent prompts is warned
about or refused, before it reaches a pitfall, knowledge, procedure or topic rule file.

The share comes from the shadow log, which holds the user's prompts (redacted), not tool commands:
a trigger that matches commands only (`head -n`) is caught by the stoplist, not by the share."""

import time
from collections.abc import Collection
from dataclasses import dataclass, field

from juno import config
from juno.adapters import shadowio
from juno.core import fold, topics
from juno.core.errors import FORMAT, Refused

DAYS = 7
DAY = 86400
MAX_PROMPTS = 2000


@dataclass
class Vetted:
    kept: list[str]
    notes: list[str] = field(default_factory=list)


def stoplist(cfg: config.Config) -> frozenset[str]:
    preset = cfg.get_str("language", "preset")
    return frozenset(
        f for f in (fold.fold(w, preset) for w in cfg.get_list("triggers", "stoplist")) if f
    )


def split_stoplisted(
    triggers: list[str], extra: frozenset[str] = frozenset()
) -> tuple[list[str], list[str]]:
    """(kept, dropped): the stoplist words of a list, dropped only when another trigger stays."""
    kept = [t for t in triggers if not topics.stoplisted(t, extra)]
    if not kept:
        return triggers, []
    return kept, [t for t in triggers if topics.stoplisted(t, extra)]


def recent_prompts(cfg: config.Config, now: float | None = None) -> list[str]:
    """The folded search text of the prompts of the last 7 days, newest `MAX_PROMPTS` at most."""
    cutoff = (time.time() if now is None else now) - DAYS * DAY
    try:
        entries, _ = shadowio.read(cfg.state)
    except OSError:
        return []
    prompts = [str(e.get("prompt") or "") for e in entries if float(e.get("ts", 0)) >= cutoff]
    preset = cfg.get_str("language", "preset")
    return [topics.search_text(p, preset) for p in prompts[-MAX_PROMPTS:] if p]


def prompt_hits(trigger: str, prompts: list[str]) -> int:
    pattern = topics.pattern(trigger)
    return sum(1 for p in prompts if trigger in p and pattern.search(p))


def vet(
    cfg: config.Config,
    found: list[str],
    now: float | None = None,
    have: Collection[str] = (),
) -> Vetted:
    """The triggers to write and the notes to print; raises `Refused` (format) when none is left.
    `have`: those the file holds already, which stay without being judged again."""
    extra = stoplist(cfg)
    problem = topics.triggers_problem(found, extra)
    if problem:
        raise Refused(problem, FORMAT)
    _, dropped = split_stoplisted(found, extra)
    dropped = [t for t in dropped if t not in have]
    out = Vetted([t for t in found if t not in dropped])
    if dropped:
        out.notes.append(
            f"dropped trigger{'s' if len(dropped) > 1 else ''} {', '.join(dropped)}: on the "
            "stoplist (a generic word matches most prompts and commands)"
        )
    prompts = recent_prompts(cfg, now)
    if len(prompts) < cfg.get_int("triggers", "min_prompts"):
        return out
    warn, refuse = (
        cfg.get_float("triggers", "warn_share"),
        cfg.get_float("triggers", "refuse_share"),
    )
    loud: list[str] = []
    for trigger in (t for t in out.kept if t not in have):
        hits = prompt_hits(trigger, prompts)
        share = hits / len(prompts)
        if share > refuse:
            loud.append(trigger)
        if share > warn:
            out.notes.append(
                f"trigger {trigger} matched {hits} of your {len(prompts)} prompts in the last "
                f"{DAYS} days ({share:.0%})"
                + (
                    f"; dropped (over [triggers] refuse_share {refuse:.0%})"
                    if share > refuse
                    else ""
                )
            )
    if loud and len(loud) == len(out.kept):
        raise Refused(
            f"triggers {', '.join(loud)} match more than {refuse:.0%} of your recent prompts; "
            "give a more specific trigger",
            FORMAT,
        )
    out.kept = [t for t in out.kept if t not in loud]
    return out


def report(vetted: Vetted) -> None:
    for note in vetted.notes:
        print(f"Juno: {note}")
