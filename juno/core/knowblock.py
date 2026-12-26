"""The block a matched knowledge file injects: its title and a few of its lines."""

from collections.abc import Collection, Mapping

from juno.core import linekey, vaultfmt
from juno.core.inject import neutralize
from juno.core.procblock import short
from juno.core.view import VaultView

SUMMARY_LINES = 2


def shown_line(line: str, marks: Mapping[str, str] | None) -> str:
    mark = marks.get(linekey.key(line)) if marks else ""
    return neutralize(short(line)) + (f" ({mark})" if mark else "")


def knowledge_block(
    view: VaultView,
    relpath: str,
    found: Collection[str] = (),
    marks: Mapping[str, str] | None = None,
) -> str:
    """`found`: the triggers that matched the call; `marks`: line key (`core/linekey`) -> the
    suffix of a doubtful line."""
    text = view.read(relpath)
    if view.hidden(relpath, text):
        return ""
    fields, body = vaultfmt.parse_frontmatter(text)
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    title = str(fields.get("title") or "").strip()
    if not title:
        title = next((ln[2:].strip() for ln in lines if ln.startswith("# ")), "")
    title = title or relpath.rsplit("/", 1)[-1][:-3]
    summary = fields.get("summary")
    if isinstance(summary, str) and summary.strip():
        picked = [summary]
    else:
        picked = [ln for ln in lines if not ln.startswith("#") and not ln.startswith("Links:")][
            :SUMMARY_LINES
        ]
    head = f"[Knowledge · {relpath}{view.stale_mark(relpath)}] {neutralize(short(title))}"
    return "\n".join([head] + [shown_line(p, marks) for p in picked])
