"""`juno rule change` and `juno rule remove`: the verbs that take a rule line out of its file.

Both write through the gate (`rulegate`), so each prints a write id `juno undo` reverts, and
both keep the old line, with its date and source, in the rule history (`core/rulehistory.py`),
which is never injected (upstream #1182). A change to the opposite of the old rule (`Never X`
for `Always X`) is recorded as a reversal in the ledger event and the write row.
"""

import argparse
import os

from juno import config
from juno.adapters import ledgerio
from juno.cmd import rulegate, write
from juno.cmd.rule import caps_hit, drop_source, read, rule_text, vault_path
from juno.cmd.write import Refused
from juno.core import fold, ruledup, rulehistory, rulepolicy, topics
from juno.core.errors import CONFLICT, FORMAT
from juno.core.vaultfmt import set_pinned


def do_remove(cfg: config.Config, args: argparse.Namespace) -> int:
    seg = write.guard(cfg)
    scope = rulepolicy.parse_scope(args.scope)
    quote = write.clean_line(cfg, fold.nfc(args.quote), "quote")
    with write.locked(cfg):
        text = read(cfg, scope.relpath)
        entry = rulepolicy.entry_at(text, scope.relpath, args.index)
        rulepolicy.check_alone(text, entry.number, scope.relpath)
        write.match_quote(cfg, seg, quote, entry.text or entry.line)
        # a scoped file left without rules goes
        res = drop_source(cfg, seg, "remove", scope, text, entry, quote)
        more = rulegate.left_file(cfg, scope.relpath, text, res.id)
        rulegate.keep(cfg, seg, res, "removed", args.index, entry, quote, more)
        gone = not os.path.exists(vault_path(cfg, scope.relpath))
    ledgerio.record(cfg, seg, {"ev": "rule_removed", "scope": scope.name})
    print(f"Juno: rule removed from {scope.relpath}{rulegate.note(res)}:\n{entry.line}")
    print(f"Juno: the old line is kept in {rulehistory.HISTORY}")
    if gone:
        found = topics.file_triggers(text, write.preset(cfg))
        kept = f"; its triggers were: {', '.join(found)}" if found else ""
        print(f"Juno: {scope.relpath} had no rule left and was removed{kept}")
    return 0


def do_change(cfg: config.Config, args: argparse.Namespace) -> int:
    """Reword rule N in place (#86): the line keeps its place and pin mark, and takes the new
    text with the quote as its source; refused when the new text restates another rule."""
    seg = write.guard(cfg)
    scope = rulepolicy.parse_scope(args.scope)
    rule = rule_text(cfg, args.rule)
    quote = write.clean_line(cfg, fold.nfc(args.quote), "quote")
    pid = write.match_quote(cfg, seg, quote, rule)
    with write.locked(cfg):
        text = read(cfg, scope.relpath)
        entry = rulepolicy.entry_at(text, scope.relpath, args.index)
        if entry.text is None:
            raise Refused(
                f"rule {args.index} in {scope.relpath} is not a well-formed rule line", FORMAT
            )
        if entry.text == rule:
            print(f"Juno: rule {args.index} in {scope.relpath} already says this; nothing written")
            return 0
        if caps_hit(cfg, scope, text, rule, skip=args.index):
            raise Refused(
                f"another rule of {scope.relpath} already says this; remove rule {args.index} "
                "with `juno rule remove`",
                CONFLICT,
            )
        line = set_pinned(rulepolicy.rule_line(write.today(), rule, pid, quote), entry.pinned)
        stop = cfg.language_list("stopwords")
        reversal = ruledup.reverses(entry.text, rule, write.preset(cfg), stop)
        flag: dict[str, object] = {"reversal": True} if reversal else {}
        new = rulepolicy.replace_line(text, entry.number, line)
        res = rulegate.commit(cfg, seg, "change", scope.relpath, new, quote, extra=flag)
        rulegate.keep(
            cfg, seg, res, "reversed" if reversal else "changed", args.index, entry, quote
        )
    ledgerio.record(cfg, seg, {"ev": "rule_changed", "scope": scope.name, **flag})
    print(
        f"Juno: rule {args.index} changed in {scope.relpath}{rulegate.note(res)}:\n{entry.line}"
        f"\n->\n{line}"
    )
    said = "the new text reverses the old rule; " if reversal else ""
    print(f"Juno: {said}the old line is kept in {rulehistory.HISTORY}")
    return 0
