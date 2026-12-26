import argparse
import datetime
import json
import os
import sys
from collections.abc import Mapping
from typing import Any

from juno import config
from juno.adapters import index, retrieve
from juno.core import search as core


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
    parser.add_argument(
        "--weak", action="store_true", help="also list the weak matches that were held back"
    )
    parser.add_argument("--json", action="store_true")


def render(
    hits: list[dict[str, Any]],
    corrections: dict[str, list[str]],
    stems: dict[str, list[str]] | None = None,
    unmatched: list[str] | None = None,
    english: dict[str, list[str]] | None = None,
    synonyms: dict[str, list[str]] | None = None,
    empty: list[str] | None = None,
) -> str:
    lines = []
    for word, terms in (english or {}).items():
        quoted = ", ".join(f'"{t}"' for t in terms)
        lines.append(f'(added English {quoted} for "{word}")')
    for word, terms in (synonyms or {}).items():
        quoted = ", ".join(f'"{t}"' for t in terms)
        lines.append(f'(added {quoted} for "{word}")')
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
    if not hits:
        lines.append("no results")
    elif empty:
        lines.append("no results for: " + ", ".join(f'"{q}"' for q in empty))
    return "\n".join(lines)


def weak_text(weak: list[dict[str, Any]], show: bool) -> str:
    """What was held back, never as results: a count, or with `--weak` the places alone."""
    count = "1 weak match" if len(weak) == 1 else f"{len(weak)} weak matches"
    if not show:
        return f"({count} held back: too few of the words asked; --weak lists them)"
    places = [f"  {h['relpath']} · {h['heading'] or '-'} · {h['day']}" for h in weak]
    return "\n".join([f"{count}, too few of the words asked, no answer by themselves:", *places])


MERGED_MAX = core.MERGED_MAX
merge = core.merge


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
    found = retrieve.ask(
        cfg,
        db,
        args.query,
        args.limit,
        repo=args.repo,
        ticket=args.ticket,
        archive=args.archive,
        since=args.since,
        until=args.until,
    )
    hits, corrections, stems, english, synonyms, unmatched, empty, weak = found
    if args.json:
        queries = args.query[0] if len(args.query) == 1 else args.query
        data: dict[str, Any] = {"query": queries, "results": hits, "index": stats}
        if corrections:
            data["corrections"] = corrections
        if stems:
            data["stems"] = stems
        if english:
            data["english"] = english
        if synonyms:
            data["synonyms"] = synonyms
        if unmatched and hits:
            data["unmatched"] = unmatched
        if weak:
            data["weak"] = len(weak)
            if args.weak:
                data["weak_matches"] = [
                    {k: h[k] for k in ("relpath", "heading", "day")} for h in weak
                ]
        print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        several = empty if len(args.query) > 1 else None
        text = render(hits, corrections, stems, unmatched, english, synonyms, several)
        print(text + ("\n" + weak_text(weak, args.weak) if weak else ""))
    return 0
