"""`juno judge` (#125): check the session-end judge by hand. `list` shows judged injections
without the judge's answer, `label` stores what the user says about them, `status` prints the
precision that decides whether muting may be on."""

import argparse
import time
from collections.abc import Mapping

from juno import config
from juno.adapters import judgeio, judgeview, usageio
from juno.cmd import gateio, write
from juno.core import judge, judgereport
from juno.core.errors import BUSY, EVIDENCE, FORMAT, MISSING, Refused

LISTED = 10


def add_arguments(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="action", required=True)
    listing = sub.add_parser("list", help="injections to label, without the judge's answer")
    listing.add_argument("--limit", type=int, default=LISTED)
    label = sub.add_parser("label", help="store the user's answers")
    label.add_argument("labels", nargs="+", help=f"<id>=<{'|'.join(judge.VERDICTS)}>")
    status = sub.add_parser("status", help="precision over the labels, muted items")
    for each in (listing, label, status):
        each.add_argument("--json", action="store_true")


def parse(raw: list[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for part in raw:
        key, _, word = part.partition("=")
        if word not in judge.VERDICTS:
            raise Refused(f"{part!r} is not <id>=<{'|'.join(judge.VERDICTS)}>", FORMAT)
        found[key.strip()] = word
    return found


def do_label(cfg: config.Config, args: argparse.Namespace) -> int:
    seg = write.guard(cfg)
    wanted = parse(args.labels)
    rows = judgeview.judged_rows(cfg)
    unknown = [i for i in wanted if i not in rows]
    if unknown:
        raise Refused(f"no judgement {', '.join(unknown)}; see `juno judge list`", MISSING)
    said = [judge.typed_labels(text) for _, text in seg.quote_sources()]
    untyped = [f"{i}={word}" for i, word in wanted.items() if word not in (s.get(i) for s in said)]
    if untyped:
        raise Refused(
            f"the user did not label {', '.join(untyped)} in this segment: only the user's own "
            "answer counts, so each id must stand with its word in a prompt they typed or an "
            f"answer they chose, as in `{next(iter(wanted))} used` or `... not relevant`",
            EVIDENCE,
        )
    now = time.time()
    try:
        labels = judgeio.add_labels(
            cfg,
            {
                i: {"judge": usageio.JUDGED[rows[i]["ev"]], "label": word, "t": now}
                | {"item": rows[i]["item"]}
                for i, word in wanted.items()
            },
        )
    except TimeoutError:
        raise Refused("the judge's state is locked; retry in a moment", BUSY) from None
    line = judge.precision_line(labels)
    write.emit(args, {"labelled": len(wanted), "precision": line}, f"Juno: {line}")
    return 0


def do_list(cfg: config.Config, args: argparse.Namespace) -> int:
    rows = judgeview.unlabelled(cfg, max(args.limit, 1))
    lines = [
        f"{r['id']} · {time.strftime('%Y-%m-%d %H:%M', time.localtime(r['t']))} · card "
        f"{r['sid8']} · trigger: {r['trigger'] or '-'}\n    {r['rel']}: {r['text']}"
        for r in rows
    ]
    ask = "Did it help in that session? used, not_relevant or contradicted, one per id:"
    write.emit(args, rows, "\n".join([ask, *lines]) if rows else "Juno: nothing to label")
    return 0


def do_status(cfg: config.Config, args: argparse.Namespace) -> int:
    view = judgeview.state(cfg, {})
    on = "on" if judgeio.muting(cfg) else "off"
    text = "\n".join([f"muting is {on} ([judge] mute)", *judgereport.state_lines(view)])
    write.emit(args, {"muting": judgeio.muting(cfg), **view}, text)
    return 0


ACTIONS = {"list": do_list, "label": do_label, "status": do_status}


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return gateio.run_verb(args, env, ACTIONS[args.action])
