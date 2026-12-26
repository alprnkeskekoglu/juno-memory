"""Every Bash call in the Claude Code transcripts, newest file first, within a time limit.

Read-only and line by line. `Scan.partial` says that the limit ended the reading early."""

import contextlib
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import BinaryIO

from juno import config
from juno.adapters import cardjob
from juno.core.guardreplay import Call, Reader

CHECK_LINES = 50
LINE_BYTES = 16 * 1024 * 1024
DAY = 86400
SUBAGENT_FILES = 200
SUBAGENT_SECONDS = 3.0
SUBAGENTS = os.sep + "subagents" + os.sep


@dataclass
class Scan:
    reader: Reader = field(default_factory=Reader)
    files: int = 0
    read: int = 0
    unreadable: int = 0
    partial: bool = False
    complete_from: float = 0.0  # every call after this time was read

    def stopped(self, path: str) -> None:
        """The limit ended the reading at `path`: files changed later were read whole."""
        self.partial = True
        try:
            self.complete_from = os.stat(path).st_mtime
        except OSError:
            self.complete_from = time.time()

    def whole_days(self, now: float) -> int:
        """How many of the last days a partial reading covers without a gap."""
        return max(int((now - self.complete_from) // DAY), 0)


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


def lines_of(handle: BinaryIO, reader: Reader) -> Iterator[bytes]:
    """The lines of a file. One over `LINE_BYTES` is passed over in pieces and counted, since
    reading it takes several times its size in memory."""
    while raw := handle.readline(LINE_BYTES):
        if len(raw) < LINE_BYTES or raw.endswith(b"\n"):
            yield raw
            continue
        reader.long += 1
        while (rest := handle.readline(LINE_BYTES)) and not rest.endswith(b"\n"):
            pass


def subagent_failures(cfg: config.Config, transcript: object) -> list[tuple[str, str]]:
    """(command, output) of the failed Bash calls of a session's subagents, whose transcripts lie
    in a folder beside the session's own. Newest files first, within a short limit."""
    root = cardjob.projects_root(cfg)
    if not isinstance(transcript, str) or not cardjob.safe_transcript(transcript, root):
        return []
    folder = os.path.join(transcript.removesuffix(".jsonl"), "subagents")
    found: list[tuple[float, str]] = []
    for base, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(base, name)
            if name.endswith(".jsonl") and cardjob.safe_transcript(path, root):
                with contextlib.suppress(OSError):
                    found.append((os.stat(path).st_mtime, path))
    paths = [path for _, path in sorted(found, reverse=True)[:SUBAGENT_FILES]]
    read = read_calls(paths, Scan(), 0.0, SUBAGENT_SECONDS)
    return [(call.command, call.output) for call in read if call.failed]


def calls(cfg: config.Config, scan: Scan, since: float, seconds: float) -> Iterator[Call]:
    yield from read_calls(transcripts(cfg, since), scan, since, seconds)


def read_calls(paths: list[str], scan: Scan, since: float, seconds: float) -> Iterator[Call]:
    deadline = time.monotonic() + seconds
    scan.files = len(paths)
    for path in paths:
        if time.monotonic() >= deadline:
            scan.stopped(path)
            return
        session, agent = session_of(path)
        scan.reader.start_file()
        try:
            with open(path, "rb") as handle:
                for number, raw in enumerate(lines_of(handle, scan.reader), 1):
                    if number % CHECK_LINES == 0 and time.monotonic() >= deadline:
                        scan.stopped(path)
                        return
                    for call in scan.reader.feed(raw, session, agent):
                        if call.t is None or call.t >= since:
                            yield call
        except OSError:
            scan.unreadable += 1
            continue
        scan.read += 1
