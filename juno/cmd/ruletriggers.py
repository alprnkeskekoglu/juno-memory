"""`juno rule triggers`: add triggers to a rule topic, or set its whole list (#123).

Both write through the gate like the other rule verbs, so each prints a write id `juno undo`
reverts; `--set` can drop triggers, so the old list goes to the rule history with it.

A rule without its trigger is never shown, so a trigger is changed on the user's order for it only
(`core/triggerorder.py`)."""

import argparse
import os

from juno import config
from juno.adapters import ledgerio
from juno.cmd import rulegate, write
from juno.cmd.rule import read, vault_path, vetted_triggers
from juno.cmd.write import Refused
from juno.core import fold, rulehistory, rulepolicy, topics, triggerorder
from juno.core.errors import EVIDENCE, FORMAT, MISSING, USAGE
from juno.core.ledger import Segment


def check_order(
    cfg: config.Config,
    seg: Segment,
    quote: str,
    old: list[str],
    new: list[str],
    left: list[str],
    topic: str,
) -> None:
    """The quote is a part of an order for this change, typed or chosen (`triggerorder`)."""
    preset = write.preset(cfg)
    write.match_quote(cfg, seg, quote, quote)
    folded = fold.fold(quote, preset)
    sources = [fold.fold(text, preset) for _, text in seg.quote_sources()]
    if any(
        folded in text and triggerorder.orders(text, folded, old, new, left, topic)
        for text in sources
    ):
        return
    raise Refused(
        "the quote does not order this change of the triggers, or says more than that. These words "
        f"do, as a sentence of their own: `{triggerorder.option(new)}`. Ask the user with "
        "AskUserQuestion, with an option labelled so, and quote that option",
        EVIDENCE,
    )


def do(cfg: config.Config, args: argparse.Namespace) -> int:
    seg = write.guard(cfg)
    scope = rulepolicy.parse_scope(args.scope)
    if not scope.name.startswith("topic:"):
        raise Refused("triggers belong to topic:<slug> scopes only", USAGE)
    preset = write.preset(cfg)
    whole = args.set is not None
    raw = args.set if whole else args.add
    if whole and not topics.split_triggers(raw, preset):
        raise Refused(
            f"--set is empty: a topic without triggers would hide its rules; drop them with "
            f"`juno rule remove --scope {scope.name}`",
            FORMAT,
        )
    quote = write.clean_line(cfg, fold.nfc(args.quote), "quote")
    with write.locked(cfg):
        found = os.path.exists(vault_path(cfg, scope.relpath))
        text = read(cfg, scope.relpath)
        old = topics.file_triggers(text, preset)
        if not found:
            raise Refused(
                f"{scope.relpath} does not exist; create it with "
                f"`juno rule add --scope {scope.name} --triggers ...`",
                MISSING,
            )
        asked = vetted_triggers(cfg, raw, old) or ""
        given = rulepolicy.clean_triggers(asked, preset)
        if len(given) > topics.MAX_TRIGGERS:
            raise Refused(f"{len(given)} triggers (cap {topics.MAX_TRIGGERS})", FORMAT)
        triggers = (
            given if whole else rulepolicy.topic_triggers(scope.name, text, asked, preset) or []
        )
        if set(triggers) == set(old):
            print(f"Juno: {scope.relpath} already has these triggers; nothing written")
            return 0
        left = [t for t in topics.split_triggers(raw, preset) if t not in triggers]
        check_order(cfg, seg, quote, old, triggers, left, scope.name.partition(":")[2])
        new = topics.set_triggers(text, scope.name, triggers)
        res = rulegate.commit(cfg, seg, "triggers", scope.relpath, new, quote)
        if whole:
            kept = rulehistory.triggers_line(write.today(), scope.relpath, str(res.id), old)
            rulegate.append(cfg, seg, res, [kept], quote)
    ledgerio.record(cfg, seg, {"ev": "rule_triggers", "scope": scope.name})
    print(f"Juno: triggers of {scope.relpath}{rulegate.note(res)}: {', '.join(triggers)}")
    if whole:
        print(f"Juno: the old list is kept in {rulehistory.HISTORY}")
    return 0
