"""Doctor checks for trigger matching (#36): files that are never found, items fired most."""

import shlex
from collections.abc import Callable, Collection, Mapping

from juno.core import firelive, mdscan, topics, vaultfmt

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
    for number, line in enumerate(mdscan.rows(text), 1):
        found = topics.pitfall_line(line, preset) if line.startswith("- ") else None
        if found and topics.pitfall_name(found["text"], preset) == name:
            return number, line, list(found["triggers"])
    return None


WORDS = '"<your words>"'
OPEN_LIST = '"<more specific triggers>"'


def triggers_command(name: str, value: str) -> str:
    """The verb that sets the triggers of a knowledge file or rule topic, or ""."""
    if name.startswith(topics.KNOWLEDGE_PREFIX):
        rel = f"knowledge/{name[len(topics.KNOWLEDGE_PREFIX) :]}.md"
        return f"juno knowledge triggers {rel} --set {value} --evidence {WORDS}"
    if name.startswith("topic-"):
        scope = shlex.quote("topic:" + name[len("topic-") :])
        return f"juno rule triggers --scope {scope} --set {value} --quote {WORDS}"
    return ""


def fix_command(name: str, read: Callable[[str], str], preset: str, rest: list[str] | None) -> str:
    """`juno fix` on the line that holds the triggers of a pitfall or a procedure; without `rest`
    the user fills in the new list."""
    shown = ", ".join(rest) if rest else "<more specific triggers>"
    if name.startswith(topics.PITFALL_PREFIX):
        found = pitfall_at(name, read(topics.PITFALLS_FILE), preset)
        if found is None:
            return ""
        number, line, _ = found
        parts = line[2:].rstrip().split(" · ")
        parts[1] = "triggers: " + shown
        ref, was, new = f"{topics.PITFALLS_FILE}:{number}", parts[0][:40], " · ".join(parts)
    else:
        rel = firelive.item_file(name)
        lines = mdscan.rows(read(rel))
        # `juno fix` takes the items of a list written one per line along with its first line.
        at = next((i for i, x in enumerate(lines) if topics.TRIGGERS_RE.match(x)), None)
        if at is None:
            return ""
        ref, was, new = f"{rel}:{at + 1}", lines[at][:40], f"triggers: [{shown}]"
    return f"juno fix {ref} --was {shlex.quote(was)} --evidence {WORDS} {shlex.quote(new)}"


def narrow_command(
    name: str,
    trigger: str,
    read: Callable[[str], str],
    preset: str = "none",
    weak: Collection[str] = (),
    stoplist: Collection[str] = (),
) -> str:
    """A ready-to-run `juno` command that takes `trigger` out of a noisy item's triggers, and for
    a knowledge file also every trigger in `weak` (those that fired with only generic company,
    #80), or "" when no usable trigger would be left (the verbs refuse a list of generic words)."""
    current = firelive.current_triggers(name, read, preset) or []
    drop = {trigger, *weak} if name.startswith(topics.KNOWLEDGE_PREFIX) else {trigger}
    rest = [t for t in current if t not in drop]
    if trigger not in current or not rest or topics.triggers_problem(rest, stoplist):
        return ""
    value = shlex.quote(", ".join(rest))
    if value.startswith("-"):
        value = f"={value}"  # argparse reads a lone `--flag` value as an option
    found = triggers_command(name, value) or fix_command(name, read, preset, rest)
    return found.replace("--set =", "--set=")


def open_command(name: str, read: Callable[[str], str], preset: str = "none") -> str:
    """The same verb with the new list left to the user: no trigger is good enough to propose."""
    return triggers_command(name, OPEN_LIST) or fix_command(name, read, preset, None)


def noisy(
    found: list[tuple[str, int, str]], threshold: int, commands: Mapping[str, str] | None = None
) -> list[Check]:
    """`found` counts only the fires that still speak about the item (`core/firelive.py`)."""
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
