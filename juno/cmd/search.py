import argparse
import datetime
import json
import os
import sys
from collections.abc import Mapping
from typing import Any

from juno import config
from juno.adapters import glossaryio, index, indexquery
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
    parser.add_argument("--json", action="store_true")


def render(
    hits: list[dict[str, Any]],
    corrections: dict[str, list[str]],
    stems: dict[str, list[str]] | None = None,
    unmatched: list[str] | None = None,
    english: dict[str, list[str]] | None = None,
    synonyms: dict[str, list[str]] | None = None,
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
    return "\n".join(lines)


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
    corrections: dict[str, list[str]] = {}
    stems: dict[str, list[str]] = {}
    english: dict[str, list[str]] = {}
    synonyms: dict[str, list[str]] = {}
    unmatched: list[str] = []
    per_query: list[list[dict[str, Any]]] = []
    empty: list[str] = []
    preset = cfg.get_str("language", "preset")
    common: dict[str, Any] = {
        "repo": args.repo,
        "ticket": args.ticket,
        "limit": args.limit,
        "spread": True,
        "archive": args.archive,
        "preset": preset,
        "ticket_files": bool(cfg.get_list("jira", "prefixes")),
        "keys_weight": cfg.get_float("keys", "weight"),
        "since": args.since,
        "until": args.until,
    }
    groups = glossaryio.load(cfg)
    for query in args.query:
        found = indexquery.search(
            db,
            query,
            corrections=corrections,
            stems=stems,
            unmatched=unmatched if len(args.query) == 1 else [],
            **common,
        )
        per_query.append(found)
        if not found:
            empty.append(query)
        extra = indexquery.glossary_wording(query, preset, english)
        if extra and extra not in args.query:
            per_query.append(indexquery.search(db, extra, **common))
        more = indexquery.synonym_wording(query, preset, groups, synonyms, extra)
        if more and more not in args.query:
            per_query.append(indexquery.search(db, more, any_term=True, **common))
    if english:
        translated = tuple(core.fold_text(w, preset).casefold() for k in english for w in k.split())
        unmatched = [t for t in unmatched if not t.casefold().startswith(translated)]
    if synonyms:
        covered = {t.casefold() for k in synonyms for t in core.query_tokens(k, preset)}
        unmatched = [t for t in unmatched if t.casefold() not in covered]
    hits = merge(per_query, args.limit)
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
        print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        text = render(hits, corrections, stems, unmatched, english, synonyms)
        if hits and empty and len(args.query) > 1:
            text += "\nno results for: " + ", ".join(f'"{q}"' for q in empty)
        print(text)
    return 0
