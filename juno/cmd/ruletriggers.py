"""`juno rule triggers`: add triggers to a rule topic, or set its whole list (#123).

Both write through the gate like the other rule verbs, so each prints a write id `juno undo`
reverts; `--set` can drop triggers, so the old list goes to the rule history with it.

A rule without its trigger is never shown, so a trigger is changed on the user's words about it
only: a sentence that merely holds a trigger ("deploy the service now") is no order to change it."""

import argparse
import os
import re

from juno import config
from juno.adapters import ledgerio
from juno.cmd import rulegate, write
from juno.cmd.rule import read, vault_path, vetted_triggers
from juno.cmd.write import Refused
from juno.core import fold, rulehistory, rulepolicy, topics, trigshape
from juno.core.errors import EVIDENCE, FORMAT, MISSING, USAGE
from juno.core.ledger import Segment

ABOUT_RE = re.compile(r"(?<![^\W_])(trigger|rules?(?![^\W_])|tetikle|kural)")
BREAK_RE = re.compile(r"[.!?;] ")


def named(text: str, triggers: list[str]) -> list[str]:
    return [t for t in triggers if trigshape.pattern(t).search(text)]


def orders(text: str, old: list[str], new: list[str], whole: bool) -> bool:
    """Whether the folded text names the change: every trigger that comes or goes, or the whole
    new list and none of those that go; one that comes for `--add`."""
    come, gone = [t for t in new if t not in old], [t for t in old if t not in new]
    if not whole:
        return bool(named(text, come))
    return named(text, come + gone) == come + gone or (
        named(text, new) == new and not named(text, gone)
    )


def sentence(text: str, quote: str) -> str:
    """The whole sentences of the text the quote is a part of: "to: a" out of "to: a, b" says
    something else."""
    at = text.index(quote)
    start = max((m.end() for m in BREAK_RE.finditer(text, 0, at)), default=0)
    stop = BREAK_RE.search(text, at + len(quote) - 1)
    return text[start : stop.start() if stop else len(text)]


def check_order(
    cfg: config.Config, seg: Segment, quote: str, old: list[str], new: list[str], whole: bool
) -> None:
    """The quote is typed words about the triggers that name the change, or a part of an option
    the user chose that shows it."""
    preset = write.preset(cfg)
    write.match_quote(cfg, seg, quote, quote)
    folded = fold.fold(quote, preset)
    for typed, texts in ((True, seg.prompts.values()), (False, seg.answers.values())):
        for text in (fold.fold(x, preset) for x in texts):
            if folded not in text or not orders(sentence(text, folded), old, new, whole):
                continue
            if not typed or ABOUT_RE.search(fold.ascii_fold(quote, preset)):
                return
    raise Refused(
        "the quote does not ask for these triggers: it must speak about the triggers or the rule "
        "and name each one that comes or goes. Ask the user with AskUserQuestion, with an option "
        f"labelled `Set the triggers to: {', '.join(new)}`, and quote that option",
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
    asked = vetted_triggers(cfg, raw) or ""
    given = rulepolicy.clean_triggers(asked, preset)
    if len(given) > topics.MAX_TRIGGERS:
        raise Refused(f"{len(given)} triggers (cap {topics.MAX_TRIGGERS})", FORMAT)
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
        triggers = (
            given if whole else rulepolicy.topic_triggers(scope.name, text, asked, preset) or []
        )
        if set(triggers) == set(old):
            print(f"Juno: {scope.relpath} already has these triggers; nothing written")
            return 0
        check_order(cfg, seg, quote, old, triggers, whole)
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
