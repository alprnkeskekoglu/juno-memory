import argparse
import datetime
import json
import os
import sys
from collections.abc import Mapping
from typing import Any

from juno import config
from juno.adapters import index, indexquery


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "query", nargs="+", help="one or more wordings; results are merged, each passage once"
    )
    parser.add_argument("--repo")
    parser.add_argument("--ticket")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--since", metavar="YYYY-MM-DD", help="only passages dated on or after")
    parser.add_argument("--until", metavar="YYYY-MM-DD", help="only passages dated on or before")
    parser.add_argument("--archive", action="store_true", help="include archive/ (flagged)")
    parser.add_argument("--json", action="store_true")


def render(
    hits: list[dict[str, Any]],
    corrections: dict[str, list[str]],
    stems: dict[str, list[str]] | None = None,
    unmatched: list[str] | None = None,
) -> str:
    lines = []
    for tok, words in (stems or {}).items():
        quoted = ", ".join(f'"{w}"' for w in words)
        lines.append(f'(searched stems {quoted} for "{tok}")')
    for tok, words in corrections.items():
        quoted = ", ".join(f'"{w}"' for w in words)
        lines.append(f'(searched {quoted} for "{tok}")')
    for item in hits:
        flag = (" [archive]" if item.get("archive") else "") + (
            " [superseded]" if item.get("superseded") else ""
        )
        lines.append(f"{item['relpath']}{flag} · {item['heading'] or '-'} · {item['day']}")
        lines.append("  " + item["snippet"])
    if unmatched and hits:
        lines.append("unmatched: " + ", ".join(unmatched))
    return "\n".join(lines) or "no results"


MERGED_MAX = 12


def merge(per_query: list[list[dict[str, Any]]], limit: int) -> list[dict[str, Any]]:
    """Each wording's hits taken in turn (its best first), each passage once: a second wording
    adds what the first missed instead of repeating it. At most `limit` per wording, 12 in all."""
    cap = limit if len(per_query) == 1 else min(limit * len(per_query), MERGED_MAX)
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []
    for rank in range(max((len(h) for h in per_query), default=0)):
        for hits in per_query:
            if rank < len(hits) and len(out) < cap:
                key = (str(hits[rank]["relpath"]), str(hits[rank].get("heading") or ""))
                if key not in seen:
                    seen.add(key)
                    out.append(hits[rank])
    return out


def bad_day(value: str | None) -> bool:
    if value is None:
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return True
    return len(value) != 10


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    cfg = config.load(env)
    if not os.path.isdir(cfg.vault):
        sys.stderr.write(f"Juno: vault not found at {cfg.vault}\n")
        return 2
    if args.limit < 1:
        sys.stderr.write("Juno: --limit must be at least 1\n")
        return 2
    for name in ("since", "until"):
        if bad_day(getattr(args, name)):
            sys.stderr.write(f"Juno: --{name} must be a date like 2026-10-31\n")
            return 2
    if args.since and args.until and args.since > args.until:
        sys.stderr.write("Juno: --since is after --until\n")
        return 2
    try:
        db, stats = index.sync(cfg)
    except TimeoutError:
        sys.stderr.write("Juno: the index is busy; retry in a moment\n")
        return 2
    blocked = stats.get("unreadable") or []
    if blocked:
        shown = ", ".join(p or "the vault root" for p in blocked[:3])
        more = f" and {len(blocked) - 3} more" if len(blocked) > 3 else ""
        sys.stderr.write(
            f"Juno: could not read {shown}{more}; results there come from the last index\n"
        )
    corrections: dict[str, list[str]] = {}
    stems: dict[str, list[str]] = {}
    unmatched: list[str] = []
    per_query: list[list[dict[str, Any]]] = []
    empty: list[str] = []
    for query in args.query:
        found = indexquery.search(
            db,
            query,
            repo=args.repo,
            ticket=args.ticket,
            limit=args.limit,
            corrections=corrections,
            spread=True,
            archive=args.archive,
            preset=cfg.get_str("language", "preset"),
            ticket_files=bool(cfg.get_list("jira", "prefixes")),
            keys_weight=cfg.get_float("keys", "weight"),
            since=args.since,
            until=args.until,
            stems=stems,
            unmatched=unmatched if len(args.query) == 1 else [],
        )
        per_query.append(found)
        if not found:
            empty.append(query)
    hits = merge(per_query, args.limit)
    if args.json:
        queries = args.query[0] if len(args.query) == 1 else args.query
        data: dict[str, Any] = {"query": queries, "results": hits, "index": stats}
        if corrections:
            data["corrections"] = corrections
        if stems:
            data["stems"] = stems
        if unmatched and hits:
            data["unmatched"] = unmatched
        print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        text = render(hits, corrections, stems, unmatched)
        if hits and empty and len(args.query) > 1:
            text += "\nno results for: " + ", ".join(f'"{q}"' for q in empty)
        print(text)
    return 0
