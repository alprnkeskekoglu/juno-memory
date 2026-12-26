"""State of the usefulness judge (`core/judge`, #125): counters per item, the user's labels and
the muted items. The vault is never changed: a muted item keeps its line and stays searchable."""

import contextlib
import json
import os
import secrets
import time
from collections.abc import Collection, Iterable
from typing import Any, NamedTuple

from juno import config
from juno.adapters import firesio, fs, store, topicsio, usageio
from juno.adapters.vaultview import DiskVault
from juno.core import judge, linekey, sessionkey, topics, vaultfmt

STATE_FILE = "judge.json"
LABELS_FILE = "judge-labels.json"
MUTES_FILE = "judge-mutes.json"
LOCK_FILE = "judge.lock"
LOCK_SECONDS = 5.0
GONE_DAYS = 180
Entry = dict[str, Any]


class Fire(NamedTuple):
    first: float
    last: float
    trigger: str  # the last one
    lines: set[str]  # keys (`firesio.LINE_KEY`) of the knowledge lines the session was shown


def load(cfg: config.Config, name: str, key: str) -> dict[str, Entry]:
    """The dict-valued rows under `key`; empty for a missing or broken file."""
    rows = store.read_json_dict(os.path.join(cfg.state, name)).get(key)
    return {k: v for k, v in rows.items() if isinstance(v, dict)} if isinstance(rows, dict) else {}


def save(cfg: config.Config, name: str, doc: dict[str, Any]) -> None:
    text = json.dumps({"v": 1, **doc}, ensure_ascii=False, sort_keys=True) + "\n"
    fs.ensure_private_dir(cfg.state)
    fs.atomic_write(os.path.join(cfg.state, name), text.encode("utf-8"), 0o600)


def locked(cfg: config.Config) -> contextlib.AbstractContextManager[None]:
    fs.ensure_private_dir(cfg.state)
    return fs.locked(os.path.join(cfg.state, LOCK_FILE), LOCK_SECONDS)


def counters(cfg: config.Config) -> dict[str, Entry]:
    found = load(cfg, STATE_FILE, "items")
    whole = (*judge.VERDICTS, "shown")
    return {
        name: entry
        for name, entry in found.items()
        if isinstance(entry.get("sids"), dict)
        and all(isinstance(entry.get(k), int) for k in whole)
        and isinstance(entry.get("sha"), str)
    }


def items(cfg: config.Config, names: Collection[str]) -> dict[str, judge.Item]:
    """The named items as the vault has them now; one that is gone or hidden is left out."""
    view = DiskVault(cfg)
    found: dict[str, judge.Item] = {}
    for entry in topicsio.index(cfg):
        name, rel = str(entry[0]), str(entry[1])
        if name not in names or name in found:
            continue
        body = "" if len(entry) > 3 else view.read(rel)
        if view.hidden(rel, body or None):
            continue
        text = judge.headline(entry, body)
        found[name] = judge.Item(name, rel, text, judge.fingerprint(entry, body))
    return found


def block_lines(cfg: config.Config, rel: str, keys: Collection[str]) -> tuple[str, list[str]]:
    """The title of a knowledge file and those of its lines that a block showed."""
    fields, body = vaultfmt.parse_frontmatter(DiskVault(cfg).read(rel))
    lines = [x.strip() for x in body.splitlines()]
    title = str(fields.get("title") or "").strip() or rel.rsplit("/", 1)[-1][:-3]
    return title, [x for x in lines if x and linekey.key(x)[: firesio.LINE_KEY] in keys]


def lines_of(cfg: config.Config, item: judge.Item, sid: str = "") -> list[str]:
    """The vault lines a judgement of this session speaks about: a pitfall's own; of a knowledge
    file the lines its block showed and the judge could read, none when its `summary:` stood in
    for them; none for a rule topic, which is never doubted."""
    if item.name.startswith(topics.PITFALL_PREFIX):
        preset = cfg.get_str("language", "preset")
        return [
            f"- {f['text']}"
            for f in topics.pitfall_lines(DiskVault(cfg).read(item.rel), preset)
            if topics.pitfall_name(f["text"], preset) == item.name
        ]
    fire = fired(cfg, sid).get(item.name) if sid else None
    if fire is None or not item.name.startswith(topics.KNOWLEDGE_PREFIX):
        return []
    read = judge.shown_text(*block_lines(cfg, item.rel, fire.lines))[1]
    return [x for x in read if x.startswith("- ")]


