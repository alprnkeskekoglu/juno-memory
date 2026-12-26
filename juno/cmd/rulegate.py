"""Rule verbs through the write gate (upstream #1182).

`rule add|change|remove|move|triggers` write each file with `gate.commit`, so every one takes a
write id that `juno undo` reverts; the second file of a verb (the old line kept in the rule
history, the source file of a move) is linked to the first and reverted with it. The user's quote
is the evidence, as for `rule pin`. Rule writes are not counted by `run_max` and skip the
model-text check, as before: a rule is the user's own words, checked by the quote.
"""

import os

from juno import config
from juno.adapters import fs, gate
from juno.cmd import write
from juno.core import rulehistory
from juno.core.ledger import Segment
from juno.core.vaultfmt import RuleEntry


def commit(
    cfg: config.Config,
    seg: Segment,
    verb: str,
    rel: str,
    text: str,
    quote: str,
    link: str | None = None,
    extra: dict[str, object] | None = None,
    delete: bool = False,
) -> gate.Result:
    more = {**(extra or {}), **({"link": link} if link else {})}
    return gate.commit(
        cfg,
        seg,
        f"rule-{verb}",
        rel,
        text,
        quote,
        extra=more or None,
        delete=delete,
        run_cap=False,
        model_check=False,
    )


def keep(
    cfg: config.Config,
    seg: Segment,
    parent: gate.Result,
    what: str,
    index: int,
    entry: RuleEntry,
    quote: str,
) -> None:
    """Append the old line of rule `index` to the rule history, linked to the rule write."""
    old = rulehistory.line(write.today(), what, parent.rel, index, str(parent.id), entry.line)
    append(cfg, seg, parent, [old], quote)


def append(
    cfg: config.Config, seg: Segment, parent: gate.Result, entries: list[str], quote: str
) -> None:
    """Add lines to the rule history in one write linked to `parent`. The file is made with its
    header outside the gate first, so the first history line is an edit, not a created file a
    later line would keep `juno undo` from reverting."""
    rel = rulehistory.HISTORY
    path = gate.vault_file(cfg, rel)
    if not os.path.exists(path):
        fs.atomic_write(path, rulehistory.HEADER.encode("utf-8"))
    text = gate.read(cfg, rel)
    for entry in entries:
        text = rulehistory.appended(text, entry)
    commit(cfg, seg, "history", rel, text, quote, link=parent.id)


def note(res: gate.Result) -> str:
    return f" (write {res.id}; revert with `juno undo {res.id}`)" if res.id else ""
