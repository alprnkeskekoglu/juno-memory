"""The procedures a new one is compared with (#82): every live file as `procmatch.Proc`, and the
archived ones apart, with why each was set aside."""

import os
from collections.abc import Iterator

from juno import config
from juno.adapters import store
from juno.core import procarchive, proccurate, procfmt, procmatch, procrun, vaultfmt
from juno.core.textchecks import as_list


def files(cfg: config.Config) -> Iterator[tuple[str, vaultfmt.Fields, str]]:
    """slug, front matter and body of every procedure file, in name order."""
    folder = os.path.join(cfg.vault, "procedures")
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".md"))
    except OSError:
        return
    for name in names:
        fields, body = vaultfmt.parse_frontmatter(store.read_text(os.path.join(folder, name)))
        yield name[:-3], fields, body


def proc_of(fields: vaultfmt.Fields, body: str) -> procmatch.Proc:
    return procmatch.Proc(
        [str(fields.get("title") or ""), *procrun.steps_of(body)],
        [str(r) for r in as_list(fields.get("repos"))],
        [str(t) for t in as_list(fields.get("triggers"))],
        str(fields.get("when") or ""),
    )


def pool(cfg: config.Config, skip: str = "") -> dict[str, procmatch.Proc]:
    """Title, steps, repos and triggers of every procedure but `skip` and the archived ones:
    nothing is merged with, or refused for, a file the user set aside. What the session-end run
    does with a copy of one is `archived`'s and `procarchive`'s business."""
    return {
        slug: proc_of(fields, body)
        for slug, fields, body in files(cfg)
        if slug != skip and not vaultfmt.is_archived(fields)
    }


def archived(cfg: config.Config) -> dict[str, procarchive.Archived]:
    return {
        slug: procarchive.Archived(
            proc_of(fields, body),
            procfmt.archived_reason(fields),
            str(fields.get(procfmt.COVERED_BY) or "").strip(),
            tuple(proccurate.missing(body)),
        )
        for slug, fields, body in files(cfg)
        if vaultfmt.is_archived(fields)
    }


def unexplained(cfg: config.Config) -> list[str]:
    """Archived files with no reason: archived before #82, so nobody said they are copies."""
    return [
        slug
        for slug, fields, _ in files(cfg)
        if vaultfmt.is_archived(fields) and not fields.get(procfmt.REASON)
    ]