def fired(cfg: config.Config, sid: str) -> dict[str, Fire]:
    """The judged kinds the main session was shown. A subagent's items are left out: the digest
    the judge reads has only the main chain."""
    found: dict[str, Fire] = {}
    for row in firesio.rows(cfg):
        name, t = row["name"], float(row["t"])
        if row.get("agent") != "main" or not name.startswith(judge.JUDGED):
            continue
        if sessionkey.key(row.get("sid")) != sid:
            continue
        old = found.get(name) or Fire(t, t, "", set())
        keys = row.get("lines")
        lines = old.lines | {str(k) for k in keys} if isinstance(keys, list) else old.lines
        found[name] = Fire(old.first, t, str(row.get("trigger") or ""), lines)
    return found


def shown(cfg: config.Config, sid: str) -> list[judge.Item]:
    """The items this session was shown and still has as shown (a file changed since is not
    judged on its new text), least judged first, then in the order they were shown. The text of a
    knowledge file is what its block showed, not its first lines."""
    fires = fired(cfg, sid)
    if not fires:
        return []
    view = DiskVault(cfg)
    state = counters(cfg)
    found = [
        with_shown(cfg, item, fires[name].lines)
        for name, item in items(cfg, fires).items()
        if name.startswith(topics.PITFALL_PREFIX) or view.mtime(item.rel) <= fires[name].last
    ]
    return sorted(
        found, key=lambda i: (judge.judged(state.get(i.name, {})), fires[i.name].first, i.name)
    )


def with_shown(cfg: config.Config, item: judge.Item, keys: Collection[str]) -> judge.Item:
    if not item.name.startswith(topics.KNOWLEDGE_PREFIX):
        return item
    title, lines = block_lines(cfg, item.rel, keys)
    summary = str(vaultfmt.parse_frontmatter(DiskVault(cfg).read(item.rel))[0].get("summary") or "")
    lines = lines or [x for x in (summary.strip(),) if x]
    return item._replace(text=judge.shown_text(title, lines)[0]) if lines else item


def uncounted(cfg: config.Config, sid: str) -> list[judge.Item]:
    """The shown items no earlier run of this session has seen: an earlier segment's items are not
    judged by a digest that no longer covers them."""
    state, sid8 = counters(cfg), sessionkey.seg8(sid)
    out: list[judge.Item] = []
    for item in shown(cfg, sid):
        entry = state.get(item.name)
        if entry is None or entry["sha"] != item.sha or sid8 not in entry["sids"]:
            out.append(item)
    return out


def record(
    cfg: config.Config,
    sid: str,
    seen: Iterable[judge.Item],
    answers: dict[str, str],
    now: float,
    asked: Collection[str] | None = None,
) -> dict[str, int]:
    """Count this session for every item the judge was asked about (`asked`: their names; None is
    all of `seen`) and store the judgements (`answers`: item name -> verdict)."""
    sid8 = sessionkey.seg8(sid)
    triggers = fired(cfg, sid)
    done = dict.fromkeys(judge.VERDICTS, 0)
    rows: list[Entry] = []
    with locked(cfg):
        state = counters(cfg)
        for item in seen:
            entry = state.get(item.name)
            if entry is None or entry["sha"] != item.sha:
                entry = state[item.name] = judge.fresh(item.sha, item.rel)
            verdict = answers.get(item.name, "")
            listed = asked is None or item.name in asked
            if not judge.note(entry, sid8, verdict, now, listed):
                continue
            done[verdict] += 1
            if verdict == judge.CONTRADICTED:
                entry["flagged"] = now
            rows.append(
                {"rel": item.rel, "verdict": verdict, "item": item.name, "sha": item.sha}
                | {"trigger": triggers[item.name].trigger[:120] if item.name in triggers else ""}
            )
        save(cfg, STATE_FILE, {"items": state})
    usageio.append_judgements(cfg.state, sid, rows)
    return done


def contradicted_files(cfg: config.Config) -> set[str]:
    """Knowledge files with a line a session contradicted, for the stale fixer's list. An edit
    or a finished check (`checked`) takes a file off it."""
    return {i.rel for i, _ in flagged(cfg) if i.name.startswith(topics.KNOWLEDGE_PREFIX)}


def flagged(cfg: config.Config) -> list[tuple[judge.Item, float]]:
    """The pitfalls and knowledge files a session contradicted and that say the same since, each
    with the time. The weekly run forgets one after FLAG_DAYS."""
    state = counters(cfg)
    names = [n for n, e in state.items() if e.get("flagged") and judge.mutable(n)]
    now = items(cfg, names) if names else {}
    return [
        (i, float(state[n]["flagged"])) for n, i in sorted(now.items()) if i.sha == state[n]["sha"]
    ]


