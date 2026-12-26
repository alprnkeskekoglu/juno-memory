"""`<state>/procedures.json`: how each procedure's runs went, and what the card run should fix.

Lifecycle state stays out of the vault. Per slug, the last 10 runs: segment, time, outcome, how
it reached the session (`fired` by its triggers, `skill` by `/juno-<slug>` or the Skill tool),
who led it (`src`, and `led` with another skill's name: `core/proccredit.py`, #130) and the sha of
the procedure text it ran. Two failed runs of the same text => `review`: the
injected block and the skill say so, and the skill is not model-invocable. A clean run earns
model invocation for a `verified: user|none` procedure. `last_ok` keeps the last clean run per
slug outside those 10 rows, with the command skeleton of the text it ran, so an edit that leaves
the commands alone keeps the skill (`core/procearn.py`, #72). `led` keeps the runs another skill
led outside them too, so a full window neither hides them nor their lapse of an old clean run.
"""

import contextlib
import json
import os
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from typing import Any, NamedTuple

from juno import config
from juno.adapters import fs, procscripts, store, vaultview
from juno.core import (
    commandmask,
    proccredit,
    proccurate,
    procearn,
    procfmt,
    procrun,
    procscript,
    skillfmt,
    vaultfmt,
)
from juno.core.ledger import Segment
from juno.core.redact import redact

FILE = "procedures.json"
CHARS = 160
DAY = 86400.0
GONE_DAYS = 30  # what is kept of a procedure whose file is gone
LED_DAYS, LED_KEEP = 180, 200  # runs another skill led, per procedure
LOCK_SECONDS = 2.0
Runs = dict[str, list[dict[str, Any]]]


def path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, FILE)


