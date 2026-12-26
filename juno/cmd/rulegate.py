"""Rule verbs through the write gate (upstream #1182).

`rule add|change|remove|move|triggers` write each file with `gate.commit`, so every one takes a
write id that `juno undo` reverts; the second file of a verb (the old line kept in the rule
history, the source file of a move) is linked to the first and reverted with it. The user's quote
is the evidence, as for `rule pin`. Rule writes are not counted by `run_max` and skip the
model-text check, as before: a rule is the user's own words, checked by the quote.
"""

import os

from juno import config
from juno.adapters import forgotten, fs, gate, writelog
from juno.cmd import write
from juno.core import dupcand, emptyfile, ruledup, rulehistory, topics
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
    more: list[str] | None = None,
) -> None:
    """Append the old line of rule `index` to the rule history, linked to the rule write; `more`
    are lines the same write adds."""
    old = rulehistory.line(write.today(), what, parent.rel, index, str(parent.id), entry.line)
    append(cfg, seg, parent, [old, *(more or [])], quote)


def left_file(cfg: config.Config, rel: str, text: str, wid: str | None) -> list[str]:
    """The history line of a rule file that went with its last rule, with its triggers (#124);
    empty while the file is there. `text` is what the file held before; the history gets what it
    held beside the rule, unless the file is private."""
    if gate.read(cfg, rel):
        return []
    found = topics.file_triggers(text, write.preset(cfg))
    row = next((r for r in reversed(writelog.read(cfg)) if r.get("file") == rel), {})
    left = "" if forgotten.private(text) else str(row.get("left") or "")
    return [rulehistory.file_line(write.today(), rel, str(wid), found, emptyfile.whole(left))]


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


def apart(
    cfg: config.Config, seg: Segment, parent: gate.Result, before: str, rule: str, quote: str
) -> None:
    """Record that `rule` is another rule than those like it, as `juno fix --distinct` does, so
    that doctor does not list them; linked to the rule write."""
    alike = ruledup.alike(before, rule, write.preset(cfg), cfg.language_list("stopwords"))
    old = new = gate.read(cfg, dupcand.ACK_FILE)
    fields = {"t": write.today(), "evidence": quote}
    for text in alike:
        new = dupcand.add_acks(new, parent.rel, [text, rule], fields)
    if new != old:
        commit(cfg, seg, "distinct", dupcand.ACK_FILE, new, quote, link=parent.id)
