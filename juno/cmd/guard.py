"""`juno guard`: the pitfall patterns that deny a wrong command form once (#119)."""

import argparse
import time
from collections.abc import Mapping

from juno import config
from juno.adapters import guardio
from juno.cmd import write
from juno.core import guards, topics
from juno.core.digest import clip
from juno.core.errors import FORMAT, MISSING, Refused

TEXT_CHARS = 100


def add_arguments(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="action", required=True)
    lst = sub.add_parser("list", help="every guard: active, candidate or invalid with the reason")
    lst.add_argument("--json", action="store_true")
    off = sub.add_parser("off", help="turn an active guard off; it is a candidate again")
    off.add_argument("id", metavar="PITFALL-ID", help="as `juno guard list` prints it")


def rows(cfg: config.Config) -> list[guards.Row]:
    return guards.rows(guardio.pitfalls_text(cfg), guardio.load(cfg), write.preset(cfg))


def row_of(cfg: config.Config, raw: str) -> guards.Row:
    name = guards.name_of(raw)
    if name is None:
        raise Refused(f"{raw!r} is not a pitfall id (pitfall- and 8 hex digits)", FORMAT)
    row = next((r for r in rows(cfg) if r.name == name), None)
    if row is None:
        raise Refused(f"no pitfall {name} with a guard (see `juno guard list`)", MISSING)
    return row


def day(stamp: object) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(stamp)) if isinstance(stamp, float) else "?"


def line_of(row: guards.Row) -> str:
    record = row.record
    state = row.status + (f" ({row.why})" if row.why else "")
    if row.status == guards.ACTIVE:
        state += (
            f" since {day(record.get('t'))}, denied {record.get('denied') or 0}, "
            f"sent again {record.get('resent') or 0}"
        )
    where = f"{topics.PITFALLS_FILE}:{row.number}"
    return f"{row.name} · {state} · {where} · {row.pattern} · {clip(row.text, TEXT_CHARS)}"


def do_list(cfg: config.Config, args: argparse.Namespace) -> int:
    found = rows(cfg)
    data = [
        {
            "id": r.name,
            "status": r.status,
            "why": r.why,
            "line": r.number,
            "guard": r.pattern,
            "text": r.text,
            "record": r.record,
        }
        for r in found
    ]
    text = "\n".join(map(line_of, found)) or "Juno: no pitfall has a guard."
    write.emit(args, {"guards": data}, text)
    return 0


def do_off(cfg: config.Config, args: argparse.Namespace) -> int:
    write.guard(cfg)
    row = row_of(cfg, args.id)
    if row.record.get("status") != guards.ACTIVE:
        print(f"Juno: {row.name} is not active; nothing changed")
        return 0
    guardio.turn_off(cfg, row)
    print(f"Juno: guard {row.name} is off; it denies nothing until it is accepted again")
    return 0


ACTIONS = {"list": do_list, "off": do_off}


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return write.execute(args, env, lambda cfg: ACTIONS[args.action](cfg, args))
