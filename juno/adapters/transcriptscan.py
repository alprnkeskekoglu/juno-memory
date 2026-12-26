"""Every Bash call in the Claude Code transcripts, newest file first, within a time limit.

Read-only and line by line. `Scan.partial` says that the limit ended the reading early."""

import os
import time
from collections.abc import Iterator
from dataclasses import dataclass, field

from juno import config
from juno.adapters import cardjob
from juno.core.guardreplay import Call, Reader

CHECK_LINES = 50
SUBAGENTS = os.sep + "subagents" + os.sep


@dataclass
class Scan:
    reader: Reader = field(default_factory=Reader)
    files: int = 0
    read: int = 0
    unreadable: int = 0
    partial: bool = False


def transcripts(cfg: config.Config, since: float) -> list[str]:
    """The transcript files changed after `since`, newest first; no links out of the folder."""
    root = cardjob.projects_root(cfg)
    found: list[tuple[float, str]] = []
    for folder, _, names in os.walk(root):
        for name in names:
            path = os.path.join(folder, name)
            if not name.endswith(".jsonl") or not cardjob.safe_transcript(path, root):
                continue
            try:
                changed = os.stat(path).st_mtime
            except OSError:
                continue
            if changed >= since:
                found.append((changed, path))
    return [path for _, path in sorted(found, reverse=True)]


def session_of(path: str) -> tuple[str, bool]:
    """(session id, whether a subagent wrote it), as the path tells."""
    if SUBAGENTS in path:
        return os.path.basename(path.split(SUBAGENTS, 1)[0]), True
    return os.path.basename(path)[: -len(".jsonl")], False


def calls(cfg: config.Config, scan: Scan, since: float, seconds: float) -> Iterator[Call]:
    deadline = time.monotonic() + seconds
    paths = transcripts(cfg, since)
    scan.files = len(paths)
    for path in paths:
        if time.monotonic() >= deadline:
            scan.partial = True
            return
        session, agent = session_of(path)
        scan.reader.start_file()
        try:
            with open(path, "rb") as handle:
                for number, raw in enumerate(handle, 1):
                    if number % CHECK_LINES == 0 and time.monotonic() >= deadline:
                        scan.partial = True
                        return
                    for call in scan.reader.feed(raw, session, agent):
                        if call.t is None or call.t >= since:
                            yield call
        except OSError:
            scan.unreadable += 1
            continue
        scan.read += 1
