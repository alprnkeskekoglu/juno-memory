"""How well the session-end model decides "same lesson" on tests/fixtures/dup_pairs.json (#8).

Not a test: it calls the model. Run it by hand from the repo root:
`python -m tests.probes.dup_model [--half tune|check|all] [--model M] [--max-usd X] [--dry-run]`.
It builds a digest and a vault state per pair with the instructions of the real prompt, reads
`same_as` from the answer, and prints precision and recall for the model alone and with the
engine's check."""

import argparse
import json
import os
import sys
import tempfile
from typing import Any

from juno import config
from juno.adapters import modelcall
from juno.adapters.learnkinds import pitfalls, selfmodel
from juno.adapters.learnkinds.base import Ctx
from juno.core import cardfmt, dupcand
from juno.core.ledger import Segment
from tests.support import REPO
from tests.support.dupscore import score

SYSTEM = "You extract memory items from a session digest. Output one JSON object and nothing else."


def pitfall_line(side: dict[str, Any]) -> str:
    triggers = ", ".join(side["triggers"]) or "-"
    return f"- {side['text']} · triggers: {triggers} · {side['evidence']}; segment a · 2026-01-01"


def load(half: str) -> list[dict[str, Any]]:
    path = os.path.join(REPO, "tests", "fixtures", "dup_pairs.json")
    with open(path, encoding="utf-8") as handle:
        pairs: list[dict[str, Any]] = json.load(handle)["pairs"]
    return [p for p in pairs if half in ("all", p["half"])]


def prompt(pair: dict[str, Any], pairs: list[dict[str, Any]], ctx: Ctx) -> str:
    """The first line of every pair of the kind is in the state: the right line has neighbours,
    as in a vault."""
    new = pair["b"]
    if pair["kind"] == "pitfall":
        rows = [pitfall_line(p["a"]) for p in pairs if p["kind"] == "pitfall"]
        state = "\n".join(
            dupcand.prompt_line(dupcand.line_id("p", dupcand.text_of(row)), row) for row in rows
        )
        moment = f"Lesson learned: {new['text']}. Evidence: {new['evidence']}"
        rule = pitfalls.instructions(ctx)
    else:
        texts = [p["a"]["text"] for p in pairs if p["kind"] == "self"]
        state = "\n".join(
            dupcand.self_line(dupcand.line_id("s", text), "values", text) for text in texts
        )
        moment = f"The user typed: {new['quote']}"  # a self item needs their own words
        rule = selfmodel.instructions(ctx)
    return (
        'Keys of the JSON object: "pitfalls" and "self".\n' + "\n".join(rule) + "\n\n"
        f"Digest of the segment:\n{moment}\n\nVault state, existing lines:\n{state}\n"
    )


def answered(raw: str, kind: str) -> tuple[str, str] | None:
    """The id the model named (empty for a new line) and its text; None when it wrote no item."""
    start, end = raw.find("{"), raw.rfind("}")
    data = json.loads(raw[start : end + 1])
    items = data.get("pitfalls" if kind == "pitfall" else "self")
    if not isinstance(items, list) or not items or not isinstance(items[0], dict):
        return None
    first = next((x for x in items if isinstance(x, dict) and x.get("same_as")), items[0])
    return dupcand.clean_id(str(first.get("same_as") or "")), str(first.get("text") or "")


def believed(pair: dict[str, Any], text: str) -> bool:
    a, b = pair["a"], pair["b"]
    if pair["kind"] == "self":
        return dupcand.related_self(a["text"], text)
    return dupcand.related(pitfall_line(a), b["text"], b["triggers"], b["evidence"])


def run(args: argparse.Namespace, pairs: list[dict[str, Any]], home: str) -> int:
    # An empty home: the instructions must not read the real state or config.
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "JUNO_CARD_CLAUDE")}
    cfg = config.load({**keep, "HOME": home})
    ctx = Ctx(cfg, Segment("dup-model"))
    alone: dict[str, list[tuple[bool, bool]]] = {"pitfall": [], "self": []}
    checked: dict[str, list[tuple[bool, bool]]] = {"pitfall": [], "self": []}
    neighbour = failed = 0
    silent: list[str] = []
    spent = 0.0
    for pair in pairs:
        text = prompt(pair, pairs, ctx)
        if args.dry_run:
            print(f"=== {pair['id']}\n{text}")
            continue
        kind = pair["kind"]
        try:
            raw, cost = modelcall.call_model(cfg, text, args.max_usd, args.model, SYSTEM)
            spent += cost
            answer = answered(raw, kind)
        except (cardfmt.Failed, ValueError) as error:
            failed += 1
            print(f"{pair['id']}: no answer ({error})", file=sys.stderr)
            continue
        if answer is None:
            silent.append(f"{pair['id']} ({'same' if pair['same'] else 'different'})")
        named, text = answer or ("", "")
        said = named == dupcand.line_id(kind[0], pair["a"]["text"])
        neighbour += bool(named) and not said
        alone[kind].append((pair["same"], said))
        checked[kind].append((pair["same"], said and believed(pair, text)))
    if args.dry_run:
        return 0
    for kind in alone:
        for name, rows in (("model", alone[kind]), ("model + check", checked[kind])):
            got = score(rows)
            print(
                f"{kind} · {name}: {len(rows)} pairs, precision {got.precision:.2f}, "
                f"recall {got.recall:.2f} {tuple(got)}"
            )
    print(f"named a line of another pair: {neighbour}; no answer: {failed}; ${spent:.2f}")
    # Such a pair shows nothing about the decision: no line is added and none is merged.
    print(f"wrote no item: {len(silent)} {', '.join(silent)}")
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--half", choices=("tune", "check", "all"), default="all")
    parser.add_argument("--model", default="")
    parser.add_argument("--max-usd", type=float, default=0.25, help="per pair")
    parser.add_argument("--dry-run", action="store_true", help="print the prompts, call nothing")
    args = parser.parse_args()
    pairs = load(args.half)
    with tempfile.TemporaryDirectory() as home:
        return run(args, pairs, home)


if __name__ == "__main__":
    raise SystemExit(main())
