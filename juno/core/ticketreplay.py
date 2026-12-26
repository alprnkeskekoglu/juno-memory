"""Which segments lose a ticket under the rule of #118, from their stored ledgers.

`Before` folds a ledger with the old rule, where the branch name of any touched checkout was
attributed; `Segment` folds it with today's. A row cannot say more than its fields: a commit row
from before the `commits` field counts as work in both, so the difference is never overstated."""

from collections import Counter
from dataclasses import dataclass

from juno.core.ledger import Record, Rules, Segment, fold_into


class Before(Segment):
    def __init__(self, sid: str, rules: Rules | None = None) -> None:
        super().__init__(sid, rules)
        self.start_tickets: Counter[str] = Counter()

    def on_start(self, rec: Record) -> None:
        super().on_start(rec)
        for _, ticket in rec.get("repos") or []:
            if ticket and self.rules.tickets.enabled:
                self.start_tickets[ticket] += 1

    def visit(self, repo: str, ticket: str | None, main: bool) -> None:
        super().visit(repo, ticket, main)
        if ticket and self.rules.tickets.enabled:
            self.tickets[ticket] += 1
            if main:
                self.main_tickets[ticket] += 1

    def ticket_rank(self, key: str) -> tuple[int, int, int, int]:
        return (
            self.ticket_edits[key],
            self.typed_tickets[key],
            self.start_tickets[key],
            self.main_tickets[key] + self.commit_tickets[key],
        )


@dataclass(frozen=True)
class Change:
    seg8: str
    cards: tuple[str, ...]  # the files its card went to, empty when it has none yet
    lost: tuple[str, ...]
    before: str  # the target ticket, or `-`
    after: str

    def line(self) -> str:
        where = ", ".join(self.cards) or "no card yet"
        target = "" if self.before == self.after else f"; target {self.before} -> {self.after}"
        return f"{self.seg8} ({where}): loses {', '.join(self.lost)}{target}"


def change(sid: str, lines: list[bytes], rules: Rules) -> Change | None:
    """The tickets one ledger loses, or None when its attribution stays the same."""
    old, new = fold_into(Before(sid, rules), lines), fold_into(Segment(sid, rules), lines)
    lost = tuple(k for k in old.tickets if k not in new.tickets)
    before, after = old.current_ticket() or "-", new.current_ticket() or "-"
    if not lost and before == after:
        return None
    return Change(new.seg8, tuple(dict.fromkeys(new.card_files)), lost, before, after)
