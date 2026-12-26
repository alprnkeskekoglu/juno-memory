"""Search a pitfall's pattern within a time limit.

`core/patterns` refuses the shapes that backtrack without end; this is the hard stop for what is
left. `re` looks for pending signals while it matches, so a timer signal ends a slow search. Off
the main thread, where no signal handler can be set, the search runs without the limit."""

import contextlib
import signal
import threading
from collections.abc import Iterator
from types import FrameType

from juno.core import patterns

SEARCH_SECONDS = 0.1


class TooSlow(Exception):
    pass


def _stop(signum: int, frame: FrameType | None) -> None:
    raise TooSlow("the pattern took too long")


@contextlib.contextmanager
def limited(seconds: float = SEARCH_SECONDS) -> Iterator[None]:
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    before = signal.signal(signal.SIGALRM, _stop)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)


def found(pattern: str, text: str, seconds: float = SEARCH_SECONDS) -> bool:
    """Whether `pattern` matches `text` (its start and its end when it is long). Raises `TooSlow`,
    or `re.error` for a pattern `patterns.problem` would refuse."""
    patterns.compiled(pattern)  # outside the limit, which is for matching only
    with limited(seconds):
        return patterns.search(pattern, text)


def quietly(pattern: str, text: str) -> bool:
    """`found`, with a pattern that takes too long counted as one that does not match."""
    try:
        return found(pattern, text)
    except TooSlow:
        return False
