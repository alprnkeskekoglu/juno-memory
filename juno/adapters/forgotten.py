"""`archive/decayed/forgotten-<month>.md`: where a line that leaves the vault is kept."""

import os
import time

from juno import config
from juno.adapters import fs, gate
from juno.core import writegate
from juno.core.ledger import Segment

ARCHIVE = "archive/decayed/forgotten-{month}.md"
HEADER = "# Forgotten lines\n\n"


def path_now() -> str:
    return ARCHIVE.format(month=time.strftime("%Y-%m"))


def appended(text: str, entries: list[str]) -> str:
    return writegate.join([*(text or HEADER).splitlines(), *entries])


def header_only(rel: str, text: str) -> bool:
    """A month file an undo left with nothing but its heading: the undo takes it away."""
    prefix = ARCHIVE.partition("{")[0]
    return rel.startswith(prefix) and text.strip() == HEADER.strip()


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
) -> gate.Result:
    """Append the lines in one write linked to the write that took them out. The month file is
    made with its heading outside the gate first: as a file the first line created, a second
    line of the month would keep `juno undo` from reverting the first. It never counts against
    `run_max`: refused there, the line would be out of its file and in no archive."""
    rel = path_now()
    path = gate.vault_file(cfg, rel)
    if not os.path.exists(path):
        fs.atomic_write(path, HEADER.encode("utf-8"))
    return gate.commit(
        cfg,
        seg,
        verb,
        rel,
        appended(gate.read(cfg, rel), entries),
        evidence,
        extra={**(extra or {}), "link": link},
        engine=engine,
        run_cap=False,
        refresh=refresh,
    )
