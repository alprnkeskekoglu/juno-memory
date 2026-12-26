"""Precision and recall of a duplicate decision, shared by tests/test_dupcand.py and the model
probe tests/probes/dup_model.py."""

from collections.abc import Iterable
from typing import NamedTuple


class Score(NamedTuple):
    hits: int  # duplicates found
    wrong: int  # different pairs called duplicates
    missed: int

    @property
    def precision(self) -> float:
        return self.hits / (self.hits + self.wrong) if self.hits + self.wrong else 1.0

    @property
    def recall(self) -> float:
        return self.hits / (self.hits + self.missed) if self.hits + self.missed else 1.0


def score(pairs: Iterable[tuple[bool, bool]]) -> Score:
    """`pairs`: (labelled a duplicate, decided a duplicate)."""
    rows = list(pairs)
    return Score(
        sum(same and said for same, said in rows),
        sum(said and not same for same, said in rows),
        sum(same and not said for same, said in rows),
    )
