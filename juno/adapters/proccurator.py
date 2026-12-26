"""The daily procedure curator pass (spec, self-learning phase 6), run by SessionStart.

Once a day: re-plan every active procedure (`core/proccurate.py`), keep when each one entered
review and which commands it names that this machine lacks (`<state>/procedures.json` meta),
and archive what the plan says through `gate.commit` as actor `auto`, one run id for the pass,
so `juno undo --run <id>` restores all of it. Archiving is the only vault write; it needs
`procedures` in `[autonomy] kinds` and the guards of the settle pass (interactive, not a job,
[nosave] or private segment), and runs under the vault lock.

Signals that keep a procedure alive besides its `updated` day and tracked runs: its last trigger
fire (`firesio`; not one in a segment whose run another skill led), the curator's first pass (so
an old vault is not archived on day one), and a restore, by `juno undo --run` or
`juno procedures restore` (so it is not archived again).
"""

import datetime
import hashlib
import os
import time
from typing import Any

from juno import config
from juno.adapters import firesio, fs, gate, procrunio, store, vaultview
from juno.core import (
    autonomy,
    procarchive,
    proccurate,
    procfmt,
    skillfmt,
    topics,
    vaultfmt,
    writegate,
)
from juno.core.errors import Refused
from juno.core.ledger import Segment

KIND = "procedures"
LOCK_SECONDS = 0.3
NAMED = 5


def limits(cfg: config.Config) -> proccurate.Limits:
    get = cfg.get_int
    return proccurate.Limits(
        stale_days=get("procedures", "stale_days"),
        archive_days=get("procedures", "archive_days"),
        review_days=get("procedures", "review_days"),
        max_active=get("procedures", "max_active"),
        retire_runs=get("procedures", "retire_runs"),
        review_fails=get("procedures", "review_fails"),
        led_runs=get("procedures", "led_archive_runs"),
    )


def active(cfg: config.Config) -> list[tuple[proccurate.Proc, str]]:
    """Every procedure that is not archived, hidden or private, with its text."""
    folder = os.path.join(cfg.vault, "procedures")
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".md"))
    except OSError:
        return []
    retired = vaultview.read_retired(cfg.state)
    out: list[tuple[proccurate.Proc, str]] = []
    for name in names:
        rel = f"procedures/{name}"
        text = store.read_text(os.path.join(folder, name))
        if not text or vaultfmt.hidden_reason(rel, text, retired):
            continue
        fields, body = vaultfmt.parse_frontmatter(text)
        out.append((proccurate.Proc(name[:-3], fields, body, skillfmt.sha(text)), text))
    return out


def floors(cfg: config.Config, info: dict[str, Any], slugs: list[str]) -> dict[str, float]:
    first = float(info.get("first") or 0)
    restored = info.get("restored") or {}
    led = {
        (slug, str(run.get("sid")))
        for slug, runs in procrunio.led_rows(cfg).items()
        for run in runs
    }
    fired: dict[str, float] = {}
    for row in firesio.rows(cfg):
        name = str(row["name"])
        if name.startswith(topics.PROCEDURE_PREFIX) and not row.get("weak"):
            slug = name[len(topics.PROCEDURE_PREFIX) :]
            if (slug, str(row.get("sid"))) in led:
                continue  # another skill ran the steps there: the fire is no use of it either
            fired[slug] = max(fired.get(slug, 0.0), float(row["t"]))
    return {s: max(first, float(restored.get(s) or 0), fired.get(s, 0.0)) for s in slugs}


def current(cfg: config.Config, now: float | None = None) -> proccurate.Plan:
    found = [p for p, _ in active(cfg)]
    info = procrunio.meta(cfg)
    since = {str(k): float(v) for k, v in (info.get("review_since") or {}).items()}
    lows = floors(cfg, info, [p.slug for p in found])
    stamp = now or time.time()
    runs, clean = procrunio.load(cfg), procrunio.last_ok(cfg)
    kept = info.get("restored") or {}  # the user has decided about the runs before that
    led = {
        slug: [r for r in rows if r["t"] > float(kept.get(slug) or 0)]
        for slug, rows in procrunio.led_rows(cfg).items()
    }
    return proccurate.plan(found, runs, since, stamp, limits(cfg), lows, clean, led)


