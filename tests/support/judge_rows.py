"""Rows of the doctor contract test about judged items: muted ones and contradicted ones (#125)."""

from tests.support.doctor_rows import PITFALL_TAIL, PITFALL_TEXT, QUOTE, Row
from tests.support.write import WriteCase


def muted_item(case: WriteCase) -> None:
    from juno.adapters import judgeio

    case.set_config("[judge]\nmute = true\n")
    body = "- typed prompt queue is drained at night"
    case.put("knowledge/queue.md", f"---\ntitle: Queue\ntriggers: queue drain\n---\n{body}\n")
    name = "knowledge-queue"
    item = judgeio.items(case.cfg, [name])[name]
    row = {"run": "mute-1234abcd", "sha": item.sha, "rel": item.rel, "text": item.text, "t": 1.0}
    counts = {"reason": "not_relevant", "shown": 20, "not_relevant": 20}
    judgeio.save(case.cfg, judgeio.MUTES_FILE, {"muted": {name: row | counts}})


def contradicted_pitfall(case: WriteCase) -> None:
    """A lesson a session contradicted: the stale fixer does not read pitfalls.md."""
    import time

    from juno.adapters import evidenceio, judgeio
    from juno.core import evidence, judge, linekey, topics

    line = f"- {PITFALL_TEXT} · triggers: --force-with-lease · {PITFALL_TAIL}"
    case.put("pitfalls.md", f"# Pitfalls\n\n{line}\n")
    name = topics.pitfall_name(PITFALL_TEXT)
    item = judgeio.items(case.cfg, [name])[name]
    sid = "0000abcd-0000-4000-8000-000000000000"
    judgeio.record(case.cfg, sid, [item], {name: judge.CONTRADICTED}, time.time() - 60)
    mark = {"id": "w-1234abcd", "rel": item.rel, "reasons": [evidence.CONTRADICTED], "t": 1.0}
    spot = evidenceio.spot(item.rel, linekey.key(line))
    evidenceio.save(case.cfg, evidenceio.DOUBTS_FILE, "lines", {spot: mark})


JUDGE_ROWS = (
    Row(
        "contradicted pitfall wrong",
        "juno fix {}",
        "injected items",
        "correct it with `juno fix pitfalls.md:3`",
        (
            *("fix", "pitfalls.md:3", "--was", PITFALL_TEXT, "--evidence", QUOTE),
            f"Never use the lease flag · triggers: --force-with-lease · {PITFALL_TAIL}",
        ),
        contradicted_pitfall,
    ),
    Row(
        "contradicted pitfall right",
        "juno evidence {}",
        "injected items",
        "`juno evidence w-1234abcd --confirm",
        ("evidence", "w-1234abcd", "--confirm", "--evidence", QUOTE),
        contradicted_pitfall,
    ),
    Row(
        "muted item",
        "juno undo --run",
        "injected items",
        "muted (not relevant",
        ("undo", "--run", "mute-1234abcd"),
        muted_item,
    ),
)
