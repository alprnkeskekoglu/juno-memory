"""The procedures a new one is compared with (#82): every live file, as `procmatch.Proc`."""

import os

from juno import config
from juno.adapters import store
from juno.core import procmatch, procrun, vaultfmt
from juno.core.textchecks import as_list


def pool(cfg: config.Config, skip: str = "") -> dict[str, procmatch.Proc]:
    """Title, steps, repos and triggers of every procedure but `skip` and the archived ones: an
    archived copy is what the user set aside, so nothing is refused or merged in its name."""
    folder = os.path.join(cfg.vault, "procedures")
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".md"))
    except OSError:
        return {}
    out: dict[str, procmatch.Proc] = {}
    for name in names:
        if name[:-3] == skip:
            continue
        fields, body = vaultfmt.parse_frontmatter(store.read_text(os.path.join(folder, name)))
        if vaultfmt.is_archived(fields):
            continue
        texts = [str(fields.get("title") or ""), *procrun.steps_of(body)]
        repos = [str(r) for r in as_list(fields.get("repos"))]
        triggers = [str(t) for t in as_list(fields.get("triggers"))]
        out[name[:-3]] = procmatch.Proc(texts, repos, triggers)
    return out
