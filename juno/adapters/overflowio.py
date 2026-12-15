"""Gotchas overflow (#85): queue and apply the move of the Gotchas lines a repo pack cuts.

`propose` runs in the session-end run (adapters/learnio.py) and the weekly report run
(cmd/report.py): for each visible profile whose `## Gotchas` is over `[caps] pack_chars` it queues
one pending `overflow` item of the rule queue (core/overflow.py plans it). `apply` makes the move
through the write gate: the profile write first, then one `move-knowledge` write per file linked
to it, so `juno undo <id>` (or `juno undo --run <id>` for an automatic one) restores both. Callers
hold the vault lock. No model call."""

import re
import time
from typing import Any

from juno import config
from juno.adapters import gate, knowledgetriggers, queues, triggervet
from juno.adapters.vaultview import DiskVault
from juno.core import (
    candidates,
    overflow,
    rulepolicy,
    topics,
    triggerprop,
    vaultfmt,
    writegate,
)
from juno.core.errors import CONFLICT, FORMAT, MISSING, Refused
from juno.core.ledger import Segment
from juno.core.packs import Caps

PROFILE_RE = re.compile(r"^projects/([A-Za-z0-9][A-Za-z0-9._-]{0,79})\.md$")
NO_TRIGGER = "no specific trigger in the line (its words are generic or common in the vault)"


def vetter(cfg: config.Config) -> overflow.Vet:
    """Triggers for one Gotchas line, from its own text, vetted like `knowledge move`."""
    preset = cfg.get_str("language", "preset")
    words: triggerprop.Vocab | None = None

    def vet(line: str) -> tuple[list[str], str]:
        nonlocal words
        if words is None:
            words = knowledgetriggers.vocab(cfg)
        proposed = triggerprop.propose("", overflow.line_text(line), preset, words)
        proposed = [t for t in proposed if any(c.isalpha() for c in t)]  # "38-52" is a range
        if not proposed:
            return [], NO_TRIGGER
        try:
            return vetted(cfg, proposed), ""
        except Refused as error:
            return [], f"its triggers fail the trigger check: {error}"

    return vet


def vetted(cfg: config.Config, triggers: list[str]) -> list[str]:
    found = rulepolicy.clean_triggers(",".join(triggers), cfg.get_str("language", "preset"))
    return triggervet.vet(cfg, found).kept[: topics.MAX_TRIGGERS]


def over_budget(view: DiskVault, caps: Caps) -> dict[str, str]:
    """repo -> profile rel of every visible profile whose Gotchas is over the pack budget."""
    found: dict[str, str] = {}
    for name in view.names("projects"):
        rel = f"projects/{name}"
        match = PROFILE_RE.match(rel)
        if not match:
            continue
        text = view.read(rel)
        if view.hidden(rel, text):
            continue
        if len(vaultfmt.section(text, overflow.SECTION)) > caps.pack_chars:
            found[match.group(1)] = rel
    return found


def item_of(found: overflow.Plan, source: str, now: float) -> candidates.Item:
    moved = [line for g in found.groups for line in g.lines]
    item: candidates.Item = {
        "id": candidates.overflow_id(found.profile, moved),
        "kind": candidates.OVERFLOW_KIND,
        "file": found.profile,
        "scope": found.profile,
        "section": overflow.SECTION,
        "size": found.size,
        "groups": [
            {"file": g.file, "topic": g.topic, "triggers": g.triggers, "lines": g.lines}
            for g in found.groups
        ],
        "kept": [{"line": line, "reason": reason} for line, reason in found.kept],
        "source": source,
        "t": now,
        "status": "pending",
    }
    item["rule"] = overflow.summary(item)
    return item


def plans(cfg: config.Config, source: str, now: float) -> tuple[list[candidates.Item], set[str]]:
    view = DiskVault(cfg)
    caps = Caps.from_config(cfg)
    over = over_budget(view, caps)
    vet = vetter(cfg)
    items: list[candidates.Item] = []
    for repo in sorted(over):
        found = overflow.plan(view, caps, repo, vet, view.exists)
        if found is not None:
            items.append(item_of(found, source, now))
    return items, set(over.values())


def propose(cfg: config.Config, source: str, now: float | None = None) -> int:
    """Queue one pending move per over-budget profile; return how many were queued."""
    now = time.time() if now is None else now
    items, over = plans(cfg, source, now)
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
    """Every line of a pending move is still under ## Gotchas and no target file exists: an
    edited line or a file made since would refuse it forever, so the next run replaces it."""
    rel = str(item.get("file") or "")
    match = PROFILE_RE.match(rel)
    if not match:
        return False
    try:
        text = gate.read(cfg, rel)
        found = groups_of(item, match.group(1))
    except Refused:
        return False
    lines = [x for g in found for x in g.lines]
    return not overflow.without_lines(text, lines)[1] and not any(
        gate.read(cfg, g.file) for g in found
    )


