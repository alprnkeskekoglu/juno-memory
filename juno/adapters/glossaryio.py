"""Reads the user's `glossary.md` within its limits (#105): the first 64 KiB and 512 lines, a
symlink or a missing file read as empty."""

from juno import config
from juno.adapters import store
from juno.core import mdscan
from juno.core import userglossary as core


def read(cfg: config.Config) -> tuple[str, bool]:
    """The text within the read limit, and whether the file goes past it."""
    path = store.vault_file(cfg, core.REL)
    if path is None:
        return "", False
    try:
        with open(path, "rb") as handle:
            data = handle.read(core.MAX_BYTES + 1)
    except OSError:
        return "", False
    over = len(data) > core.MAX_BYTES
    text = data[: core.MAX_BYTES].decode("utf-8-sig", errors="replace")
    if over:
        text = text.rpartition("\n")[0]  # the cut line is not read
    lines = mdscan.rows(text)
    if len(lines) > core.MAX_LINES:
        over = True
        text = "\n".join(lines[: core.MAX_LINES])
    return text, over


def load(cfg: config.Config) -> core.Glossary:
    text, over = read(cfg)
    return core.parse(text, cfg.get_str("language", "preset"), over)
