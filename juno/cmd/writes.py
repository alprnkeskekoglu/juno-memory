import argparse
import json
import os
import sys
from collections.abc import Mapping

from juno import config
from juno.adapters import store, writelog
from juno.core import vaultfmt, writeslist

DEFAULT_LIMIT = 50


def add_arguments(parser: argparse.ArgumentParser) -> None:
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--session", metavar="SID", help="only the writes of this session")
    which.add_argument("--last", action="store_true", help="the most recent session that wrote")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="rows to list")
    parser.add_argument("--json", action="store_true")


def is_private(cfg: config.Config, rel: str) -> bool:
    path = os.path.realpath(os.path.join(cfg.vault, rel))
    if not path.startswith(os.path.realpath(cfg.vault) + os.sep):
        return False
    try:
        return vaultfmt.is_private(vaultfmt.parse_frontmatter(store.read_text(path))[0])
    except OSError:
        return True


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    cfg = config.load(env)
    if args.limit < 1:
        sys.stderr.write("Juno: --limit must be at least 1\n")
        return 2
    records = writelog.read(cfg)
    sid = writeslist.last_session(records) if args.last else args.session
    found = writeslist.rows(
        records, lambda rel: is_private(cfg, rel), sid, writelog.undone(records), args.limit
    )
    if args.json:
        print(json.dumps({"session": sid, "writes": found}, ensure_ascii=False, indent=2))
    else:
        print(writeslist.render(found))
    return 0