def groups_of(item: candidates.Item, repo: str) -> list[overflow.Group]:
    found: list[overflow.Group] = []
    for raw in item.get("groups") or []:
        if not isinstance(raw, dict):
            raise Refused(f"candidate {item['id']} has a malformed group", FORMAT)
        rel, topic = str(raw.get("file") or ""), str(raw.get("topic") or "")
        lines = [x for x in raw.get("lines") or [] if isinstance(x, str) and x.startswith("- ")]
        triggers = [t for t in raw.get("triggers") or [] if isinstance(t, str)]
        if (
            rel != f"knowledge/{repo}-{topic}.md"
            or not topics.KNOWLEDGE_RE.match(rel[len("knowledge/") :])
            or not 0 < len(lines) <= overflow.PER_FILE
            or not triggers
        ):
            raise Refused(f"candidate {item['id']} names an invalid move to {rel}", FORMAT)
        found.append(overflow.Group(rel, topic, triggers, lines))
    if not found:
        raise Refused(f"candidate {item['id']} moves no lines", MISSING)
    return found


def bodies(
    cfg: config.Config, repo: str, profile: str, found: list[overflow.Group], src: str
) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    today = time.strftime("%Y-%m-%d")
    for g in found:
        if gate.read(cfg, g.file):
            raise Refused(f"{g.file} exists now; reject this move and wait for a new one", CONFLICT)
        valid_from, verified, sources = overflow.moved_provenance(
            profile.split("\n"), g.lines, src, today
        )
        head = writegate.frontmatter(
            {
                "title": f"{repo} {g.topic}",
                "topic": f"{repo}-{g.topic}",
                "repos": f"[{repo}]",
                "sources": f"[{', '.join(sources)}]",
                "valid_from": valid_from,
                "verified": verified,
            }
        )
        body = f"{head}\n# {repo}-{g.topic}\n\n" + "\n".join(g.lines) + "\n"
        body = knowledgetriggers.with_triggers(body, vetted(cfg, g.triggers))
        gate.model_safe(gate.exact_links(cfg, g.file, body), "", g.file)  # refuse before writing
        out.append((g.file, body))
    return out


def apply(
    cfg: config.Config,
    seg: Segment,
    item: candidates.Item,
    evidence: str,
    extra: dict[str, Any] | None = None,
    engine: bool = False,
) -> tuple[gate.Result, list[str]]:
    """Move the item's lines; every check runs before the first write, so a refusal writes
    nothing. Returns the profile write and the knowledge files made."""
    rel = str(item.get("file") or "")
    match = PROFILE_RE.match(rel)
    if not match:
        raise Refused(f"candidate {item['id']} names no profile", MISSING)
    repo = match.group(1)
    text = gate.read(cfg, rel)
    if not text or DiskVault(cfg).hidden(rel, text):
        raise Refused(f"{rel} is gone or hidden; reject candidate {item['id']}", MISSING)
    found = groups_of(item, repo)
    new, missing = overflow.without_lines(text, [x for g in found for x in g.lines])
    if missing:
        raise Refused(
            f"{len(missing)} lines of candidate {item['id']} are no longer under ## Gotchas of "
            f"{rel}; reject it and wait for a new proposal",
            CONFLICT,
        )
    made = bodies(cfg, repo, text, found, evidence)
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
    return res, [file for file, _ in made]


def accept(cfg: config.Config, seg: Segment, item: candidates.Item) -> str:
    """`juno rule accept` of a move: the id was chosen by the user (`write.require_chosen`), so
    the writes cite the prompt that chose it. The caller holds the vault lock."""
    cid = str(item["id"])
    preset = cfg.get_str("language", "preset")
    sources = seg.quote_sources()
    pid = next((p for p, text in sources if candidates.chosen([(p, text)], cid, preset)), "")
    res, files = apply(cfg, seg, item, f"user {pid}", {"candidate": cid})
    moved = sum(len(g.get("lines") or []) for g in item.get("groups") or [] if isinstance(g, dict))
    return (
        f"Juno: overflow candidate {cid}: {moved} Gotchas lines moved from {res.rel} to "
        f"{len(files)} knowledge files ({', '.join(files)}) (write {res.id}; "
        f"`juno undo {res.id}` restores them)"
    )
