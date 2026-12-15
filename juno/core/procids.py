"""Run-specific ids in a procedure's steps become named placeholders (#92).

The extract prompt asks for `<placeholders>`, but nothing enforced it, and grounding pushes
toward literal values: a captured flow kept one run's id in every step, and its exported skill
told the model to act on that old run. An id (the shapes `procmatch.id_spans` finds) that occurs
in 2 or more steps is the value that changes between runs; it becomes a placeholder named after
the `--flag` it follows, else after its shape (`<run-id>`, `<ticket>`). One used once (a script
name, a path) stays literal. Grounding still judges the literal steps (`restore`).
"""

import re
from collections.abc import Iterable, Mapping, Sequence

from juno.core import procmatch

NAMES = {
    "timestamp": "timestamp",
    "uuid": "id",
    "run-id": "run-id",
    "ticket": "ticket",
    "hash": "hash",
    "number": "id",
}
FLAG_RE = re.compile(r"--([a-z][a-z0-9]*(?:-[a-z0-9]+)*)[ =]$")  # not a quoted message
MAX_NAME = 30  # `procmatch.PLACEHOLDER_RE` reads up to 30 characters after the first


def name_of(text: str, start: int, kind: str) -> str:
    """The `--flag` the value follows (`--run-id RUN-1` gives `run-id`), else its shape's name."""
    flag = FLAG_RE.search(text[:start])
    return flag.group(1) if flag and len(flag.group(1)) <= MAX_NAME else NAMES[kind]


def repeated(steps: Sequence[str], texts: Iterable[str] = ()) -> dict[str, str]:
    """Each id found in 2 or more steps and its placeholder, in order of first appearance.
    Two different ids never share a name (`<run-id>`, `<run-id-2>`), nor does an id take a
    placeholder that the steps or `texts` already use."""
    seen: dict[str, tuple[int, str]] = {}  # token -> (steps it is in, name)
    for step in steps:
        here = set()
        for start, end, kind in procmatch.id_spans(step):
            token = step[start:end]
            count, name = seen.get(token, (0, ""))
            if token not in here:
                count += 1
                here.add(token)
            seen[token] = (count, name or name_of(step, start, kind))
    used = {
        m.group().casefold() for t in (*steps, *texts) for m in procmatch.PLACEHOLDER_RE.finditer(t)
    }
    out: dict[str, str] = {}
    for token, (count, name) in seen.items():
        if count < 2:
            continue
        placeholder, n = f"<{name}>", 1
        while placeholder in used:
            n += 1
            placeholder = f"<{name}-{n}>"
        used.add(placeholder)
        out[token] = placeholder
    return out


def substitute(text: str, ids: Mapping[str, str]) -> str:
    """The text with each id in `ids` written as its placeholder, matched as a whole id (inside
    a path too: `/tmp/RUN-1/x.json`), so `AB-1` is never replaced inside `AB-12`."""
    if not ids:
        return text
    out, last = [], 0
    for start, end, _ in procmatch.id_spans(text):
        token = text[start:end]
        if token in ids:
            out += [text[last:start], ids[token]]
            last = end
    return "".join(out) + text[last:]


def generalised(steps: Sequence[str]) -> tuple[list[str], dict[str, str]]:
    """The steps with their repeated ids as placeholders, and the ids replaced."""
    ids = repeated(steps)
    return [substitute(s, ids) for s in steps], ids


def restore(text: str, ids: Mapping[str, str]) -> str:
    """The literal text back, for grounding: the verdict is the one the literal steps get."""
    for token, placeholder in ids.items():
        text = text.replace(placeholder, token)
    return text
