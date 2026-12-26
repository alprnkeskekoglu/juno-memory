"""`archive/decayed/forgotten-<month>.md`: where a line that leaves the vault is kept. A line of a
private file goes to `forgotten-private-<month>.md`, itself `visibility: private`: no search shows
it, `--archive` included."""

import os
import time
from collections import Counter

from juno import config
from juno.adapters import fs, gate
from juno.core import itemblock, mdscan, vaultfmt, writegate
from juno.core.ledger import Segment

ARCHIVE = "archive/decayed/forgotten-{month}.md"
HEADER = "# Forgotten lines\n\n"
PRIVATE = "private-"
PRIVATE_HEADER = "---\nvisibility: private\n---\n\n" + HEADER


def private(text: str) -> bool:
    return vaultfmt.is_private(vaultfmt.parse_frontmatter(text)[0])


def path_now(hidden: bool = False) -> str:
    return ARCHIVE.format(month=(PRIVATE if hidden else "") + time.strftime("%Y-%m"))


def header(rel: str) -> str:
    return PRIVATE_HEADER if f"-{PRIVATE}" in rel else HEADER


def appended(text: str, entries: list[str], rel: str = "") -> str:
    return writegate.join([*mdscan.rows(text or header(rel)), *entries])


def header_only(rel: str, text: str) -> bool:
    """A month file an undo left with nothing but its heading: the undo takes it away."""
    prefix = ARCHIVE.partition("{")[0]
    return rel.startswith(prefix) and text.strip() == header(rel).strip()


def keep(
    cfg: config.Config,
    seg: Segment,
    verb: str,
    entries: list[str],
    evidence: str,
    link: str | None,
    extra: dict[str, object] | None = None,
    engine: bool = False,
    refresh: bool = True,
    hidden: bool = False,
) -> gate.Result:
    """Append the lines in one write linked to the write that took them out. The month file is
    made with its heading outside the gate first: as a file the first line created, a second
    line of the month would keep `juno undo` from reverting the first. It never counts against
    `run_max`, and its text was in the vault already: refused here, the line would be out of its
    file and in no archive. `hidden`: the lines come from a private file."""
    rel = path_now(hidden)
    path = gate.vault_file(cfg, rel)
    if not os.path.exists(path):
        fs.atomic_write(path, header(rel).encode("utf-8"))
    return gate.commit(
        cfg,
        seg,
        verb,
        rel,
        appended(gate.read(cfg, rel), entries, rel),
        evidence,
        extra={**(extra or {}), "link": link},
        engine=engine,
        run_cap=False,
        refresh=refresh,
        model_check=False,
    )


def closed(
    cfg: config.Config, seg: Segment, item: list[str], evidence: str, link: str | None
) -> None:
    """The archive entry of a closed thread that somebody wrote more lines below; a line alone is
    in the message only, as before."""
    if len(item) > 1:
        tail = f" · closed {time.strftime('%Y-%m-%d')} · from threads.md" + f" · {link}" * bool(
            link
        )
        entry = itemblock.stamped("\n".join(item).rstrip("\n"), tail)
        keep(cfg, seg, "close-archive", [entry], evidence, link)


def whole(text: str, lines: list[str]) -> list[str]:
    """The items of `text` that begin with these lines, each with all that belongs to it."""
    found = itemblock.Items(mdscan.rows(text))
    items: dict[str, str] = {}
    for at in found.bullets():
        items.setdefault(
            found.lines[at], "\n".join(found.lines[slice(*found.span(at))]).rstrip("\n")
        )
    return [items.get(line, line) for line in lines]


def replaced(
    cfg: config.Config,
    seg: Segment,
    res: gate.Result,
    old: str,
    new: str,
    evidence: str,
    extra: dict[str, object] | None = None,
    engine: bool = False,
) -> list[str]:
    """The bullets of `old` whose text the write `res` took out of the file, put in the archive as
    `juno forget` does and undone with it. A line that only got another date or trigger is still
    there. The entry holds the whole item: the lines below it may stay under the new words."""
    if not res.changed:
        return []
    before, after = (
        [x for x in mdscan.live_rows(text) if x.startswith("- ")] for text in (old, new)
    )
    said = {writegate.claim(line) for line in after}
    gone = [x for x in (Counter(before) - Counter(after)) if writegate.claim(x) not in said]
    if gone:
        tail = f" · replaced {time.strftime('%Y-%m-%d')} · from {res.rel} · {res.id}"
        kept = [itemblock.stamped(x, tail) for x in whole(old, gone)]
        hidden = private(old)
        keep(cfg, seg, "replace-archive", kept, evidence, res.id, extra, engine, not engine, hidden)
    return gone
