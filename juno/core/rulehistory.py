"""The rule lines `juno rule change` replaced and `juno rule remove` dropped (upstream #1182),
the topic trigger lists `juno rule triggers --set` replaced (#123), and the triggers of rule files
that left with their last rule (#124).

They go to one file, `archive/rules/history.md`. An `archive/` file is never injected
(`vaultfmt.NEVER_INJECTED_KINDS`), is not a rule file to `juno rule list`, the packs or doctor,
and `juno search --archive` finds it. Each line keeps the old rule line whole (date, text,
source, pin mark) after the day, what happened to it and the write id `juno undo` reverts.
"""

HISTORY = "archive/rules/history.md"
HEADER = (
    "# Rule history\n\n"
    "Rule lines replaced by `juno rule change` or dropped by `juno rule remove`, newest last. "
    "Never injected as rules; `juno undo <write id>` puts a line back.\n\n"
)


def line(day: str, what: str, relpath: str, index: int, wid: str, old: str) -> str:
    """`what` is `changed`, `reversed` (a change to the opposite) or `removed`."""
    return (
        f"- {day} · {what} rule {index} of {relpath} · write {wid} · was: {old.removeprefix('- ')}"
    )


def triggers_line(day: str, relpath: str, wid: str, old: list[str]) -> str:
    """The trigger list `juno rule triggers --set` replaced (#123)."""
    return f"- {day} · set triggers of {relpath} · write {wid} · was: {', '.join(old) or 'none'}"


def file_line(day: str, relpath: str, wid: str, triggers: list[str], text: str = "") -> str:
    """A rule file that left the vault with its last rule (#124): the triggers it had, and `text`,
    what it still held, as a JSON string."""
    by = f"write {wid} · " if wid else ""
    said = f"- {day} · removed file {relpath} · {by}triggers: {', '.join(triggers) or 'none'}"
    return said + (f" · file: {text}" if text else "")


def appended(text: str, entry: str) -> str:
    body = text or HEADER
    if not body.endswith("\n"):
        body += "\n"
    return body + entry + "\n"
