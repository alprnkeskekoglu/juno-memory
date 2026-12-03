"""`juno prefs`: the learned preferences with their state (read-only, allowed in subagents)."""

import argparse
from collections.abc import Mapping

from juno import config
from juno.adapters import prefsio
from juno.cmd.common import say


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="machine-readable rows")


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    cfg = config.load(env)
    rows = prefsio.overview(cfg)
    if args.json:
        import json

        say(json.dumps({"prefs": rows, "off": prefsio.switches(cfg)}, ensure_ascii=False))
        return 0
    say(f"Juno: {len(rows)} learned preferences (CONTEXT until a rule; `self/preferences.md`)")
    for row in rows:
        due = f" · due {row['due']}" if row["due"] else ""
        say(f"{row['id']} · {row['scope']} · {row['date']} · {row['rule']} · {row['state']}{due}")
    for reason in prefsio.switches(cfg):
        say(f"promotion is off: {reason}")
    return 0
