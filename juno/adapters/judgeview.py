"""What the judge knows now, for the weekly report, doctor and `juno judge` (#125). Reads only."""

from collections import Counter
from collections.abc import Sequence
from typing import Any

from juno import config
from juno.adapters import firesio, judgeio, noticeack, topicsio, usageio
from juno.core import judge, judgereport, sessionkey

NOTIFIED_FILE = "judge-notified"


def week_fires(cfg: config.Config, start: float, end: float) -> tuple[Counter[str], dict[str, str]]:
    """Injections per item, and each item's most frequent trigger."""
    fires: Counter[str] = Counter()
    triggers: dict[str, Counter[str]] = {}
    for row in firesio.rows(cfg):
        if row["name"].startswith(judge.JUDGED) and start <= row["t"] < end:
            fires[row["name"]] += 1
            triggers.setdefault(row["name"], Counter())[str(row.get("trigger") or "")] += 1
    return fires, {name: seen.most_common(1)[0][0] for name, seen in triggers.items()}


def state(cfg: config.Config, loud: dict[str, str]) -> dict[str, Any]:
    over = judgeio.due(cfg)
    muted = judgeio.muted(cfg)
    known = {str(e[0]): e[2] for e in topicsio.index(cfg)} if over else {}
    due, topics = [], []
    for name, (item, entry, reason) in over.items():
        row = {**entry, "rel": item.rel, "text": item.text[:80], "reason": reason}
        if not judge.mutable(name):
            proposal = judge.narrower(known.get(name, []), loud.get(name, ""))
            topics.append({**row, "proposal": proposal})
        elif muted.get(name, {}).get("sha") != item.sha:
            due.append(row)
    return {
        "muted": [{**r, "text": str(r.get("text"))[:80]} for _, r in sorted(live(cfg, muted))],
        "due": due,
        "topics": topics,
        "contradicted": sorted(judgeio.contradicted_files(cfg)),
        "precision": judge.precision_line(judgeio.labels(cfg)),
    }


def live(cfg: config.Config, muted: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The mutes that still hold: an edited or removed item is not muted any more."""
    now = judgeio.items(cfg, muted) if muted else {}
    return [(n, r) for n, r in muted.items() if n in now and now[n].sha == r.get("sha")]


def overview(
    cfg: config.Config, start: float, end: float, runs: Sequence[dict[str, Any]]
) -> dict[str, Any] | None:
    fires, loud = week_fires(cfg, start, end)
    counts = judgeio.counters(cfg)
    if not fires and not counts:
        return None
    items = judgeio.items(cfg, {*fires, *counts})
    return {"rows": judgereport.rows(fires, counts, items), "runs": list(runs)} | state(cfg, loud)


def judged_rows(cfg: config.Config) -> dict[str, dict[str, Any]]:
    """Judgement id -> its usage row, one per session and item."""
    return {
        judge.judgement_id(str(r["sid8"]), str(r["item"])): r
        for r in usageio.read_judgements(cfg.state)
    }


def unlabelled(cfg: config.Config, limit: int) -> list[dict[str, Any]]:
    """Judgements for the user to check, three `not_relevant` ones to each other one, in an order
    that says nothing about the answer. An item edited since is left out: its text is gone."""
    done = judgeio.labels(cfg)
    rows = {i: r for i, r in judged_rows(cfg).items() if i not in done}
    items = judgeio.items(cfg, {str(r["item"]) for r in rows.values()})
    open_rows = sorted(
        (i, r) for i, r in rows.items() if (x := items.get(r["item"])) and x.sha == r.get("sha")
    )
    main = [x for x in open_rows if usageio.JUDGED[x[1]["ev"]] == judge.NOT_RELEVANT]
    other = [x for x in open_rows if usageio.JUDGED[x[1]["ev"]] != judge.NOT_RELEVANT]
    picked = main[: max(limit - min(len(other), limit // 4), 0)]
    picked += other[: limit - len(picked)]
    return [
        {
            "id": i,
            "t": r["t"],
            "sid8": sessionkey.seg8(str(r["sid8"])),
            "trigger": str(r.get("trigger") or ""),
            "rel": r["rel"],
            "text": items[r["item"]].text[:300],
        }
        for i, r in sorted(picked)
    ]


def notice(cfg: config.Config) -> noticeack.Notice | None:
    """The newest mute run, until its line is confirmed (`noticeack`)."""
    muted = live(cfg, judgeio.muted(cfg)) if judgeio.muting(cfg) else []
    if not muted:
        return None
    run = str(max((r for _, r in muted), key=lambda r: float(r.get("t") or 0)).get("run"))
    if noticeack.confirmed(cfg, NOTIFIED_FILE) == run:
        return None
    rows = [r for _, r in muted if r.get("run") == run]
    shown = "; ".join(f'"{str(r.get("text"))[:70]}" ({judge.counts(r)})' for r in rows[:3])
    more = f" and {len(rows) - 3} more" if len(rows) > 3 else ""
    line = (
        f"Juno no longer injects {len(rows)} vault items that sessions did not use: {shown}{more}. "
        f"The lines stay in the vault; `juno undo --run {run}` shows them again. "
        "In your first reply, tell the user in one line what was muted and how to undo it."
    )
    return noticeack.Notice(NOTIFIED_FILE, run, line)
