import os
import time
from dataclasses import dataclass, field
from typing import Any

from juno import config
from juno.adapters import forgotten, gate, store
from juno.core.glossarylearn import Search
from juno.core.ledger import Segment
from juno.core.ownruns import Ran
from juno.core.skillcover import Skill

STATE_TAIL = 9
EVIDENCE = "engine: card run"
ACTOR = "job:card"


@dataclass
class Ctx:
    cfg: config.Config
    seg: Segment
    digest: str | None = None
    card_files: list[str] = field(default_factory=list)
    now: float = 0.0
    result: dict[str, Any] = field(default_factory=dict)
    turns: list[tuple[int, str]] | None = None
    turns_total: int = 0
    run: str = ""
    commands: list[tuple[str, bool]] = field(default_factory=list)  # (Bash command, failed)
    ran: list[Ran] = field(default_factory=list)  # the same with time and whose rows they are
    failures: list[tuple[str, str]] = field(default_factory=list)  # (command as typed, output)
    searches: list[Search] = field(default_factory=list)  # vault searches with their hits
    skills: list[Skill] = field(default_factory=list)  # the installed ones, for a new procedure
    flow: Any = None  # what `procgate.judge` found, for its `settle`

    def extra(self) -> dict[str, object]:
        return {"actor": ACTOR, "run": self.run}


@dataclass(frozen=True)
class Placed:
    """One vault file as a kind proposes it: the whole new text, nothing written yet."""

    rel: str
    text: str
    verb: str
    created: bool = False
    notes: tuple[Any, ...] = ()


def commit(
    ctx: Ctx, placed: Placed, evidence: str = EVIDENCE, replaces: bool = False
) -> gate.Result:
    """`replaces`: the write may put a line in the place of another; the archive keeps what the
    old one said and the run row names it."""
    before = gate.read(ctx.cfg, placed.rel) if replaces else ""
    res = gate.commit(
        ctx.cfg,
        ctx.seg,
        placed.verb,
        placed.rel,
        placed.text,
        evidence,
        extra=ctx.extra(),
        engine=True,
        run_cap=False,
    )
    if replaces:
        after = gate.read(ctx.cfg, placed.rel)
        gone = forgotten.replaced(ctx.cfg, ctx.seg, res, before, after, evidence, ctx.extra(), True)
        if gone:
            ctx.result.setdefault("replaced", []).extend(gone)
    return res


def today() -> str:
    return time.strftime("%Y-%m-%d")


def list_md(cfg: config.Config, sub: str) -> list[str]:
    try:
        return sorted(n for n in os.listdir(os.path.join(cfg.vault, sub)) if n.endswith(".md"))
    except OSError:
        return []


def vault_text(cfg: config.Config, rel: str) -> str:
    return store.read_text(os.path.join(cfg.vault, *rel.split("/")))


def status_of(proposed: int, done: int, reasons: dict[str, int]) -> str:
    if not proposed:
        return "none"
    if done:
        return "ok"
    top = max(reasons, key=lambda k: reasons[k]) if reasons else "invalid"
    return f"dropped:{top}"
