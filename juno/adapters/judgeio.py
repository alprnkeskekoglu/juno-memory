"""State of the usefulness judge (`core/judge`, #125): counters per item, the user's labels and
the muted items. The vault is never changed: a muted item keeps its line and stays searchable."""

import contextlib
import json
import os
import secrets
import time
from collections.abc import Collection, Iterable
from typing import Any

from juno import config
from juno.adapters import firesio, fs, store, topicsio, usageio
from juno.adapters.vaultview import DiskVault
from juno.core import judge, knowblock, sessionkey, topics

STATE_FILE = "judge.json"
LABELS_FILE = "judge-labels.json"
MUTES_FILE = "judge-mutes.json"
LOCK_FILE = "judge.lock"
LOCK_SECONDS = 5.0
GONE_DAYS = 180
Entry = dict[str, Any]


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


def lines_of(cfg: config.Config, item: judge.Item) -> list[str]:
    """The vault lines an item shows: a pitfall's own, the lines of a knowledge file's block; none
    for a rule topic, which is never doubted."""
    body = DiskVault(cfg).read(item.rel)
    if item.name.startswith(topics.PITFALL_PREFIX):
        preset = cfg.get_str("language", "preset")
        return [
            f"- {f['text']}"
            for f in topics.pitfall_lines(body, preset)
            if topics.pitfall_name(f["text"], preset) == item.name
        ]
    if not item.name.startswith(topics.KNOWLEDGE_PREFIX):
        return []
    return [x for x in body.splitlines() if x.startswith("- ")][: knowblock.SUMMARY_LINES]


def fired(cfg: config.Config, sid: str) -> dict[str, tuple[float, float, str]]:
    """The judged kinds the main session was shown: name -> (first, last time, last trigger). A
    subagent's items are left out: the digest the judge reads has only the main chain."""
    found: dict[str, tuple[float, float, str]] = {}
    for row in firesio.rows(cfg):
        name = row["name"]
        if row.get("agent") != "main" or not name.startswith(judge.JUDGED):
            continue
        if sessionkey.key(row.get("sid")) != sid:
            continue
        first = found[name][0] if name in found else float(row["t"])
        found[name] = (first, float(row["t"]), str(row.get("trigger") or ""))
    return found


def shown(cfg: config.Config, sid: str) -> list[judge.Item]:
    """The items this session was shown and still has as shown (a file changed since is not
    judged on its new text), least judged first, then in the order they were shown."""
    fires = fired(cfg, sid)
    if not fires:
        return []
    view = DiskVault(cfg)
    state = counters(cfg)
    found = [
        item
        for name, item in items(cfg, fires).items()
        if name.startswith(topics.PITFALL_PREFIX) or view.mtime(item.rel) <= fires[name][1]
    ]
    return sorted(
        found, key=lambda i: (judge.judged(state.get(i.name, {})), fires[i.name][0], i.name)
    )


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
    cfg: config.Config, sid: str, seen: Iterable[judge.Item], answers: dict[str, str], now: float
) -> dict[str, int]:
    """Count this session for every item it was shown and store the judgements (`answers`: item
    name -> verdict)."""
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
            if not judge.note(entry, sid8, verdict, now):
                continue
            done[verdict] += 1
            if verdict == judge.CONTRADICTED:
                entry["flagged"] = now
            rows.append(
                {"rel": item.rel, "verdict": verdict, "item": item.name, "sha": item.sha}
                | {"trigger": triggers[item.name][2][:120] if item.name in triggers else ""}
            )
        save(cfg, STATE_FILE, {"items": state})
    usageio.append_judgements(cfg.state, sid, rows)
    return done


def contradicted_files(cfg: config.Config) -> set[str]:
    """Knowledge files with a line a session contradicted, for the stale fixer's list. An edit
    or a finished check (`checked`) takes a file off it."""
    flagged = {n: e for n, e in counters(cfg).items() if e.get("flagged")}
    knowledge = [n for n in flagged if n.startswith(topics.KNOWLEDGE_PREFIX)]
    now = items(cfg, knowledge) if knowledge else {}
    return {i.rel for n, i in now.items() if i.sha == flagged[n]["sha"]}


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
    """Forget the counters of items that left the vault and were not shown for half a year."""
    with locked(cfg):
        state = counters(cfg)
        cutoff = now - GONE_DAYS * 86400
        old = [n for n, e in state.items() if float(e.get("t") or 0) < cutoff]
        gone = set(old) - set(items(cfg, old)) if old else set()
        if gone:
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
