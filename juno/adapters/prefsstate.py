"""State of the learned preferences (spec 12.15): `<state>/prefs.json`, the one place that knows
whether a preference was verified, shown, held or promoted. The vault line changes only at
promotion, so a learn run can always be undone. Callers hold vault.lock."""

import os
import time
from typing import Any

from juno import config
from juno.adapters import fs, queues, store
from juno.core import extract, prefs, rulepolicy, topics, vaultfmt

VERSION = 1
Entry = dict[str, Any]
State = dict[str, Any]


def path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, prefs.STATE_FILE)


def load(cfg: config.Config) -> State:
    raw = store.read_json_dict(path(cfg))
    entries = raw.get("prefs")
    removed = raw.get("removed")
    return {
        "v": VERSION,
        "prefs": {k: v for k, v in (entries or {}).items() if isinstance(v, dict)}
        if isinstance(entries, dict)
        else {},
        "removed": {k: v for k, v in (removed or {}).items() if isinstance(v, dict)}
        if isinstance(removed, dict)
        else {},
    }


def save(cfg: config.Config, state: State) -> None:
    import json

    text = json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    fs.atomic_write(path(cfg), text.encode("utf-8"), 0o600)


def read_lines(cfg: config.Config) -> list[prefs.Pref]:
    target = store.vault_file(cfg, *prefs.REL.split("/"))
    return prefs.parse(store.read_text(target)) if target else []


def preset(cfg: config.Config) -> str:
    return cfg.get_str("language", "preset")


def qkey(quote: str, cfg: config.Config) -> str:
    return extract.quote_key(quote, preset(cfg))


def sync(cfg: config.Config, state: State, lines: list[prefs.Pref], now: float) -> bool:
    """Lines that are gone (undone, forgotten) leave a tombstone keyed by their quote; old
    tombstones are dropped. True when the state changed."""
    here = {p.id for p in lines}
    changed = False
    for cid in [c for c in state["prefs"] if c not in here]:
        entry = state["prefs"].pop(cid)
        key = str(entry.get("quote_key") or "")
        if key:
            state["removed"][key] = {"id": cid, "t": now}
        changed = True
    cutoff = now - prefs.TOMBSTONE_DAYS * prefs.DAY
    for key in [k for k, v in state["removed"].items() if prefs.number(v.get("t")) < cutoff]:
        del state["removed"][key]
        changed = True
    return changed


def rule_files(cfg: config.Config) -> list[str]:
    names: list[str] = []
    for sub in ("", f"{topics.REPO_DIR}/", f"{topics.TOPIC_DIR}/"):
        directory = os.path.join(cfg.vault, "rules", sub.rstrip("/"))
        if os.path.isdir(directory):
            names += [
                "rules/" + sub + n for n in sorted(os.listdir(directory)) if n.endswith(".md")
            ]
    return names


def rule_entries(cfg: config.Config) -> list[vaultfmt.RuleEntry]:
    found: list[vaultfmt.RuleEntry] = []
    for rel in rule_files(cfg):
        target = store.vault_file(cfg, *rel.split("/"))
        if target:
            found += vaultfmt.rule_entries(store.read_text(target))
    return found


def known_keys(cfg: config.Config, lines: list[prefs.Pref]) -> tuple[set[str], set[str]]:
    """Folded rule texts and quote keys of every rule and preference line."""
    p = preset(cfg)
    texts = [e.text or "" for e in rule_entries(cfg)] + [x.rule for x in lines]
    quotes = [e.quote or "" for e in rule_entries(cfg)] + [x.quote for x in lines]
    return extract.known_rule_keys(texts, quotes, p)


def rule_sides(cfg: config.Config, learned_t: float, own: str) -> list[tuple[str, prefs.Side]]:
    """Later items that could argue with a preference: rule candidates of any status queued
    after it was learned, and rule lines dated after the learn day. (id, side) pairs."""
    found: list[tuple[str, prefs.Side]] = []
    for item in queues.read(cfg, queues.RULES):
        scope = str(item.get("scope") or "")
        if item.get("id") == own or not item.get("quote") or not item.get("rule"):
            continue
        if scope != "global" and not scope.startswith("repo:"):
            continue
        if prefs.number(item.get("t")) > learned_t:
            found.append(
                (str(item["id"]), prefs.Side(scope, str(item["rule"]), str(item["quote"])))
            )
    day = time.strftime("%Y-%m-%d", time.localtime(learned_t))
    for rel in rule_files(cfg):
        scope = rulepolicy.scope_of_path(rel) or ""
        target = store.vault_file(cfg, *rel.split("/"))
        if not target or (scope != "global" and not scope.startswith("repo:")):
            continue
        for entry in vaultfmt.rule_entries(store.read_text(target)):
            if entry.date and entry.date > day and entry.text:
                found.append(
                    (f"rule{entry.number}", prefs.Side(scope, entry.text, entry.quote or ""))
                )
    return found
