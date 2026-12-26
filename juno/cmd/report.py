import argparse
import json
import os
import sys
import time
from collections.abc import Mapping

from juno import config
from juno.adapters import armsio, evidenceio, judgeio, overflowio, proccandio, reportio, store
from juno.cmd import arm, decay
from juno.core import isoweek, report, reportfmt
from juno.core.errors import Refused


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--week", default="last", help="YYYY-Www or last (default)")
    parser.add_argument("--json", action="store_true")


def described_arms(cfg: config.Config) -> list[dict[str, object]]:
    rows = []
    for name in armsio.names(cfg):
        try:
            rows.append(arm.describe(cfg, name))
        except Refused, KeyError, TypeError:
            continue
    return rows


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    cfg = config.load(env)
    if not os.path.isdir(cfg.vault):
        sys.stderr.write(f"Juno: vault not found at {cfg.vault}\n")
        return 2
    now = time.time()
    try:
        label = isoweek.last_week(now) if args.week == "last" else args.week
        isoweek.bounds(label)
        with reportio.locked(cfg):
            mute_pass(cfg, now)
            skipped: list[str] = []
            files = decay.scan(cfg, skipped)
            raw = reportio.collect(cfg, label, now, described_arms(cfg), files, skipped)
            data = report.build(raw)
            rel = reportio.write(cfg, label, reportfmt.render(data))
    except Refused as error:
        sys.stderr.write(f"Juno: refused: {error}\n")
        return 2
    except TimeoutError:
        sys.stderr.write("Juno: refused: another report is running\n")
        return 2
    queued = propose_overflow(cfg, now)
    expire_candidates(cfg, now)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, default=str))
    else:
        print(f"Juno: weekly report {label} written to {rel}")
        if queued:
            print(
                f"Juno: {queued} Gotchas overflow moves proposed (the pack cuts their lines); "
                "see `juno rule pending`"
            )
    return 0


def mute_pass(cfg: config.Config, now: float) -> None:
    """The weekly run mutes what sessions did not use, when the user turned that on (#125), and
    drops the excerpts of lines that left the vault long ago (#129)."""
    try:
        judgeio.weekly(cfg, now)
    except Exception as exc:
        store.log_error(cfg, "report.judge", exc)
    try:
        evidenceio.prune(cfg, now)
    except Exception as exc:
        store.log_error(cfg, "report.evidence", exc)


def propose_overflow(cfg: config.Config, now: float) -> int:
    """The weekly run queues a move for each profile whose Gotchas the pack cuts (#85)."""
    try:
        return overflowio.propose(cfg, "weekly", now)
    except Exception as exc:
        store.log_error(cfg, "report.overflow", exc)
        return 0


def expire_candidates(cfg: config.Config, now: float) -> None:
    """The weekly run drops the flows that did not repeat in time (#131)."""
    try:
        proccandio.expire(cfg, now)
    except OSError as exc:
        store.log_error(cfg, "report.candidates", exc)