def read(cfg: config.Config) -> dict[str, Any]:
    try:
        data = json.loads(store.read_text(path(cfg)) or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


@contextlib.contextmanager
def changing(cfg: config.Config) -> Iterator[dict[str, Any]]:
    """The state to change in place, written when it did change, under a lock: two sessions that
    end at once must not lose each other's rows. Never nested, and no other lock is taken inside.
    A lock that stays busy is a TimeoutError, which is an OSError."""
    fs.ensure_private_dir(cfg.state)
    with fs.locked(path(cfg) + ".lock", LOCK_SECONDS):
        data = read(cfg)
        yield data
        if data != read(cfg):
            put(cfg, data)


def load(cfg: config.Config) -> Runs:
    return runs_in(read(cfg))


def runs_in(data: Mapping[str, Any]) -> Runs:
    runs = data.get("runs")
    if not isinstance(runs, dict):
        return {}
    return {
        str(slug): [r for r in rows if isinstance(r, dict)]
        for slug, rows in runs.items()
        if isinstance(rows, list)
    }


def meta(cfg: config.Config) -> dict[str, Any]:
    """The curator's own fields: `review_since`, `missing`, `curated` (the last pass's day)."""
    return meta_in(read(cfg))


def meta_in(data: Mapping[str, Any]) -> dict[str, Any]:
    found = data.get("meta")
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
    return last_ok_in(cfg, read(cfg))


def last_ok_in(cfg: config.Config, data: Mapping[str, Any]) -> dict[str, procearn.Entry]:
    found = data.get("last_ok")
    if isinstance(found, dict):
        return {str(k): procearn.sound(v) for k, v in found.items() if isinstance(v, dict)}
    out: dict[str, procearn.Entry] = {}
    for slug, runs in runs_in(data).items():
        row = procearn.newest_ok(runs)
        if row:
            text = text_of_sha(cfg, slug, str(row["sha"]))
            out[slug] = procearn.entry(row, steps_in(text) if text else None)
    return out


def keep_last_ok(cfg: config.Config) -> None:
    """Fill `last_ok` in an older file, and hand it on when a procedure was renamed: a slug with
    no judged run of its own takes that of the slug whose file is gone (or archived: a rename
    through the verbs leaves the old file) and had the same text or the same steps. The runs move
    along only from a file that is gone, since an archived one may be restored. What is kept of a
    slug whose file stays gone is dropped after `GONE_DAYS`. With the lock busy the next sync
    does it."""
    data = read(cfg)
    if not data.get("runs") and not data.get("last_ok"):
        return
    try:
        with changing(cfg) as data:
            settle_slugs(cfg, data)
    except TimeoutError as exc:
        store.log_error(cfg, "procrun-lock", exc)


def settle_slugs(cfg: config.Config, data: dict[str, Any]) -> None:
    try:
        names = os.listdir(os.path.join(cfg.vault, "procedures"))
    except OSError:
        names = None  # no folder to look at: nothing is known to be gone
    data["last_ok"], data["runs"] = last_ok_in(cfg, data), runs_in(data)
    if names is not None:
        texts = {n[:-3]: procedure(cfg, n[:-3]) for n in sorted(names) if n.endswith(".md")}
        hand_over(data["last_ok"], data["runs"], data, texts)
        prune(data, set(texts), time.time())


def hand_over(
    last: dict[str, Any], runs: Runs, data: dict[str, Any], texts: dict[str, str]
) -> None:
    fields = {s: vaultfmt.parse_frontmatter(t)[0] for s, t in texts.items()}
    live = {s for s in texts if not vaultfmt.is_archived(fields[s])}
    led = data["led"] if isinstance(data.get("led"), dict) else {}
    own = {s for s, rows in runs.items() if any(procrun.speaks(r) for r in rows)} | set(led)
    for slug in sorted(live - set(last) - own):
        gone = {s: e for s, e in last.items() if s not in live}
        old = procearn.renamed(skillfmt.sha(texts[slug]), steps_in(texts[slug]), gone)
        if old is None:
            continue
        last[slug] = last[old] if old in texts else last.pop(old)
        if old not in texts:
            runs[slug] = [*runs.pop(old, []), *runs.get(slug, [])][-procrun.KEEP :]
            if old in led:
                led[slug] = led.pop(old)


def prune(data: dict[str, Any], there: set[str], now: float) -> None:
    """Forget the slugs whose file has been gone for `GONE_DAYS`; until then an undo or a rename
    in two steps finds everything again."""
    kept = [
        d
        for k in ("runs", "last_ok", "led", "asks", "scripts")
        if isinstance(d := data.get(k), dict)
    ]
    had = data.get("gone")
    since = had if isinstance(had, dict) else {}
    gone = {}
    for slug in {str(s) for d in kept for s in d} - there:
        first = since.get(slug)
        gone[slug] = first if isinstance(first, (int, float)) else round(now, 3)
        if now - gone[slug] >= GONE_DAYS * DAY:
            del gone[slug]
            for d in kept:
                d.pop(slug, None)
    data.pop("gone", None)
    if gone:
        data["gone"] = gone


def led_rows(cfg: config.Config) -> Runs:
    """Per slug the runs another skill led (`sid`, `t`, `led`), oldest first: apart from the
    window of ten runs, which drops them first (#130)."""
    return led_in(read(cfg))


def led_in(data: Mapping[str, Any]) -> Runs:
    raw = data.get("led")
    return {
        str(slug): [
            {"outcome": procrun.LED, "sid": str(r.get("sid")), "t": float(r["t"]), "led": r["led"]}
            for r in rows
            if isinstance(r, dict)
            and isinstance(r.get("t"), (int, float))
            and isinstance(r.get("led"), str)
        ]
        for slug, rows in (raw if isinstance(raw, dict) else {}).items()
        if isinstance(rows, list)
    }


def keep_led(led: Runs, slug: str, row: dict[str, Any]) -> None:
    """This segment's `led` run, once; a later card may have found another verdict, but one that
    says nothing takes no `led` run back (a full window has no row of it to compare with)."""
    if row.get("outcome") in ("unused", procrun.IRRELEVANT):
        return
    rows = [r for r in led.get(slug, []) if r["sid"] != row["sid"]]
    if row.get("outcome") == procrun.LED:
        rows.append({k: row.get(k) for k in ("sid", "t", "led")})
    cut = row["t"] - LED_DAYS * DAY
    led[slug] = [r for r in rows if r["t"] >= cut][-LED_KEEP:]


def save(
    cfg: config.Config,
    runs: Runs | None = None,
    extra: dict[str, Any] | None = None,
    last: dict[str, procearn.Entry] | None = None,
    asks: dict[str, Any] | None = None,
    led: Runs | None = None,
) -> None:
    """Replace whole parts of the state. What depends on the old value is read in `changing`."""
    given = {"runs": runs, "meta": extra, "last_ok": last, "asks": asks, "led": led}
    with changing(cfg) as data:
        data.update({k: v for k, v in given.items() if v is not None})


def put(cfg: config.Config, data: dict[str, Any]) -> None:
    fs.ensure_private_dir(cfg.state)
    fs.atomic_write(path(cfg), json.dumps(data, sort_keys=True).encode("utf-8"), 0o600)


def reviewing(cfg: config.Config) -> frozenset[str]:
    """Failed twice on the same text, or mostly failing over `retire_runs` judged runs, or its
    script stopped twice in a row for the same reason."""
    fails = cfg.get_int("procedures", "review_fails")
    least = cfg.get_int("procedures", "retire_runs")
    data = read(cfg)
    out: set[str] = set()
    for slug, rows in script_runs(data).items():
        script = procscripts.look(cfg, slug, procedure(cfg, slug))
        if script.span and procscript.stuck(rows, skillfmt.sha(script.text)):
            out.add(slug)
    for slug, runs in runs_in(data).items():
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
    return commandmask.shown(command)[:CHARS]


def ask_rows(cfg: config.Config) -> dict[str, dict[str, dict[str, Any]]]:
    """Per slug and phrase hash (`procasks.key`): `n`, the segments that used the procedure and
    typed the phrase, and `sid`, the last of them. Anything malformed is left out."""
    return asks_in(read(cfg))


def asks_in(data: Mapping[str, Any]) -> dict[str, dict[str, dict[str, Any]]]:
    raw = data.get("asks")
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

    typed = list(seg.prompts.values())
    with changing(cfg) as data:
        kept = asks_in(data)
        for slug in slugs:
            was, now = kept.get(slug, {}), {}
            for ask in procfmt.asks_of(vaultfmt.parse_frontmatter(procedure(cfg, slug))[0]):
                key = procasks.key(ask)
                now[key] = was.get(key, {"n": 1, "sid": ""})  # typed once, when it was learned
                if now[key]["sid"] != seg.sid and procasks.seen(ask, typed):
                    now[key] = {"n": now[key]["n"] + 1, "sid": seg.sid}
            if now != was:
                kept[slug] = now
                data["asks"] = {s: r for s, r in kept.items() if r and procedure(cfg, s)}


def ran_clean(cfg: config.Config, sid: str) -> list[str]:
    """The procedures with a clean run in this segment that they led."""
    return sorted(
        slug
        for slug, runs in load(cfg).items()
        if any(r.get("sid") == sid and r.get("outcome") == "ok" and r.get("src") for r in runs)
    )


def known_commands(
    cfg: config.Config, seg: Segment, slash: Collection[str]
) -> Callable[[str], bool]:
    """Whether a typed `/name` was a command: Claude Code expanded it in the transcript, or a
    skill or command of that name is installed (the transcript may be cut before it)."""
    installed: set[str] | None = None

    def known(name: str) -> bool:
        nonlocal installed
        if name in slash or ":" in name:  # `/plugin:skill` is no sentence
            return True
        if installed is None:
            from juno.adapters import skillcatalog  # late: it reads the exported skills

            try:
                installed = skillcatalog.callable_names(cfg, seg.repos)
            except Exception as exc:
                store.log_error(cfg, "procrun-commands", exc)
                installed = set()
        return name in installed

    return known


def sources(
    seg: Segment, slug: str, every: set[str], known: Callable[[str], bool]
) -> proccredit.Sources:
    """What could have led a run of `slug` in this segment, with the times."""

    def own(name: str) -> bool:
        tail = name.removeprefix(skillfmt.PREFIX)
        return tail != name and skillfmt.slug_of(tail, every) == slug

    return proccredit.Sources(
        [t for tail, t in seg.proc_uses if skillfmt.slug_of(tail, every) == slug],
        [t for fired, t in seg.proc_steps if fired == slug],
        proccredit.others(seg, own, known),
    )


class Judged(NamedTuple):
    slug: str
    row: dict[str, Any]
    steps: list[str]
    script: dict[str, Any] | None  # what the procedure's script said, when it was called


def script_row(row: Mapping[str, Any], text: str, said: procscript.Said) -> dict[str, Any]:
    out = {"sid": row["sid"], "t": row["t"], "sha": skillfmt.sha(text), "ok": said.ok}
    return out | ({} if said.ok else {"reason": said.reason})


def script_runs(data: Mapping[str, Any]) -> Runs:
    """Per slug the last runs of its script (#133), one per segment, oldest first."""
    raw = data.get("scripts")
    return {
        str(slug): [r for r in rows if isinstance(r, dict)]
        for slug, rows in (raw if isinstance(raw, dict) else {}).items()
        if isinstance(rows, list)
    }


def record(cfg: config.Config, judged: Sequence[Judged]) -> Runs:
    """Join this segment's rows with what is stored by now."""
    with changing(cfg) as data:
        runs, last, led = runs_in(data), last_ok_in(cfg, data), led_in(data)
        scripts = script_runs(data)
        for slug, found, steps, script in judged:
            if script:
                before = [r for r in scripts.get(slug, []) if r.get("sid") != script["sid"]]
                scripts[slug] = [*before, script][-procrun.KEEP :]
            row = procrun.joined(runs.get(slug, []), found)
            runs[slug] = procrun.merge(runs.get(slug, []), row)
            keep_led(led, slug, row)  # the full window may have dropped it
            clean = procearn.settle(last.pop(slug, None), row, found["sha"], steps)
            if clean:
                last[slug] = clean
        data |= {"runs": runs, "last_ok": last, "led": {s: r for s, r in led.items() if r}}
        data |= {"scripts": scripts} if scripts else {}
    return runs


HOW = {proccredit.BY_SKILL: "skill", proccredit.BY_STEPS: "fired"}


def track(
    cfg: config.Config,
    seg: Segment,
    commands: Sequence[procrun.Run],
    times: Sequence[float],
    slash: Collection[str] = (),
    outputs: Sequence[str] = (),
) -> str:
    """Judge this segment's runs; return the digest hint for the ones that broke and got fixed.
    `times`: when each command was called, 0.0 when unknown: nobody is credited with that one.
    `slash`: the slash commands Claude Code expanded in the segment. `outputs`: what each command
    printed, read only for a procedure's own script."""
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
    every_run = list(commands)
    every_time = [*times, *[0.0] * (len(commands) - len(times))]
    outputs = [*outputs, *[""] * (len(commands) - len(outputs))]
    known = known_commands(cfg, seg, slash)
    retired = vaultview.read_retired(cfg.state)
    lines: list[str] = []
    judged: list[Judged] = []
    for slug, way in sorted(how.items()):
        rel = f"procedures/{slug}.md"
        text = store.read_text(os.path.join(cfg.vault, rel))
        if not text or vaultfmt.hidden_reason(rel, text, retired):
            continue
        _, body = vaultfmt.parse_frontmatter(text)
        steps, checks = procrun.steps_of(body), procrun.checks_of(body)
        script = procscripts.look(cfg, slug, text)
        commands, times, said = procscripts.run_rows(
            script, skillfmt.skill_name(slug, every), slug, every_run, every_time, outputs
        )
        found = proccredit.judge(
            steps,
            checks,
            commands,
            times,
            sources(seg, slug, every, known),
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
        if result == "ok":
            row[procrun.FIXED] = procscript.fixed_marks(
                procscript.steps_of(body), [(r, bad) for r, _, bad in commands]
            )
        judged.append(Judged(slug, row, steps, said and script_row(row, script.text, said)))
        for number, broke, fixed in fixes[:2]:
            lines.append(
                f"- {rel} step {number} failed: $ {short(broke)} ; fixed by: $ {short(fixed)}"
            )
    runs = record(cfg, judged)
    here = [(s, r) for s in how for r in runs.get(s, []) if r.get("sid") == seg.sid]
    count_asks(cfg, seg, [s for s, r in here if r.get("outcome") not in procrun.NO_USE])
    if not lines:
        return ""
    return redact(
        "Procedures that broke this segment and how it was fixed (rewrite the procedure under "
        "the same slug with the fixed step and a pitfall, when the fix is what worked):\n"
        + "\n".join(lines)
    )
