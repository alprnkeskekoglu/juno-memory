"""A procedure's accepted script, `procedures/<slug>.py` in the vault (#133, `core/procscript.py`).

The sha256 of the accepted text is in the procedure's front matter (`script`). `look` says what the
two are worth now. Only a `READY` script is copied to the skill folder, and what is copied is the
text Juno writes for the current steps, which is then the stored one byte for byte.
"""

import json
import math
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
LINKED = "linked"  # a link, which Juno neither follows nor removes
UNACCEPTED = "unaccepted"  # not accepted on this machine: made by hand, or a restored vault
MAX_BYTES = 100_000
KEPT = 10  # accepted versions per procedure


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


def is_link(cfg: config.Config, slug: str) -> bool:
    return os.path.islink(os.path.join(cfg.vault, "procedures", f"{slug}.py"))


def accepted_path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, "scripts", "accepted.json")


def accepted(cfg: config.Config) -> dict[str, list[str]]:
    """slug -> the sha256 of the scripts the user accepted on this machine, newest last. The vault
    alone is no proof: whoever can write a file there can write a matching sha as well."""
    try:
        data = json.loads(store.read_text(accepted_path(cfg)) or "{}")
    except ValueError:
        return {}
    pairs = data.items() if isinstance(data, dict) else ()
    return {
        s: [v for v in found if isinstance(v, str)] for s, found in pairs if isinstance(found, list)
    }


def accept(cfg: config.Config, slug: str, sha: str) -> None:
    """Older ones stay, so an undone change needs no second consent. Called under the vault lock."""
    data = accepted(cfg)
    data[slug] = [*(s for s in data.get(slug, []) if s != sha), sha][-KEPT:]
    fs.ensure_private_dir(os.path.dirname(accepted_path(cfg)))
    fs.atomic_write(accepted_path(cfg), json.dumps(data, sort_keys=True).encode("utf-8"), 0o600)


def look(cfg: config.Config, slug: str, text: str) -> Script:
    """`text`: the procedure file, "" when there is none."""
    fields, body = vaultfmt.parse_frontmatter(text)
    sha, raw = procfmt.script_of(fields), stored(cfg, slug)
    if raw is None:
        return Script(MISSING if sha else "")
    if is_link(cfg, slug):
        return Script(LINKED)
    if not sha:
        return Script(STRAY)
    if fs.sha256(raw) != sha:
        return Script(CHANGED)
    span = procscript.written_for(procscript.steps_of(body), sha)
    if span is None:
        return Script(STALE)
    if sha not in accepted(cfg).get(slug, []):
        return Script(UNACCEPTED)
    return Script(READY, span, procscript.text_of(span))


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


def other_drafts(cfg: config.Config, slug: str) -> dict[str, float]:
    """The other procedures with a draft -> until when it was open: until its script was stored,
    without an end while it is not accepted."""
    try:
        names = os.listdir(os.path.dirname(draft_path(cfg, slug)))
    except OSError:
        return {}
    known, out = accepted(cfg), {}
    for other in sorted(n[:-3] for n in names if n.endswith(".py") and n != f"{slug}.py"):
        if not os.path.exists(os.path.join(cfg.vault, "procedures", f"{other}.md")):
            continue
        sha = fs.sha256(fs.read_bytes(draft_path(cfg, other)) or b"")
        raw = stored(cfg, other)
        closed = sha in known.get(other, []) and raw is not None and fs.sha256(raw) == sha
        path = os.path.join(cfg.vault, rel_of(other))
        out[other] = os.path.getmtime(path) if closed else math.inf
    return out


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
        answer = procscript.said(output, failed)
        if answer.reason == procscript.NO_ANSWER and not failed:  # `| jq .ok`: nothing is known
            out.append((raw, text, failed))
            at.append(t)
            continue
        last = answer
        ran = [procscript.typed(f) for f in script.span.commands]
        if last.command > len(ran):  # not what this script can say
            last = procscript.Said(False, procscript.NO_ANSWER)
        stop = len(ran) if last.ok else last.command
        out += [(c, c, not last.ok and n == stop) for n, c in enumerate(ran[:stop], 1)]
        at += [t] * stop
    return out, at, last
