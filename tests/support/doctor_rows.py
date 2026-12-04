"""Shared pieces of the doctor contract test (tests/test_doctor_contract.py): the row type, the
typed quote, and the rows added since the main table filled the module (language, empty handoffs, rule scope)."""

from collections.abc import Callable
from dataclasses import dataclass

from tests.support.write import WriteCase

QUOTE = "this is the first typed prompt"

Setup = Callable[[WriteCase], None]


@dataclass(frozen=True)
class Row:
    key: str
    needle: str  # the command as it is written in the doctor source literal
    check: str  # doctor check name
    marker: str  # a piece of the detail that picks this message out
    argv: tuple[str, ...]
    setup: Setup
    lists: bool = False  # the command only lists: the message stays and says so


def turkish_knowledge(case: WriteCase) -> None:
    case.put(
        "knowledge/dil.md",
        "---\ntitle: Dil\nsources: [x]\ntriggers: [dil]\n---\n"
        "- typed prompt bu satır Türkçe yazıldı\n",
    )


def turkish_rule(case: WriteCase) -> None:
    case.put("rules/global.md", "- 2026-01-01 · typed prompt bu kural Türkçe · src: x\n")


def turkish_task(case: WriteCase) -> None:
    case.put(
        "tasks/ABC-12.md",
        "---\njira: ABC-12\ncreated: 2026-01-01\ntitle: Report cleanup\nstatus: dev\n---\n\n"
        "## Decisions\n\n- typed prompt eski raporlara gerek yok bakmaya (user x, 2026-01-01)\n",
    )


def repo_rule(case: WriteCase) -> None:
    case.put("projects/alpha.md", "# alpha\n\n## Purpose\nAlpha service.\n")
    case.put(
        "rules/global.md",
        '- 2026-01-01 · typed prompt runs alpha tests first · src: user abcd1234 · "q"\n',
    )


def empty_handoff(case: WriteCase) -> None:
    case.put("handoffs/old-demo.md", "# Handoffs · old-demo\n")


FIX = ("fix", "knowledge/dil.md:6", "--was", "bu satır", "--evidence", QUOTE)
EXTRA_ROWS = (
    Row(
        "empty handoff",
        "juno migrate --cards",
        "handoffs",
        "hold no card",
        ("migrate", "--cards"),
        empty_handoff,
    ),
    Row(
        "rule scope",
        "juno rule move",
        "rules scope",
        "name only one",
        ("rule", "move", "--from", "global", "--to", "repo:alpha", "--quote", QUOTE, "1"),
        repo_rule,
    ),
    Row(
        "language fix",
        "juno fix <file>",
        "language",
        "not in English",
        (*FIX, "- typed prompt this line is in English"),
        turkish_knowledge,
    ),
    Row(
        "language fix task",
        "juno fix <file>",
        "language",
        "not in English",
        (
            "fix",
            "tasks/ABC-12.md:10",
            "--was",
            "eski raporlara",
            "--evidence",
            QUOTE,
            "- typed prompt old reports are out of scope (user x, 2026-01-01)",
        ),
        turkish_task,
    ),
    Row(
        "language rule",
        "juno rule remove",
        "language",
        "not in English",
        ("rule", "remove", "--scope", "global", "--quote", QUOTE, "1"),
        turkish_rule,
    ),
)
