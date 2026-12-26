"""`juno procedures coverage` and `candidates` (#131). Both only read.

`coverage` replays the session-end coverage check on the live procedures: for each, the installed
skill that names most of its commands and the share, so a vault written before the check shows
which procedures it would not have written."""

import argparse
import json
import time
from typing import Any

from juno import config
from juno.adapters import proccandio, procpool, skillcatalog
from juno.core import proccandidate, skillcover


def coverage(cfg: config.Config, args: argparse.Namespace) -> int:
    rows: list[dict[str, Any]] = []
    known: dict[tuple[str, ...], list[skillcover.Skill]] = {}
    for slug, proc in procpool.pool(cfg).items():
        key = tuple(proc.repos)
        if key not in known:
            known[key] = skillcatalog.available(cfg, key)
        found = skillcover.best(proc.texts[1:], known[key])
        rows.append(
            {
                "slug": slug,
                "commands": len(skillcover.commands(proc.texts[1:])),
                "skill": found.skill if found else None,
                "share": round(found.share, 2) if found else 0.0,
                "script": found.script if found else "",
                "covered": bool(found and found.covers),
            }
        )
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    for row in sorted(rows, key=lambda r: (not r["covered"], -r["share"], r["slug"])):
        print(f"procedures/{row['slug']}.md · {line(row)}")
    covered = sum(1 for r in rows if r["covered"])
    print(
        f"{covered} of {len(rows)} live procedures are covered by an installed skill "
        f"({skillcover.COVERS:.0%} of the commands, or the skill's one script)"
    )
    return 0


def line(row: dict[str, Any]) -> str:
    if not row["skill"]:
        return f"no skill names its commands ({row['commands']})"
    mark = "covered by" if row["covered"] else "nearest skill"
    how = f"its script {row['script']}" if row["script"] else f"{row['share']:.0%}"
    return f"{mark} {row['skill']} ({how} of {row['commands']} commands)"


def candidates(cfg: config.Config, args: argparse.Namespace) -> int:
    items = proccandio.load(cfg, time.time())
    if args.json:
        keys = ("slug", "title", "skeleton", "repos")
        shown = [
            {**{k: i.get(k) for k in keys}, "days": sorted(set(i["seen"].values()))} for i in items
        ]
        print(json.dumps(shown, ensure_ascii=False, indent=2))
        return 0
    if not items:
        print("no flows wait to repeat")
    for item in items:
        days = sorted(set(item["seen"].values()))
        print(
            f"{item['title']} · {len(item['seen'])} sessions ({', '.join(days)}) · written after "
            f"{proccandidate.needed(item['steps'])} sessions on more than one day, dropped "
            f"{proccandidate.DAYS} days after the last"
        )
    return 0
