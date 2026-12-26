"""A procedure's accepted script, `procedures/<slug>.py` in the vault (#133, `core/procscript.py`).

The sha256 of the accepted text is in the procedure's front matter (`script`). `look` says what the
two are worth now. Only a `READY` script is copied to the skill folder, and what is copied is the
text Juno writes for the current steps, which is then the stored one byte for byte.
"""

import os
from typing import NamedTuple

from juno import config
from juno.adapters import fs, store
from juno.core import procfmt, procrun, procscript, vaultfmt

READY = "ready"
CHANGED = "changed"  # the file is not the one the user accepted
STALE = "stale"  # the scripted steps were edited since, or Juno writes scripts another way now
MISSING = "missing"  # accepted, but the file is gone
STRAY = "stray"  # a file the procedure does not name
MAX_BYTES = 100_000


class Script(NamedTuple):
    state: str = ""  # "" when there is none
    span: procscript.Span | None = None  # only when READY
    text: str = ""


def rel_of(slug: str) -> str:
    return f"procedures/{slug}.py"


def stored(cfg: config.Config, slug: str) -> bytes | None:
    """The bytes of the vault file; b"" for a link or anything too large to be Juno's."""
    path = os.path.join(cfg.vault, "procedures", f"{slug}.py")
    if not os.path.lexists(path):
        return None
    if os.path.islink(path) or not os.path.isfile(path) or os.path.getsize(path) > MAX_BYTES:
        return b""
    return fs.read_bytes(path) or b""


def look(cfg: config.Config, slug: str, text: str) -> Script:
    """`text`: the procedure file, "" when there is none."""
    fields, body = vaultfmt.parse_frontmatter(text)
    sha, raw = procfmt.script_of(fields), stored(cfg, slug)
    if raw is None:
        return Script(MISSING if sha else "")
    if not sha:
        return Script(STRAY)
    if fs.sha256(raw) != sha:
        return Script(CHANGED)
    span = procscript.written_for(procscript.steps_of(body), sha)
    return Script(READY, span, procscript.text_of(span)) if span else Script(STALE)


def problems(cfg: config.Config) -> dict[str, str]:
    """slug -> state of every script that is not exported, for doctor."""
    folder = os.path.join(cfg.vault, "procedures")
    try:
        names = os.listdir(folder)
    except OSError:
        return {}
    slugs = sorted({n[:-3] for n in names if n.endswith((".md", ".py")) and n[0] != "."})
    found = {s: look(cfg, s, store.read_text(os.path.join(folder, f"{s}.md"))) for s in slugs}
    return {slug: script.state for slug, script in found.items() if script.state not in ("", READY)}


def draft_path(cfg: config.Config, slug: str) -> str:
    return os.path.join(cfg.state, "scripts", f"{slug}.py")


def skill_path(folder: str, slug: str) -> str:
    return os.path.join(folder, procscript.FOLDER, f"{slug}.py")


def run_rows(
    script: Script,
    folder: str,
    slug: str,
    commands: list[procrun.Run],
    times: list[float],
    outputs: list[str],
) -> tuple[list[procrun.Run], list[float], procscript.Said | None]:
    """The commands with each call of the script replaced by the steps it ran, so the run is judged
    like one typed by hand, and what the last call said."""
    if not script.span:
        return commands, times, None
    out: list[procrun.Run] = []
    at: list[float] = []
    last = None
    for (raw, text, failed), t, output in zip(commands, times, outputs, strict=True):
        if not procscript.called(raw, folder, slug):
            out.append((raw, text, failed))
            at.append(t)
            continue
        last = procscript.said(output, failed)
        ran = [procscript.typed(f) for f in script.span.commands]
        if last.command > len(ran):  # not what this script can say
            last = procscript.Said(False, procscript.NO_ANSWER)
        stop = len(ran) if last.ok else last.command
        out += [(c, c, not last.ok and n == stop) for n, c in enumerate(ran[:stop], 1)]
        at += [t] * stop
    return out, at, last
