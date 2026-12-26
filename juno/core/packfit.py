"""Which `## Gotchas`-style profile lines a repo pack leaves out. Pure: renders the pack with the
current trim (positional; a ranked trim may keep other lines) and reads the section block back."""

import re
from collections.abc import Iterable

from juno.core import mdscan, packs, vaultfmt
from juno.core.inject import neutralize
from juno.core.packs import Caps
from juno.core.view import VaultView

HEADER_RE = re.compile(r"^\[[^\]\n]+ · [^\]\n]+\]$")


def kept_lines(pack: str, section: str, rel: str) -> set[str]:
    prefix = f"[{section} · {rel}"
    lines = mdscan.rows(pack)
    start = next((i for i, x in enumerate(lines) if x.startswith(prefix) and x.endswith("]")), None)
    if start is None:
        return set()
    body: set[str] = set()
    for line in lines[start + 1 :]:
        if HEADER_RE.match(line):
            break
        body.add(line)
    return body


def cut_items(
    view: VaultView, caps: Caps, repo: str, section: str, items: Iterable[str]
) -> list[str]:
    """Those of `items`, each one item of the section with all its lines, that the pack does not
    carry whole."""
    pack = packs.render_pack(view, caps, "repo", repo, packs.all_cards(view))
    kept = kept_lines(pack, section, f"projects/{repo}.md")
    return [x for x in items if any(y.strip() and neutralize(y) not in kept for y in x.split("\n"))]


def cut_lines(view: VaultView, caps: Caps, repo: str, section: str) -> list[str]:
    """The `- ` lines of `## section` of projects/<repo>.md that the pack does not carry, in
    file order (the positional cut drops the oldest first)."""
    rel = f"projects/{repo}.md"
    items = [
        x for x in mdscan.live_rows(vaultfmt.section(view.read(rel), section)) if x.startswith("- ")
    ]
    if not items:
        return []
    pack = packs.render_pack(view, caps, "repo", repo, packs.all_cards(view))
    kept = kept_lines(pack, section, rel)
    return [x for x in items if neutralize(x) not in kept]
