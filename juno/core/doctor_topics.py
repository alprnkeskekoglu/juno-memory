"""Doctor checks for trigger matching (#36): files that are never found, items fired most."""

import shlex
from collections.abc import Callable, Collection, Mapping

from juno.core import topics, vaultfmt

Check = tuple[str, str, str]


def untriggered(files: Mapping[str, str], preset: str = "none") -> list[Check]:
    """A knowledge file without triggers is never injected by a matching call."""
    out: list[Check] = []
    for name, text in sorted(files.items()):
        fields, _ = vaultfmt.parse_frontmatter(text)
        if vaultfmt.is_archived(fields) or vaultfmt.is_private(fields):
            continue
        if not topics.KNOWLEDGE_RE.match(name) or topics.field_list(fields.get("triggers"), preset):
            continue
        out.append(
            (
                "WARN",
                "knowledge",
                f"knowledge/{name} has no triggers: a matching call never injects it; the "
                "session-end run proposes some after a session reads it, `juno triggers propose` "
                "queues proposals (pending until you accept them) for every such file, or add a "
                "`triggers:` line to its front matter",
            )
        )
    return out


def most_fired(top: list[tuple[str, int]]) -> list[Check]:
    if not top:
        return []
    shown = ", ".join(f"{name} ({count})" for name, count in top)
    return [("INFO", "topics", f"most injected in the last 7 days: {shown}")]


def pitfall_at(name: str, text: str, preset: str) -> tuple[int, str, list[str]] | None:
    """(line number, line, triggers) of the pitfall whose fire name is `name`."""
    for number, line in enumerate(text.splitlines(), 1):
        found = topics.pitfall_line(line, preset) if line.startswith("- ") else None
        if found and topics.pitfall_name(found["text"], preset) == name:
            return number, line, list(found["triggers"])
    return None


def current_triggers(
    name: str, read: Callable[[str], str], preset: str = "none"
) -> list[str] | None:
    """The triggers a knowledge file or pitfall has now; None for another kind or one not found."""
    if name.startswith("knowledge-"):
        text = read(f"knowledge/{name[len('knowledge-') :]}.md")
        fields, _ = vaultfmt.parse_frontmatter(text)
        return topics.field_list(fields.get("triggers"), preset) if text else None
    if name.startswith(topics.PITFALL_PREFIX):
        found = pitfall_at(name, read("pitfalls.md"), preset)
        return found[2] if found else None
    return None


def narrow_command(
    name: str,
    trigger: str,
    read: Callable[[str], str],
    preset: str = "none",
    weak: Collection[str] = (),
) -> str:
    """A ready-to-run `juno` command that takes `trigger` out of a noisy file's triggers, and
    for a knowledge file also every trigger in `weak` (those that fired with only generic
    company, #80), or "" when the file kind has no such verb (topic rules, procedures) or no
    other trigger is left."""
    current = current_triggers(name, read, preset) if trigger else None
    drop = {trigger, *weak} if name.startswith("knowledge-") else {trigger}
    rest = [t for t in current or [] if t not in drop]
    if not rest:
        return ""
    if name.startswith("knowledge-"):
        rel = f"knowledge/{name[len('knowledge-') :]}.md"
        return (
            f"juno knowledge triggers {rel} --set {shlex.quote(', '.join(rest))} "
            '--evidence "<your words>"'
        )
    found = pitfall_at(name, read("pitfalls.md"), preset)
    if found is None:
        return ""
    number, line, _ = found
    parts = line[2:].rstrip().split(" · ")
    parts[1] = "triggers: " + ", ".join(rest)
    return (
        f"juno fix pitfalls.md:{number} --was {shlex.quote(parts[0][:40])} "
        f'--evidence "<your words>" {shlex.quote(" · ".join(parts))}'
    )


def still_noisy(
    found: list[tuple[str, int, str]], read: Callable[[str], str], preset: str = "none"
) -> list[tuple[str, int, str]]:
    """Drop the items whose most frequent trigger has since been removed: their fires are past."""
    out: list[tuple[str, int, str]] = []
    for name, count, trigger in found:
        current = current_triggers(name, read, preset) if trigger else None
        if current is None or trigger in current:
            out.append((name, count, trigger))
    return out


def noisy(
    found: list[tuple[str, int, str]], threshold: int, commands: Mapping[str, str] | None = None
) -> list[Check]:
    return [
        (
            "WARN",
            "topics",
            f"{name} was injected {count} times in the last 7 days (over {threshold})"
            + (
                f"; most frequent trigger: {trigger}"
                if trigger
                else "; its fires predate trigger logging"
            )
            + (
                f"; narrow it: {(commands or {})[name]}"
                if (commands or {}).get(name)
                else "; narrow its triggers"
            ),
        )
        for name, count, trigger in found
    ]
