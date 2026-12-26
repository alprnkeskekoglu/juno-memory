"""Measure `juno search` on a fixed question set (#122): hit@1, hit@K and passed controls per
language, on a temp vault built from a file of notes. Nothing outside a temp folder is touched.

    .venv/bin/python -m tests.support.searchbench NOTES.json QUESTIONS.json
        [--more-notes NOTES2.json] [--prefix KEY] [--preset tr] [--limit 5]
        [--keys-weight W] [--recall] [--detail] [--json]

NOTES.json: `{"notes": [{"path": "notes/a.md", "text": "# A\\n...", "facts": ["..."]}]}`, or the
list alone, or a plain `{"notes/a.md": "# A\\n..."}`. `facts` (optional) are stored as the fact
keys of every passage of the note that may have keys (`core/keys.eligible`: 200 characters or
more). They count only with `[keys] weight` above 0, and Juno's default is 0: `--keys-weight`
sets it. A note at `glossary.md` is the user glossary.

QUESTIONS.json: `{"questions": [{"id": "d1", "lang": "tr", "question": "...",
"expect": "notes/a.md"}]}`, or the list alone. `expect` is one path or a list of right notes
(any of them is a hit). `"control": true` and no `expect` is a question that must return nothing.
`--more-notes` adds a second file of notes, `--prefix` a ticket prefix of `[jira]`.

Each question goes through the `juno search` command itself, so every wording and merge step
counts (with `--recall` through the recall block of a prompt, at most 3 notes), and is scored by
`core/selftest`: a hit is a rank up to K, whatever the search returns.
The output holds totals only, so a holdout set can be run without showing its questions;
`--detail` adds a line per question, for the development set."""

import argparse
import json
import os
import re
import statistics
import sys
import time
from collections.abc import Mapping, Sequence
from typing import Any
from unittest import mock

from juno import config
from juno.adapters import keysio, recall
from juno.core import keys as keycore
from juno.core import search, selftest, vaultfmt
from tests.support import Sandbox

TOTAL = "all"
RECALL_ROOM = 9000
RECALL_LINE_RE = re.compile(r"^- (\S+\.md) · ", re.MULTILINE)
KEYS_WEIGHT = float(config.DEFAULTS["keys"]["weight"])


class BadSet(ValueError):
    pass


def notes_of(data: Any) -> dict[str, dict[str, Any]]:
    rows = data["notes"] if isinstance(data, dict) and "notes" in data else data
    if isinstance(rows, dict):
        rows = [{"path": path, "text": text} for path, text in rows.items()]
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        path = row["path"]
        if path in out or path.startswith("/") or ".." in path.split("/"):
            raise BadSet(f"note path is repeated or not vault-relative: {path}")
        out[path] = {"text": row["text"], "facts": row.get("facts") or []}
    return out


