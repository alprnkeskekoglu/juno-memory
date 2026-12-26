"""`<state>/procedures.json`: how each procedure's runs went, and what the card run should fix.

Lifecycle state stays out of the vault. Per slug, the last 10 runs: segment, time, outcome, how
it reached the session (`fired` by its triggers, `skill` by `/juno-<slug>` or the Skill tool),
who led it (`src`, and `led` with another skill's name: `core/proccredit.py`, #130) and the sha of
the procedure text it ran. Two failed runs of the same text => `review`: the
injected block and the skill say so, and the skill is not model-invocable. A clean run earns
model invocation for a `verified: user|none` procedure. `last_ok` keeps the last clean run per
slug outside those 10 rows, with the command skeleton of the text it ran, so an edit that leaves
the commands alone keeps the skill (`core/procearn.py`, #72).
"""

import json
import os
import time
from collections.abc import Mapping, Sequence
from typing import Any

from juno import config
from juno.adapters import fs, store, vaultview
from juno.core import proccredit, proccurate, procearn, procfmt, procrun, skillfmt, vaultfmt
from juno.core.ledger import Segment
from juno.core.redact import redact

FILE = "procedures.json"
CHARS = 160
Runs = dict[str, list[dict[str, Any]]]


def path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, FILE)


def read(cfg: config.Config) -> dict[str, Any]:
    try:
        data = json.loads(store.read_text(path(cfg)) or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def load(cfg: config.Config) -> Runs:
    runs = read(cfg).get("runs")
    if not isinstance(runs, dict):
        return {}
    return {str(k): v for k, v in runs.items() if isinstance(v, list)}


def meta(cfg: config.Config) -> dict[str, Any]:
    """The curator's own fields: `review_since`, `missing`, `curated` (the last pass's day)."""
    found = read(cfg).get("meta")
    return found if isinstance(found, dict) else {}


def procedure(cfg: config.Config, slug: str) -> str:
    return store.read_text(os.path.join(cfg.vault, "procedures", f"{slug}.md"))


def steps_in(text: str) -> list[str]:
    return procrun.steps_of(vaultfmt.parse_frontmatter(text)[1])


def text_of_sha(cfg: config.Config, slug: str, sha: str) -> str:
    """The procedure text with this sha: the file as it is, else a backup of an earlier version."""
    text = procedure(cfg, slug)
    if skillfmt.sha(text) == sha:
        return text
    root = os.path.join(cfg.state, "backups")
    suffix = f"-procedures%{slug}.md"
    try:
        days = [d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d))]
        found = [os.path.join(root, d, n) for d in days for n in os.listdir(os.path.join(root, d))]
    except OSError:
        return ""
    for path_ in sorted((p for p in found if p.endswith(suffix)), reverse=True):
        old = store.read_text(path_)
        if skillfmt.sha(old) == sha:
            return old
    return ""


def last_ok(cfg: config.Config) -> dict[str, procearn.Entry]:
    """Per slug the last clean run (`procearn`). A file from before it was kept has none: it is
    filled from the newest clean row, compared later by the text that run used when the file or
    a backup still has it. `keep_last_ok` writes that down once."""
    found = read(cfg).get("last_ok")
    if isinstance(found, dict):
        return {str(k): v for k, v in found.items() if isinstance(v, dict)}
    out: dict[str, procearn.Entry] = {}
    for slug, runs in load(cfg).items():
        row = procearn.newest_ok([r for r in runs if isinstance(r, dict)])
        if row:
            text = text_of_sha(cfg, slug, str(row["sha"]))
            out[slug] = procearn.entry(row, steps_in(text) if text else None)
    return out


def keep_last_ok(cfg: config.Config) -> None:
    """Fill `last_ok` in an older file, and hand it on when a procedure was renamed: a slug
    without one takes that of the slug whose file is gone (or archived: a rename through the
    verbs leaves the old file) and had the same text or the same steps. The runs move along
    only from a file that is gone, since an archived one may be restored."""
    data = read(cfg)
    if not data.get("runs") and not data.get("last_ok"):
        return
    last, runs = last_ok(cfg), load(cfg)
    before = json.dumps([last, runs], sort_keys=True)
    try:
        names = os.listdir(os.path.join(cfg.vault, "procedures"))
    except OSError:
        names = []
    texts = {n[:-3]: procedure(cfg, n[:-3]) for n in sorted(names) if n.endswith(".md")}
    live = {
        s for s, t in texts.items() if not vaultfmt.is_archived(vaultfmt.parse_frontmatter(t)[0])
    }
    for slug in sorted(live - set(last)):
        gone = {s: e for s, e in last.items() if s not in live}
        old = procearn.renamed(skillfmt.sha(texts[slug]), steps_in(texts[slug]), gone)
        if old is None:
            continue
        last[slug] = last[old] if old in texts else last.pop(old)
        if old not in texts and not runs.get(slug):
            runs[slug] = runs.pop(old, [])
    if "last_ok" not in data or json.dumps([last, runs], sort_keys=True) != before:
        save(cfg, runs=runs, last=last)


def save(
    cfg: config.Config,
    runs: Runs | None = None,
    extra: dict[str, Any] | None = None,
    last: dict[str, procearn.Entry] | None = None,
    asks: dict[str, Any] | None = None,
) -> None:
    data = read(cfg)
    if asks is not None:
        data["asks"] = asks
    if runs is not None:
        data["runs"] = runs
    if last is not None:
        data["last_ok"] = last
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


def standings(cfg: config.Config, texts: Mapping[str, str]) -> dict[str, procearn.Standing]:
    """What each procedure's clean runs are worth for its current text."""
    runs, last = load(cfg), last_ok(cfg)
    return {
        slug: procearn.standing(
            runs.get(slug, []), last.get(slug), skillfmt.sha(text), steps_in(text)
        )
        for slug, text in texts.items()
    }


