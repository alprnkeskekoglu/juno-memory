"""`<state>/procedures.json`: how each procedure's runs went, and what the card run should fix.

Lifecycle state stays out of the vault. Per slug, the last 10 runs: segment, time, outcome, how
it reached the session (`fired` by its triggers, `skill` by `/juno-<slug>` or the Skill tool)
and the sha of the procedure text it ran. Two failed runs of the same text => `review`: the
injected block and the skill say so, and the skill is not model-invocable. A clean run of the
current text earns model invocation for a `verified: user|none` procedure.
"""

import json
import os
import time
from collections.abc import Sequence
from typing import Any

from juno import config
from juno.adapters import fs, store, vaultview
from juno.core import proccurate, procrun, skillfmt, vaultfmt
from juno.core.ledger import Segment
from juno.core.redact import redact

FILE = "procedures.json"
CHARS = 160


def path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, FILE)


def read(cfg: config.Config) -> dict[str, Any]:
    try:
        data = json.loads(store.read_text(path(cfg)) or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def load(cfg: config.Config) -> dict[str, list[dict[str, Any]]]:
    runs = read(cfg).get("runs")
    if not isinstance(runs, dict):
        return {}
    return {str(k): v for k, v in runs.items() if isinstance(v, list)}


def meta(cfg: config.Config) -> dict[str, Any]:
    """The curator's own fields: `review_since`, `missing`, `curated` (the last pass's day)."""
    found = read(cfg).get("meta")
    return found if isinstance(found, dict) else {}


def save(
    cfg: config.Config,
    runs: dict[str, list[dict[str, Any]]] | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    data = read(cfg)
    if runs is not None:
        data["runs"] = runs
    if extra is not None:
        data["meta"] = extra
    fs.ensure_private_dir(cfg.state)
    fs.atomic_write(path(cfg), json.dumps(data, sort_keys=True).encode("utf-8"), 0o600)


def reviewing(cfg: config.Config) -> frozenset[str]:
    """Failed twice on the same text, or mostly failing over `retire_runs` judged runs."""
    fails = cfg.get_int("procedures", "review_fails")
    least = cfg.get_int("procedures", "retire_runs")
    out: set[str] = set()
    for slug, runs in load(cfg).items():
        text = store.read_text(os.path.join(cfg.vault, "procedures", f"{slug}.md"))
        sha = skillfmt.sha(text) if text else None
        if procrun.review(runs, fails, sha) or proccurate.retiring(runs, least, sha):
            out.add(slug)
    return frozenset(out)


def earned(cfg: config.Config, slug: str, text: str) -> bool:
    return procrun.earned(load(cfg).get(slug, []), skillfmt.sha(text))


def short(command: str) -> str:
    return " ".join(command.split())[:CHARS]


def track(cfg: config.Config, seg: Segment, commands: Sequence[procrun.Run]) -> str:
    """Judge this segment's runs; return the digest hint for the ones that broke and got fixed."""
    if not seg.procs_fired and not seg.procs_used:
        return ""
    try:
        every = {
            n[:-3] for n in os.listdir(os.path.join(cfg.vault, "procedures")) if n.endswith(".md")
        }
    except OSError:
        every = set()
    used = {skillfmt.slug_of(s, every) for s in seg.procs_used}
    how = dict.fromkeys(seg.procs_fired, "fired") | dict.fromkeys(used, "skill")
    runs = load(cfg)
    retired = vaultview.read_retired(cfg.state)
    lines: list[str] = []
    for slug, way in sorted(how.items()):
        rel = f"procedures/{slug}.md"
        text = store.read_text(os.path.join(cfg.vault, rel))
        if not text or vaultfmt.hidden_reason(rel, text, retired):
            continue
        _, body = vaultfmt.parse_frontmatter(text)
        steps = procrun.steps_of(body)
        result = procrun.outcome(
            steps,
            procrun.checks_of(body),
            commands,
            cfg.get_int("procedures", "min_grounded"),
            cfg.get_float("procedures", "grounded_share"),
        )
        fixes = procrun.repairs(steps, commands)
        result = "repaired" if fixes else result
        if (
            result == "unused"
            and way == "fired"
            and slug not in seg.procs_strong
            and not procrun.touched(steps, procrun.checks_of(body), commands)
        ):
            result = procrun.IRRELEVANT
        row = {"sid": seg.sid, "t": round(time.time(), 3), "outcome": result, "how": way}
        runs[slug] = procrun.merge(runs.get(slug, []), {**row, "sha": skillfmt.sha(text)})
        for number, broke, fixed in fixes[:2]:
            lines.append(
                f"- {rel} step {number} failed: $ {short(broke)} ; fixed by: $ {short(fixed)}"
            )
    save(cfg, runs=runs)
    if not lines:
        return ""
    return redact(
        "Procedures that broke this segment and how it was fixed (rewrite the procedure under "
        "the same slug with the fixed step and a pitfall, when the fix is what worked):\n"
        + "\n".join(lines)
    )