def stale(cfg: config.Config) -> frozenset[str]:
    return frozenset(current(cfg).stale)


def touch(cfg: config.Config, slug: str, now: float | None = None) -> None:
    """A restore: the procedure starts a fresh signal and leaves review."""
    with procrunio.changing(cfg) as data:
        info = data["meta"] = procrunio.meta_in(data)
        info.setdefault("restored", {})[slug] = round(now or time.time(), 3)
        (info.get("review_since") or {}).pop(slug, None)
        (info.get("archived") or {}).pop(slug, None)


def evidence(slug: str) -> str:
    return gate.auto_evidence(KIND, {"id": "s" + hashlib.sha256(slug.encode()).hexdigest()[:6]})


def archive(cfg: config.Config, seg: Segment, run: str, slug: str, why: str) -> bool:
    """Under the vault lock, on the text as it is now (a card job may have rewritten it)."""
    rel = f"procedures/{slug}.md"
    extra: dict[str, object] = {
        "actor": autonomy.ACTOR,
        "run": run,
        "auto_kind": KIND,
        "reason": why,
    }
    try:
        with fs.locked(os.path.join(cfg.state, "vault.lock"), LOCK_SECONDS):
            text = store.read_text(gate.vault_file(cfg, rel))
            if not text or vaultfmt.is_archived(vaultfmt.parse_frontmatter(text)[0]):
                return False
            new = writegate.set_field(text, "status", "archived")
            new = writegate.set_field(new, procfmt.REASON, procarchive.curator_reason(why))
            res = gate.commit(
                cfg, seg, "procedure", rel, new, evidence(slug), extra=extra, engine=True,
                run_cap=False, refresh=False,
            )  # fmt: skip
    except (Refused, TimeoutError) as exc:
        store.log_error(cfg, "curator", exc)
        return False
    return res.changed


def run_pass(cfg: config.Config, seg: Segment, now: float | None = None) -> str:
    """The notice line for what this pass archived, or `""`."""
    from juno.adapters import autosettle  # late: the hooks that read stale() must not load it

    if autosettle.refusal(cfg, seg):
        return ""
    now = now or time.time()
    today = datetime.date.fromtimestamp(now).isoformat()
    info = procrunio.meta(cfg)
    if info.get("curated") == today:
        return ""
    found = active(cfg)
    alive = {p.slug for p, _ in found}
    info.setdefault("first", round(now, 3))
    archived: dict[str, float] = dict(info.get("archived") or {})
    for slug in [s for s in archived if s in alive]:  # undone since: keep it, fresh start
        info.setdefault("restored", {})[slug] = round(now, 3)
        (info.get("review_since") or {}).pop(slug, None)
        del archived[slug]
    info["archived"] = archived
    procrunio.save(cfg, extra=info)
    plan = current(cfg, now)
    missing = {p.slug: m for p, _ in found if (m := proccurate.missing(p.body))}
    info.update({"curated": today, "review_since": plan.review_since, "missing": missing})
    procrunio.save(cfg, extra=info)
    allowed = cfg.get_bool("autonomy", "auto") and KIND in cfg.get_list("autonomy", "kinds")
    if not (allowed and plan.archive):
        return ""
    run = autonomy.run_id()
    done = {s: why for s, why in plan.archive.items() if archive(cfg, seg, run, s, why)}
    if done:
        info["archived"] = {**archived, **{s: round(now, 3) for s in done}}
        procrunio.save(cfg, extra=info)
    return notice(done, run)


def notice(done: dict[str, Any], run: str) -> str:
    if not done:
        return ""
    shown = sorted(done.items())[:NAMED]
    names = "; ".join(f"procedures/{s}.md ({why})" for s, why in shown)
    more = f"; and {len(done) - NAMED} more" if len(done) > NAMED else ""
    return (
        f"Juno archived {len(done)} procedure(s) at this start (`juno undo --run {run}` restores "
        f"them): {names}{more}. In your first reply, tell the user in one line, with that command."
    )
