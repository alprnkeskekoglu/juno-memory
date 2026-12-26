"""`juno knowledge overflow`: the Gotchas overflow plan on demand (#117).

`--dry-run` prints what the session-end run would queue now, computed from the vault as it is,
and changes nothing: read it for a while before `[autonomy] overflow_apply` lets Juno make these
moves by itself. Without it the plan is queued for `juno rule accept`."""

import argparse
import time

from juno import config
from juno.adapters import overflowio, queues
from juno.cmd import write
from juno.core import candidates, overflow
from juno.core.errors import MISSING, Refused


def do(cfg: config.Config, args: argparse.Namespace) -> int:
    if not args.dry_run:
        write.guard(cfg)
    items, over = overflowio.plans(cfg, "user", time.time(), args.repo)
    if args.repo and f"projects/{args.repo}.md" not in over:
        raise Refused(f"projects/{args.repo}.md is no profile whose Gotchas the pack cuts", MISSING)
    if not items:
        print("Juno: no Gotchas line to move")
        return 0
    if args.dry_run:
        for item in items:
            print(f"{item['file']}: {item['rule']}")
            print("\n".join(overflow.plan_lines(item)))
        print("Juno: dry run; nothing was queued or written")
        return 0
    overflowio.queue(cfg, items, over, time.time())
    waiting = [i for i in queues.pending(cfg, queues.RULES) if candidates.is_overflow(i)]
    files = {i["file"] for i in items}
    for item in (i for i in waiting if i["file"] in files):
        print("\n".join(overflow.pending_lines(item)))
        print(f"Juno: `juno rule accept {item['id']}` moves them")
    return 0
