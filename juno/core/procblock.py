"""The block a fired procedure injects: its steps, or a pointer to the skill that holds them.

A procedure exported as a model-invocable skill whose text is current is injected as a pointer
to that skill (#72): the skill is then the single copy of the steps, and calling it is how the
run gets recorded as a skill use. Every other procedure, and any procedure a subagent gets,
injects its numbered steps as before.
"""

import re

from juno.core import procfmt, vaultfmt
from juno.core.inject import neutralize
from juno.core.view import VaultView

PROCEDURE_BLOCK_CHARS = 600
STEP_RE = re.compile(r"^\d+\. ")
SUMMARY_CHARS = 240


def short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= SUMMARY_CHARS else text[: SUMMARY_CHARS - 1].rstrip() + "…"


def head(relpath: str, fields: vaultfmt.Fields) -> str:
    title = str(fields.get("title") or "").strip() or relpath.rsplit("/", 1)[-1][:-3]
    return f"[Procedure · {relpath}] {neutralize(short(title))}"


def procedure_block(view: VaultView, relpath: str) -> str:
    text = view.read(relpath)
    if view.hidden(relpath, text):
        return ""
    fields, body = vaultfmt.parse_frontmatter(text)
    lines = [head(relpath, fields)]
    used = len(lines[0])
    for line in body.splitlines():
        step = neutralize(line.strip())
        if not STEP_RE.match(step):
            continue
        if used + len(step) + 1 > PROCEDURE_BLOCK_CHARS:
            break
        lines.append(step)
        used += len(step) + 1
    check = next(iter(procfmt.section(body, "Verification")), "")
    if check and used + len(check) + 8 <= PROCEDURE_BLOCK_CHARS + 120:
        lines.append("Check: " + neutralize(short(check)))
    return "\n".join(lines)


def pointer_block(view: VaultView, relpath: str, skill: str) -> str:
    text = view.read(relpath)
    if view.hidden(relpath, text):
        return ""
    fields, _ = vaultfmt.parse_frontmatter(text)
    return (
        head(relpath, fields)
        + f"\nIts current steps are in the {skill} skill: load it with the Skill tool "
        f"(skill: {skill}) before running this flow."
    )


def block(view: VaultView, relpath: str, skill: str = "") -> str:
    return pointer_block(view, relpath, skill) if skill else procedure_block(view, relpath)
