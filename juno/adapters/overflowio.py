"""Gotchas overflow (#85): queue and apply the move of the Gotchas lines a repo pack cuts.

`propose` runs in the session-end run (adapters/learnio.py) and the weekly report run
(cmd/report.py): for each visible profile whose `## Gotchas` is over `[caps] pack_chars` it queues
one pending `overflow` item of the rule queue (core/overflow.py plans it). `apply` makes the move
through the write gate: the profile write first, then one `move-knowledge` write per file and one
`move-archive` write for the lines knowledge already held, each linked to it, so `juno undo <id>`
(or `juno undo --run <id>` for an automatic one) restores all. Callers hold the vault lock. No
model call."""

import re
import time
from typing import Any

from juno import config
from juno.adapters import forgotten, gate, knowledgetriggers, overflowtarget, queues
from juno.adapters.vaultview import CountingVault, DiskVault
from juno.core import (
    candidates,
    overflow,
    overflowkeys,
    triggerprop,
    vaultfmt,
)
from juno.core.errors import CONFLICT, MISSING, Refused
from juno.core.ledger import Segment
from juno.core.overflowgroup import HAND
from juno.core.packs import Caps

PROFILE_RE = re.compile(r"^projects/([A-Za-z0-9][A-Za-z0-9._-]{0,79})\.md$")
NO_TRIGGER = (
    "no specific trigger in the line: a file, path, flag, command or identifier (its words are "
    "generic or common in the vault)"
)


def vetter(cfg: config.Config) -> overflow.Vet:
    """The specific names in one Gotchas line (core/overflowkeys.py), vetted like `knowledge
    move`; a line that only has common words gets none."""
    preset = cfg.get_str("language", "preset")
    words: triggerprop.Vocab | None = None

    def vet(line: str) -> tuple[list[str], str]:
        nonlocal words
        if words is None:
            words = knowledgetriggers.vocab(cfg)
        found = overflowkeys.line_triggers(line, preset, words)
        if not found:
            return [], NO_TRIGGER
        try:
            return overflowtarget.vetted(cfg, found), ""
        except Refused as error:
            return [], f"its triggers fail the trigger check: {error}"

    return vet


def over_budget(view: DiskVault, caps: Caps) -> dict[str, str]:
    """repo -> profile rel of every visible profile whose Gotchas is over the pack budget."""
    found: dict[str, str] = {}
    for name in view.names("projects"):
        rel = f"projects/{name}"
        match = PROFILE_RE.match(rel)
        if not match:
            continue
        text = view.readable(rel)
        if text is None or view.hidden(rel, text):
            continue
        if len(vaultfmt.section(text, overflow.SECTION)) > caps.pack_chars:
            found[match.group(1)] = rel
    return found


def item_of(found: overflow.Plan, source: str, now: float) -> candidates.Item:
    moved = [f"{g.file} {line}" for g in found.groups for line in g.lines]
    moved += [line for line, _ in found.drops]
    item: candidates.Item = {
        "id": candidates.overflow_id(found.profile, moved),
        "v": overflow.VERSION,
        "kind": candidates.OVERFLOW_KIND,
        "file": found.profile,
        "scope": found.profile,
        "section": overflow.SECTION,
        "size": found.size,
        "groups": [
            {
                "file": g.file,
                "topic": g.topic,
                "triggers": g.triggers,
                "lines": g.lines,
                "into": g.into,
            }
            for g in found.groups
        ],
        "drops": [{"line": line, "in": rel} for line, rel in found.drops],
        "kept": [{"line": line, "reason": reason} for line, reason in found.kept],
        "source": source,
        "t": now,
        "status": "pending",
    }
    item["rule"] = overflow.summary(item)
    return item


def plans(
    cfg: config.Config, source: str, now: float, only: str | None = None
) -> tuple[list[candidates.Item], set[str]]:
    """The moves of every over-budget profile (or of repo `only`), and those profiles. Reads."""
    view = CountingVault(cfg)  # one unreadable file does not stop the plans
    caps = Caps.from_config(cfg)
    over = over_budget(view, caps)
    vet = vetter(cfg)
    preset = cfg.get_str("language", "preset")
    items: list[candidates.Item] = []
    for repo in sorted(over):
        if only is not None and repo != only:
            continue
        known = overflowtarget.known_files(view, repo, preset)
        found = overflow.plan(view, caps, repo, vet, view.exists, known, preset)
        if found is not None:
            items.append(item_of(found, source, now))
    return items, set(over.values())


def propose(cfg: config.Config, source: str, now: float | None = None) -> int:
    """Queue one pending move per over-budget profile; return how many were queued."""
    now = time.time() if now is None else now
    items, over = plans(cfg, source, now)
    return queue(cfg, items, over, now)


