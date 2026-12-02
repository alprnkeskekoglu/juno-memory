"""The context a staged write is replayed in (spec 8.1b): the verb's own `do` runs unchanged, and
this says what `gate.anchor` answers, what evidence and extra fields `gate.commit` records, which
segment guards it, and whether the caller already holds the vault lock. Set only by staging."""

import contextlib
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field

from juno.core.ledger import Segment


@dataclass
class Replay:
    seg: Segment
    anchor: str
    evidence: str
    extra: dict[str, object] = field(default_factory=dict)
    auto: bool = False
    wrote: list[str] = field(default_factory=list)


_current: ContextVar[Replay | None] = ContextVar("juno_replay", default=None)


def active() -> Replay | None:
    return _current.get()


@contextlib.contextmanager
def running(replay: Replay) -> Iterator[Replay]:
    token = _current.set(replay)
    try:
        yield replay
    finally:
        _current.reset(token)
