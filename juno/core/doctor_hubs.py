from collections.abc import Mapping
from dataclasses import dataclass

from juno.core import hubs, vaultfmt

Check = tuple[str, str, str]
SHOWN = 20
TICKET_DIR = "tasks/"


@dataclass(frozen=True)
class Counts:
    orphans: list[str]
    hub: list[str]
    unattributed: list[str]

    def as_json(self) -> dict[str, object]:
        return {
            "orphans": len(self.orphans),
            "orphans_hub": len(self.hub),
            "orphans_unattributed": len(self.unattributed),
        }


def visible_docs(files: Mapping[str, str], retired: set[str] | None) -> dict[str, str]:
    return {
        rel: text
        for rel, text in files.items()
        if rel.split("/", 1)[0] in hubs.MOC_FOLDERS
        and vaultfmt.hidden_reason(rel, text, retired) is None
    }


def ticket_owned(text: str, files: Mapping[str, str]) -> bool:
    fields, _ = vaultfmt.parse_frontmatter(text)
    return any(f"{TICKET_DIR}{key}.md" in files for key in vaultfmt.field_items(fields, "tickets"))


def counts(files: Mapping[str, str], orphans: list[str], retired: set[str] | None) -> Counts:
    """Which of the unlinked notes a repo hub lists or a ticket file owns. Hub links are not
    incoming links: the unlinked count stays what reasoned links leave."""
    listed: set[str] = set()
    for hub in hubs.build_hubs(visible_docs(files, retired), {}):
        listed |= hub.members()
    reached = [r for r in orphans if r in listed or ticket_owned(files[r], files)]
    return Counts(orphans, reached, [r for r in orphans if r not in reached])


def check(found: Counts) -> Check:
    shown = ", ".join(rel[:-3] for rel in found.unattributed[:SHOWN])
    more = len(found.unattributed) - SHOWN
    tail = f": {shown}" + (f", {more} more" if more > 0 else "") if shown else ""
    return (
        "INFO",
        "hubs",
        f"{len(found.hub)} of {len(found.orphans)} unlinked notes reach a repo or ticket hub; "
        f"{len(found.unattributed)} only a folder MOC{tail}",
    )


def stale_check(stale: bool) -> list[Check]:
    return [("INFO", "hubs", "stale; run juno digest")] if stale else []