def earned(cfg: config.Config, slug: str, text: str) -> bool:
    return standings(cfg, {slug: text})[slug].level == procearn.EARNED


def short(command: str) -> str:
    return " ".join(command.split())[:CHARS]


def ask_rows(cfg: config.Config) -> dict[str, dict[str, dict[str, Any]]]:
    """Per slug and phrase hash (`procasks.key`): `n`, the segments that used the procedure and
    typed the phrase, and `sid`, the last of them. Anything malformed is left out."""
    raw = read(cfg).get("asks")
    return {
        str(slug): {
            str(k): {"n": v["n"], "sid": str(v.get("sid") or "")}
            for k, v in rows.items()
            if isinstance(v, dict) and type(v.get("n")) is int
        }
        for slug, rows in (raw if isinstance(raw, dict) else {}).items()
        if isinstance(rows, dict)
    }


def ask_counts(cfg: config.Config, slug: str) -> dict[str, int]:
    return {k: v["n"] for k, v in ask_rows(cfg).get(slug, {}).items()}


def count_asks(cfg: config.Config, seg: Segment, slugs: Sequence[str]) -> None:
    """Count this segment, once, for every phrase the user typed in it."""
    from juno.core import procasks  # late: only a card run counts them

    kept = ask_rows(cfg)
    typed = list(seg.prompts.values())
    changed = False
    for slug in slugs:
        was, now = kept.get(slug, {}), {}
        for ask in procfmt.asks_of(vaultfmt.parse_frontmatter(procedure(cfg, slug))[0]):
            key = procasks.key(ask)
            now[key] = was.get(key, {"n": 1, "sid": ""})  # typed once, when it was learned
            if now[key]["sid"] != seg.sid and procasks.seen(ask, typed):
                now[key] = {"n": now[key]["n"] + 1, "sid": seg.sid}
        changed = changed or now != was
        kept[slug] = now
    if changed:
        save(cfg, asks={s: rows for s, rows in kept.items() if rows and procedure(cfg, s)})


def ran_clean(cfg: config.Config, sid: str) -> list[str]:
    """The procedures with a clean run in this segment that they led."""
    return sorted(
        slug
        for slug, runs in load(cfg).items()
        if any(r.get("sid") == sid and r.get("outcome") == "ok" and r.get("src") for r in runs)
    )


def sources(seg: Segment, slug: str, every: set[str]) -> proccredit.Sources:
    """What could have led a run of `slug` in this segment, with the times."""

    def own(name: str) -> bool:
        tail = name.removeprefix(skillfmt.PREFIX)
        return tail != name and skillfmt.slug_of(tail, every) == slug

    return proccredit.Sources(
        [t for tail, t in seg.proc_uses if skillfmt.slug_of(tail, every) == slug],
        [t for fired, t in seg.proc_steps if fired == slug],
        proccredit.others(seg, own),
    )


HOW = {proccredit.BY_SKILL: "skill", proccredit.BY_STEPS: "fired"}


def track(
    cfg: config.Config,
    seg: Segment,
    commands: Sequence[procrun.Run],
    times: Sequence[float] = (),
) -> str:
    """Judge this segment's runs; return the digest hint for the ones that broke and got fixed.
    `times`: when each command was called; one without a time counts as run last."""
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
    runs, last = load(cfg), last_ok(cfg)
    times = [*times, *[0.0] * (len(commands) - len(times))]
    retired = vaultview.read_retired(cfg.state)
    lines: list[str] = []
    for slug, way in sorted(how.items()):
        rel = f"procedures/{slug}.md"
        text = store.read_text(os.path.join(cfg.vault, rel))
        if not text or vaultfmt.hidden_reason(rel, text, retired):
            continue
        _, body = vaultfmt.parse_frontmatter(text)
        steps, checks = procrun.steps_of(body), procrun.checks_of(body)
        found = proccredit.judge(
            steps,
            checks,
            commands,
            times,
            sources(seg, slug, every),
            cfg.get_int("procedures", "min_grounded"),
            cfg.get_float("procedures", "grounded_share"),
        )
        fixes = procrun.repairs(steps, commands)
        result = "repaired" if fixes and not found.led else found.outcome
        if (
            result == "unused"
            and way == "fired"
            and slug not in seg.procs_strong
            and not procrun.touched(steps, checks, commands)
        ):
            result = procrun.IRRELEVANT
        sha = skillfmt.sha(text)
        row: dict[str, Any] = {"sid": seg.sid, "t": round(time.time(), 3), "sha": sha}
        row |= {"outcome": result, "how": HOW.get(found.src, way), "src": found.src}
        row |= {"led": found.led} if found.led else {}
        runs[slug] = procrun.merge(runs.get(slug, []), row)
        for kept in (r for r in runs[slug] if r.get("sid") == seg.sid):
            clean = procearn.settle(last.pop(slug, None), kept, sha, steps)
            if clean:
                last[slug] = clean
        for number, broke, fixed in fixes[:2]:
            lines.append(
                f"- {rel} step {number} failed: $ {short(broke)} ; fixed by: $ {short(fixed)}"
            )
    save(cfg, runs=runs, last=last)
    here = [(s, r) for s in how for r in runs.get(s, []) if r.get("sid") == seg.sid]
    count_asks(cfg, seg, [s for s, r in here if r.get("outcome") not in procrun.NO_USE])
    if not lines:
        return ""
    return redact(
        "Procedures that broke this segment and how it was fixed (rewrite the procedure under "
        "the same slug with the fixed step and a pitfall, when the fix is what worked):\n"
        + "\n".join(lines)
    )