def questions_of(data: Any, notes: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The question rows as `core/selftest` rows, plus `lang`. A set with a mistake in it would
    measure the mistake, so an unknown path or a missing field is refused."""
    rows = data["questions"] if isinstance(data, dict) else data
    out: list[dict[str, Any]] = []
    for n, raw in enumerate(rows, 1):
        qid = str(raw.get("id") or f"q{n}")
        raw_expect = raw.get("expect") or []
        expect = [raw_expect] if isinstance(raw_expect, str) else list(raw_expect)
        control = bool(raw.get("control"))
        if control == bool(expect):
            raise BadSet(f"{qid}: a question needs `expect`, a control must not have it")
        lost = [p for p in expect if p not in notes]
        if lost:
            raise BadSet(f"{qid}: not in the notes: {', '.join(lost)}")
        if not raw.get("question") or not raw.get("lang"):
            raise BadSet(f"{qid}: `question` and `lang` are needed")
        row = selftest.new_row(qid, raw["question"], expect, None, "")
        out.append({**row, "lang": raw["lang"]})
    if len({r["id"] for r in out}) != len(out):
        raise BadSet("a question id is repeated")
    return out


def build(
    sb: Sandbox,
    notes: Mapping[str, Mapping[str, Any]],
    preset: str,
    keys_weight: float,
    prefix: str = "",
) -> None:
    os.makedirs(os.path.dirname(sb.config), exist_ok=True)
    with open(sb.config, "w", encoding="utf-8") as handle:
        handle.write(f'[language]\npreset = "{preset}"\n')
        if keys_weight != KEYS_WEIGHT:  # a weight that is set also decides for recall
            handle.write(f"\n[keys]\nweight = {keys_weight}\n")
        if prefix:
            handle.write(f'\n[jira]\nprefixes = ["{prefix}"]\n')
    os.makedirs(sb.vault, exist_ok=True)
    rows = []
    for rel, note in notes.items():
        path = os.path.join(sb.vault, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(note["text"])
        if note["facts"]:
            fields, body = vaultfmt.parse_frontmatter(note["text"])
            rows += [
                keysio.row(keycore.passage_hash(raw), rel, note["facts"], "bench", "none")
                for head, raw in search.split_passages(body)
                if keycore.eligible(rel, fields, head, raw)
            ]
    keysio.append(sb.state, rows)


def ask(sb: Sandbox, question: str, limit: int) -> list[dict[str, Any]]:
    code, out = sb.cli("search", "--limit", str(limit), "--json", "--", question)
    if code != 0:
        raise RuntimeError(f"juno search ended with {code}")
    hits: list[dict[str, Any]] = json.loads(out)["results"]
    return hits


def ask_recall(sb: Sandbox, question: str) -> list[dict[str, Any]]:
    """The notes of the recall block, as if the question were a recall prompt."""
    cfg = config.load({**sb.env})
    with mock.patch.object(recall, "is_recall", return_value=True):
        block = recall.block(cfg, question, RECALL_ROOM)
    return [{"relpath": rel, "snippet": ""} for rel in RECALL_LINE_RE.findall(block)]


def measure(
    notes: Mapping[str, Mapping[str, Any]],
    questions: Sequence[Mapping[str, Any]],
    preset: str = "tr",
    limit: int = 5,
    keys_weight: float = KEYS_WEIGHT,
    through_recall: bool = False,
    prefix: str = "",
) -> dict[str, Any]:
    """`summary` per language and for all of them, and `results` with what each question got."""
    sb = Sandbox()
    try:
        build(sb, notes, preset, keys_weight, prefix)
        ask(sb, "x", 1)  # builds the index, which recall never does
        results = []
        times = []
        for row in questions:
            started = time.perf_counter()
            hits = (
                ask_recall(sb, row["question"])
                if through_recall
                else ask(sb, row["question"], limit)
            )
            times.append((time.perf_counter() - started) * 1000)
            res = selftest.score(row, hits, limit=limit, budget=None)
            got = [h["relpath"] for h in hits]
            results.append({**res, "lang": row["lang"], "got": got})
    finally:
        sb.cleanup()
    groups = {lang: [r for r in results if r["lang"] == lang] for lang in langs(results)}
    groups[TOTAL] = results
    return {
        "preset": preset,
        "limit": limit,
        "keys_weight": keys_weight,
        "median_ms": round(statistics.median(times), 1) if times else None,
        "summary": {name: selftest.summarize(rows) for name, rows in groups.items()},
        "results": results,
    }


def langs(results: Sequence[Mapping[str, Any]]) -> list[str]:
    return sorted({r["lang"] for r in results})


def render(report: Mapping[str, Any], detail: bool) -> str:
    lines = []
    if detail:
        for r in report["results"]:
            state = ("PASS" if r["passed"] else "FAIL") if r["control"] else f"#{r['rank'] or '-'}"
            lines.append(f"{r['id']:<6} {r['lang']:<4} {state:<5} {r['question']}")
            if not (r["passed"] or r["hit1"]):
                lines.append(f"{'':18}got: {', '.join(r['got']) or 'nothing'}")
    lines.append(f"preset {report['preset']}, keys weight {report['keys_weight']:g}")
    for name, s in report["summary"].items():
        lines.append(
            f"{name:<4} hit@1 {s['hit_at_1']}/{s['questions']}  "
            f"hit@{report['limit']} {s['hit_at_k']}/{s['questions']}  "
            f"controls passed {s['controls_passed']}/{s['controls']}"
        )
    lines.append(f"median time of one search: {report['median_ms']} ms")
    return "\n".join(lines)


def load(path: str) -> Any:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.support.searchbench")
    parser.add_argument("notes")
    parser.add_argument("questions")
    parser.add_argument("--more-notes")
    parser.add_argument("--prefix", default="")
    parser.add_argument("--preset", default="tr")
    parser.add_argument("--limit", type=int, default=selftest.DEFAULT_LIMIT)
    parser.add_argument("--keys-weight", type=float, default=KEYS_WEIGHT)
    parser.add_argument("--recall", action="store_true", help="measure the recall block")
    parser.add_argument("--detail", action="store_true", help="also one line per question")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        notes = notes_of(load(args.notes))
        if args.more_notes:
            notes |= notes_of(load(args.more_notes))
        questions = questions_of(load(args.questions), notes)
    except (BadSet, KeyError, TypeError, AttributeError) as error:
        sys.stderr.write(f"searchbench: bad set: {type(error).__name__}: {error}\n")
        return 2
    report = measure(
        notes, questions, args.preset, args.limit, args.keys_weight, args.recall, args.prefix
    )
    if args.json:
        shown = report if args.detail else {k: v for k, v in report.items() if k != "results"}
        print(json.dumps(shown, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(render(report, args.detail))
    return 0


if __name__ == "__main__":
    sys.exit(main())
