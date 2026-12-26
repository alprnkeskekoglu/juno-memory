import argparse
import json
import os
import sys
from collections.abc import Mapping
from typing import Any

from juno import config
from juno.adapters import env as envmod
from juno.adapters import keysbackfill
from juno.core import keys as keycore
from juno.core import replylang


def add_arguments(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="action", required=True)
    fill = sub.add_parser("backfill", help="key the passages that have no fact keys (model calls)")
    fill.add_argument("--limit", type=int, help="key at most this many passages, in each language")
    fill.add_argument("--max-usd", type=float, default=2.0)
    fill.add_argument("--dry-run", action="store_true", help="count the work, call no model")
    status = sub.add_parser("status", help="keyed and total passages")
    for action in (fill, status):
        action.add_argument(
            "--language",
            choices=sorted(replylang.LANGUAGES),
            help="also key the facts in this language (default: the one [language] names)",
        )
        action.add_argument("--json", action="store_true")


def emit(args: argparse.Namespace, data: dict[str, Any], text: str) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) if args.json else text)


def do_status(args: argparse.Namespace, cfg: config.Config) -> int:
    data = keysbackfill.status(cfg, args.language or keysbackfill.spoken(cfg))
    emit(
        args,
        data,
        f"keyed {data['keyed']}/{data['total']} passages; {data['pending']} pending, "
        f"{data['empty']} without usable facts ({data['retry']} to retry)"
        + "".join(f"; {why} {n}" for why, n in sorted(data["reasons"].items()))
        + (
            f"; {data['said']} with {replylang.name(data['language'])} keys, {data['unsaid']} to do"
            if "language" in data
            else ""
        ),
    )
    return 0


def do_backfill(args: argparse.Namespace, cfg: config.Config) -> int:
    if envmod.agent_context(cfg.env):
        sys.stderr.write("Juno: refused: agent context\n")
        return 2
    if (args.limit is not None and args.limit < 1) or args.max_usd <= 0:
        sys.stderr.write("Juno: refused: --limit and --max-usd must be positive\n")
        return 2
    if not os.path.isdir(cfg.vault):
        sys.stderr.write(f"Juno: vault not found at {cfg.vault}\n")
        return 2
    lang = args.language or keysbackfill.spoken(cfg)
    if args.dry_run:
        found = keysbackfill.scan(cfg, lang)
        todo = found.todo + found.retry
        todo = todo[: args.limit] if args.limit else todo
        batches = -(-len(todo) // keycore.BATCH)
        text = f"{len(todo)} of {found.total} passages pending"
        data: dict[str, Any] = {
            "passages": found.total,
            "pending": len(todo),
            "dry_run": True,
        }
        if lang:  # the passages keyed by this run get theirs in the same run
            unsaid = len(found.unsaid) + len(todo)
            unsaid = min(unsaid, args.limit) if args.limit else unsaid
            batches += -(-unsaid // keycore.BATCH)
            data.update(language=lang, unsaid=unsaid)
            text += f", {unsaid} without {replylang.name(lang)} keys,"
        data["batches"] = batches
        emit(args, data, f"{text} in {batches} calls")
        return 0
    try:
        out = keysbackfill.backfill(cfg, args.limit, args.max_usd, lang=lang)
    except TimeoutError:
        sys.stderr.write("Juno: refused: another keys backfill is running\n")
        return 2
    emit(
        args,
        out,
        f"keyed {out['keyed']}, dropped {out['dropped']} in {out['calls']} calls, "
        f"${out['cost_usd']:.2f} spent"
        + (f"; {out['said']} got {replylang.name(lang)} keys" if "said" in out else "")
        + (f"; stopped: {out['stopped']}" if out["stopped"] else ""),
    )
    return 1 if out["stopped"] and out["stopped"].startswith("model") else 0


ACTIONS = {"backfill": do_backfill, "status": do_status}


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return ACTIONS[args.action](args, config.load(env))
