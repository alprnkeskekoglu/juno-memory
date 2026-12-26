"""Doctor: knowledge and rule files without a content line (#124)."""

from collections.abc import Mapping

from juno.core import vaultfmt
from juno.core.doctor_vault import Check

MIGRATE_HINT = "juno migrate --empty"


def checks(found: Mapping[str, str]) -> list[Check]:
    """`found` maps each empty file to its text; a private one is counted, not named."""
    if not found:
        return [("PASS", "empty files", "every knowledge and rule file has a content line")]
    hidden = {
        r for r, text in found.items() if vaultfmt.is_private(vaultfmt.parse_frontmatter(text)[0])
    }
    out: list[Check] = [
        (
            "WARN",
            "empty files",
            f"{rel} has no content line but can still match a call; `{MIGRATE_HINT}` archives it",
        )
        for rel in sorted(set(found) - hidden)
    ]
    if hidden:
        out.append(
            (
                "WARN",
                "empty files",
                f"{len(hidden)} private knowledge files have no content line; "
                f"`{MIGRATE_HINT}` archives them",
            )
        )
    return out