def queue(cfg: config.Config, items: list[candidates.Item], over: set[str], now: float) -> int:
    """Queue the planned moves in place of the pending ones that no longer apply."""
    if not items and not any(candidates.is_overflow(i) for i in queues.pending(cfg, queues.RULES)):
        return 0

    def change(queue: list[candidates.Item]) -> int:
        queue[:] = candidates.prune(queue, now)
        candidates.stale_overflow(queue, over, now)
        for item in candidates.pending(queue):
            if candidates.is_overflow(item) and not applicable(cfg, item):
                item.update(status="gone", decided_t=now)
        return sum(candidates.add_overflow(queue, item) == "queued" for item in items)

    queued: int = queues.update(cfg, queues.RULES, change)
    return queued


def applicable(cfg: config.Config, item: candidates.Item) -> bool:
    """Whether accepting a pending move would work now, by the checks `apply` makes: an edited
    line, a file made since or a trigger grown loud would refuse it forever, so the next run
    replaces it. A plan from before the lines were grouped by subject (#117) is replaced too."""
    rel = str(item.get("file") or "")
    match = PROFILE_RE.match(rel)
    if not match or item.get("v") != overflow.VERSION:
        return False
    try:
        text = gate.read(cfg, rel)
        found = overflowtarget.groups_of(item, match.group(1))
        overflowtarget.bodies(cfg, match.group(1), text, found, "plan")
        overflowtarget.check_drops(cfg, item)
    except Refused, OSError:
        return False
    return not overflow.without_lines(text, overflowtarget.lines_of(item, found))[1]


def apply(
    cfg: config.Config,
    seg: Segment,
    item: candidates.Item,
    evidence: str,
    extra: dict[str, Any] | None = None,
    engine: bool = False,
) -> tuple[gate.Result, list[str]]:
    """Move the item's lines; every check runs before the first write, so a refusal writes
    nothing. Returns the profile write and the knowledge files written. An automatic move
    (`engine`) leaves the groups that go into a file the user made: `item` then holds only
    those, still to be accepted."""
    rel = str(item.get("file") or "")
    match = PROFILE_RE.match(rel)
    if not match:
        raise Refused(f"candidate {item['id']} names no profile", MISSING)
    if engine and item.get("v") != overflow.VERSION:
        raise Refused(
            f"candidate {item['id']} is an older plan; the next run replaces it", CONFLICT
        )
    repo = match.group(1)
    text = gate.read(cfg, rel)
    if not text or DiskVault(cfg).hidden(rel, text):
        raise Refused(f"{rel} is gone or hidden; reject candidate {item['id']}", MISSING)
    found = overflowtarget.groups_of(item, repo)
    if engine:
        found = [g for g in found if g.into != HAND]
    drops = overflow.drops_in(item)
    if not found and not drops:
        raise Refused(f"candidate {item['id']} only adds to files the user made", CONFLICT)
    overflowtarget.check_drops(cfg, item)
    new, missing = overflow.without_lines(text, overflowtarget.lines_of(item, found))
    if missing:
        raise Refused(
            f"{len(missing)} lines of candidate {item['id']} are no longer under ## Gotchas of "
            f"{rel}; reject it and wait for a new proposal",
            CONFLICT,
        )
    made = overflowtarget.bodies(cfg, repo, text, found, evidence)
    extra = dict(extra or {})
    res = gate.commit(
        cfg,
        seg,
        "move",
        rel,
        new,
        evidence,
        extra=extra,
        engine=engine,
        run_cap=not engine,
        refresh=not engine,
    )
    for file, body in made:
        gate.commit(
            cfg,
            seg,
            "move-knowledge",
            file,
            body,
            evidence,
            extra={**extra, "link": res.id},
            engine=engine,
            run_cap=False,
            refresh=not engine,
        )
    if drops:
        day = time.strftime("%Y-%m-%d")
        kept = [
            f"{line} · repeated in {file or 'a line moved with it'} {day} · from {rel} · {res.id}"
            for line, file in drops
        ]
        forgotten.keep(
            cfg, seg, "move-archive", kept, evidence, res.id, extra, engine, refresh=not engine
        )
    if engine:
        item["groups"] = [g for g in overflow.groups_in(item) if g.get("into") == HAND]
        item["drops"] = []
        item["rule"] = overflow.summary(item)
    return res, [file for file, _ in made]


def accept(cfg: config.Config, seg: Segment, item: candidates.Item) -> str:
    """`juno rule accept` of a move: the id was chosen by the user (`write.require_chosen`), so
    the writes cite the prompt that chose it. The caller holds the vault lock."""
    cid = str(item["id"])
    preset = cfg.get_str("language", "preset")
    sources = seg.quote_sources()
    pid = next((p for p, text in sources if candidates.chosen([(p, text)], cid, preset)), "")
    res, files = apply(cfg, seg, item, f"user {pid}", {"candidate": cid})
    moved = sum(len(g.get("lines") or []) for g in overflow.groups_in(item))
    drops = len(overflow.drops_in(item))
    said = f"; {drops} repeated lines went to the archive" if drops else ""
    return (
        f"Juno: overflow candidate {cid}: {moved} Gotchas lines moved from {res.rel} to "
        f"{len(files)} knowledge files ({', '.join(files)}){said} (write {res.id}; "
        f"`juno undo {res.id}` restores them)"
    )
