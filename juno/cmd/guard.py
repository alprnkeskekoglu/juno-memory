"""`juno guard`: the pitfall patterns that deny a wrong command form once (#119)."""

import argparse
import time
from collections.abc import Mapping

from juno import config
from juno.adapters import guardio, guardpropose, guardreplayio, queues
from juno.cmd import write
from juno.core import candidates, guardconsent, guards, topics
from juno.core.digest import clip
from juno.core.errors import CONFLICT, EVIDENCE, FORMAT, MISSING, Refused
from juno.core.ledger import Segment

TEXT_CHARS = 100
MAX_DAYS = 3650
MEASURE_DAYS = 7


def add_arguments(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="action", required=True)
    lst = sub.add_parser("list", help="every guard: active, candidate or invalid with the reason")
    lst.add_argument("--json", action="store_true")
    for name, text in (
        ("replay", "what a guard would have done to past Bash calls; read-only"),
        ("accept", "make a candidate active when its replay is within the limits"),
        ("measure", "failures with the pitfall's error before and after it became active"),
    ):
        verb = sub.add_parser(name, help=text)
        verb.add_argument("id", metavar="PITFALL-ID", help="as `juno guard list` prints it")
        verb.add_argument("--days", type=days, metavar="N", help="how far back to read")
        if name == "replay":
            verb.add_argument(
                "--samples", action="store_true", help="print up to 5 redacted commands per group"
            )
    off = sub.add_parser("off", help="turn an active guard off; it is a candidate again")
    off.add_argument("id", metavar="PITFALL-ID", help="as `juno guard list` prints it")


def days(raw: str) -> int:
    value = int(raw)
    if not 1 <= value <= MAX_DAYS:
        raise argparse.ArgumentTypeError(f"give 1 to {MAX_DAYS} days")
    return value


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
            f"sent again {record.get('resent') or 0}, "
            f"ran after {guards.DENIALS} denials {record.get('passed') or 0}"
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


def usable_row(cfg: config.Config, raw: str) -> guards.Row:
    row = row_of(cfg, raw)
    if row.status == guards.INVALID:
        raise Refused(f"the guard of {row.name} is invalid: {row.why}", FORMAT)
    return row


def do_replay(cfg: config.Config, args: argparse.Namespace) -> int:
    row = usable_row(cfg, args.id)
    result = guardreplayio.replay(cfg, row, args.days, args.samples)
    full = guardreplayio.days_of(cfg, None)
    print("\n".join(guardreplayio.lines(result, row.name, args.samples, full)))
    return 0


def do_measure(cfg: config.Config, args: argparse.Namespace) -> int:
    row = usable_row(cfg, args.id)
    span = args.days or MEASURE_DAYS
    print("\n".join(guardreplayio.measured_lines(guardreplayio.measure(cfg, row, span), row, span)))
    return 0


def do_accept(cfg: config.Config, args: argparse.Namespace) -> int:
    seg = write.guard(cfg)
    row = usable_row(cfg, args.id)
    if row.status == guards.ACTIVE:
        print(f"Juno: {row.name} is already active; nothing changed")
        return 0
    require_consent(cfg, seg, row, candidates.guard_id(row.name, guards.sha(row.pattern)))
    make_active(cfg, row, args.days)
    return 0


def require_consent(cfg: config.Config, seg: Segment, row: guards.Row, cid: str) -> None:
    """The user accepted the guard, named by the pitfall's id or the pending item's, and did not
    take it back since (`guardconsent`)."""
    ids, preset = (row.name[len(topics.PITFALL_PREFIX) :], cid), write.preset(cfg)
    if not any(write.chosen(cfg, seg, i) for i in ids):
        raise Refused(
            f"the user did not choose {row.name} in this segment: its id must appear in a prompt "
            "the user typed or an AskUserQuestion answer the user chose; ask with AskUserQuestion, "
            f"one option being `{cid} \u00b7 Accept the guard`",
            EVIDENCE,
        )
    if not guardconsent.agreed(guardconsent.in_order(seg), guardconsent.guard(ids), preset):
        raise Refused(
            f"what the user said about {row.name} in this segment does not plainly accept it, or "
            "they took it back since; ask with AskUserQuestion, one option being "
            f"`{cid} \u00b7 Accept the guard`",
            EVIDENCE,
        )


def make_active(cfg: config.Config, row: guards.Row, days: int | None = None) -> None:
    result = guardreplayio.accept(cfg, row, days)
    guardpropose.settle(cfg, row)
    print(accepted(row, result))


def accept_items(cfg: config.Config, ids: list[str]) -> int:
    """`juno rule accept` for pending guard proposals: the same replay and limits."""
    seg = write.guard(cfg)
    items = queues.pending_by_id(queues.read(cfg, queues.RULES), queues.RULES, ids)
    write.require_chosen(cfg, seg, items)
    for item in items:
        row = usable_row(cfg, str(item.get("pitfall")))
        require_consent(cfg, seg, row, str(item["id"]))
        if guards.sha(row.pattern) != item.get("sha"):
            raise Refused(
                f"the guard of {row.name} changed since {item['id']} was queued", CONFLICT
            )
        make_active(cfg, row)
    return 0


def accepted(row: guards.Row, result: guardreplayio.Result) -> str:
    failed, succeeded = result.counts["failed"], result.counts["succeeded"]
    read = f"the last {result.days} days"
    if result.partial:
        read += f" ({result.partial}; the last {result.whole_days} days completely)"
    return (
        f"Juno: guard {row.name} is active: it matched {failed} failed and {succeeded} successful "
        f"commands in {read}. It denies a matching command once; "
        f"`juno guard off {row.name}` turns it off"
    )


ACTIONS = {
    "list": do_list,
    "off": do_off,
    "replay": do_replay,
    "accept": do_accept,
    "measure": do_measure,
}


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return write.execute(args, env, lambda cfg: ACTIONS[args.action](cfg, args))