def checked(cfg: config.Config, rel: str) -> None:
    with locked(cfg):
        state = counters(cfg)
        hit = [e for e in state.values() if e.get("rel") == rel and e.pop("flagged", None)]
        if hit:
            save(cfg, STATE_FILE, {"items": state})


def labels(cfg: config.Config) -> dict[str, Entry]:
    return load(cfg, LABELS_FILE, "labels")


def add_labels(cfg: config.Config, new: dict[str, Entry]) -> dict[str, Entry]:
    with locked(cfg):
        found = {**labels(cfg), **new}
        save(cfg, LABELS_FILE, {"labels": found})
    return found


def muting(cfg: config.Config) -> bool:
    """The switches; the measured precision is the third condition (`judge.trusted`)."""
    return cfg.get_bool("judge", "mute") and cfg.get_bool("autonomy", "auto")


def muted(cfg: config.Config) -> dict[str, Entry]:
    return load(cfg, MUTES_FILE, "muted") if muting(cfg) else {}


def is_muted(row: Entry | None, entry: topics.Entry, body: str) -> bool:
    return (
        row is not None
        and judge.mutable(str(entry[0]))
        and row.get("sha") == judge.fingerprint(entry, body)
    )


def due(cfg: config.Config) -> dict[str, tuple[judge.Item, Entry, str]]:
    """Every item over a limit now: name -> (item, counters, reason). Rule topics are included:
    the caller proposes narrower triggers for them."""
    state = counters(cfg)
    over = {n: r for n, e in state.items() if (r := judge.mute_reason(e))}
    kept = load(cfg, MUTES_FILE, "kept")
    return {
        name: (item, state[name], over[name])
        for name, item in sorted(items(cfg, over).items())
        if item.sha == state[name]["sha"] and kept.get(name, {}).get("sha") != item.sha
    }


def weekly(cfg: config.Config, now: float | None = None) -> str:
    """The weekly mute pass: mutes what is over a limit when muting is on and the judge is
    trusted, else gives back what an earlier pass muted. The run id when it muted something."""
    now = time.time() if now is None else now
    drop_gone(cfg, now)
    if not muting(cfg):
        return ""
    with locked(cfg):
        rows = load(cfg, MUTES_FILE, "muted")
        kept = load(cfg, MUTES_FILE, "kept")
        if not judge.trusted(labels(cfg)):
            if rows:
                save(cfg, MUTES_FILE, {"muted": {}, "kept": kept})
            return ""
        current = items(cfg, rows)
        live = {n: r for n, r in rows.items() if n in current and current[n].sha == r.get("sha")}
        run = judge.RUN_PREFIX + secrets.token_hex(4)
        new = {
            name: {
                "run": run, "t": now, "sha": item.sha, "rel": item.rel, "reason": reason,
                "text": item.text[: judge.ITEM_CHARS],
                **{k: entry[k] for k in ("shown", *judge.VERDICTS)},
            }
            for name, (item, entry, reason) in due(cfg).items()
            if judge.mutable(name) and name not in live
        }  # fmt: skip
        if new or live != rows:
            save(cfg, MUTES_FILE, {"muted": {**live, **new}, "kept": kept})
    return run if new else ""


def drop_gone(cfg: config.Config, now: float) -> None:
    """Forget the counters of items that left the vault and were not shown for half a year, and
    contradictions nobody acted on for FLAG_DAYS."""
    with locked(cfg):
        state = counters(cfg)
        cutoff = now - GONE_DAYS * 86400
        old = [n for n, e in state.items() if float(e.get("t") or 0) < cutoff]
        gone = set(old) - set(items(cfg, old)) if old else set()
        stale = [
            e for e in state.values() if (e.get("flagged") or now) < now - judge.FLAG_DAYS * 86400
        ]
        for entry in stale:
            del entry["flagged"]
        if gone or stale:
            save(cfg, STATE_FILE, {"items": {n: e for n, e in state.items() if n not in gone}})


def restore(cfg: config.Config, run: str) -> int:
    """`juno undo --run mute-…`: show the run's items again. They stay shown until their text
    changes: the user has decided."""
    with locked(cfg):
        rows = load(cfg, MUTES_FILE, "muted")
        back = {n: r for n, r in rows.items() if r.get("run") == run}
        if back:
            kept = load(cfg, MUTES_FILE, "kept") | {n: {"sha": r["sha"]} for n, r in back.items()}
            rest = {n: r for n, r in rows.items() if n not in back}
            save(cfg, MUTES_FILE, {"muted": rest, "kept": kept})
    return len(back)
