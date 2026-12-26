"""Synthetic Claude Code transcripts that hold Bash calls with their results."""

import datetime
import itertools
import json
import os
import time
from typing import Any

NO_MATCH = "Exit code 1\n(eval):1: no matches found: --include=*.py"
IDS = itertools.count(1)


def stamp(t: float) -> str:
    return datetime.datetime.fromtimestamp(t, datetime.UTC).isoformat().replace("+00:00", "Z")


def bash(
    command: str,
    output: str = "ok",
    failed: bool = False,
    t: float | None = None,
    sid: str = "s-1",
    sidechain: bool = False,
    tid: str = "",
    **args: Any,
) -> list[str]:
    """The two lines of one call."""
    tid = tid or f"toolu_{next(IDS):06d}"
    when = stamp(time.time() - 3600 if t is None else t)
    base = {"sessionId": sid, "timestamp": when, "isSidechain": sidechain}
    use = {
        "type": "tool_use",
        "id": tid,
        "name": "Bash",
        "input": {"command": command, **args},
    }
    result = {"type": "tool_result", "tool_use_id": tid, "content": output, "is_error": failed}
    return [
        json.dumps({**base, "type": "assistant", "message": {"content": [use]}}),
        json.dumps({**base, "type": "user", "message": {"content": [result]}}),
    ]


def save(root: str, name: str, lines: list[str], mtime: float | None = None) -> str:
    path = os.path.join(root, *name.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("".join(line + "\n" for line in lines))
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path
