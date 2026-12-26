"""The last bytes of a session transcript, for hooks that need the current turn only.

The read is bounded: it seeks from the end, so a multi-megabyte transcript costs the same as a
small one. A line cut by the seek is dropped. Any problem gives None (the caller falls back).
"""

import os

TAIL_BYTES = 256 * 1024


def tail_lines(path: object, limit: int = TAIL_BYTES) -> list[str] | None:
    if not isinstance(path, str) or not path.endswith(".jsonl") or not os.path.isabs(path):
        return None
    try:
        with open(path, "rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            start = max(0, size - limit)
            handle.seek(start)
            data = handle.read(limit)
    except OSError:
        return None
    lines = data.decode("utf-8", "replace").split("\n")
    if not lines[-1]:
        lines.pop()  # what follows the last newline is no row
    return lines[1:] if start > 0 else lines
