import argparse
import hashlib
import os
import time
from typing import Any

from juno.adapters import cardrun, learnio, learnkinds, writelog
from juno.adapters.learnkinds import knowledge, pitfalls, procedures, threads, ticket
from juno.adapters.learnkinds.base import Ctx
from juno.cmd import undo
from juno.core import routing
from tests.support import procflows
from tests.support.cardcase import card, with_extract
from tests.test_ticket_kind import KEY, TicketCase, result, say, tool

DAY = time.strftime("%Y-%m-%d")
THREAD = f"- [billing-api] Decide on rounding mode · since {DAY}"
PROFILE = "---\nrepo: billing-api\n---\n## Gotchas\n- An older gotcha about src/money.py\n"
STEPS = ["Run git tag v1.2.0", "Run git push origin v1.2.0", "gh run watch"]


def extract_data(full: dict[str, Any]) -> dict[str, Any]:
    return {
        **full,
        "knowledge": [
            {
                "file": "projects/billing-api.md",
                "text": "Money rounding lives in src/money.py",
                "evidence": "src/money.py",
            },
            {
                "file": "knowledge/money-rounding.md",
                "title": "Money rounding",
                "text": "Totals round once at the end of the order",
                "evidence": "src/money.py",
            },
        ],
        "pitfalls": [
            {
                "text": "Check the branch with git status before editing src/money.py",
                "evidence": "src/money.py",
                "triggers": ["money.py"],
            }
        ],
        "procedures": [
            {
                "slug": "release-tag",
                "title": "Tag and ship a release",
                "steps": STEPS,
                "triggers": ["git tag"],
                "repos": ["billing-api"],
            }
        ],
        "threads": {
            "open": [{"tag": "billing-api", "text": "Ask finance about half-cent refunds"}]
        },
    }


def tree(root: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for base, _, names in os.walk(root):
        for name in names:
            path = os.path.join(base, name)
            with open(path, "rb") as handle:
                found[os.path.relpath(path, root)] = hashlib.sha256(handle.read()).hexdigest()
    return found


class ProposeSplit(TicketCase):
    def setUp(self) -> None:
        super().setUp()
        self.write("projects/billing-api.md", PROFILE)
        self.write("threads.md", f"# Threads\n\n{THREAD}\n")
        self.write(
            "pitfalls.md",
            "# Pitfalls\n\n- An old lesson · triggers: - · none; segment x · 2026-01-01\n",
        )
        self.session()
        procflows.seen_before(
            self.cfg(), extract_data({})["procedures"][0]
        )  # written once repeated
        self.path = self.transcript(
            *self.hand_rows(),
            tool(
                "Bash", {"command": "git tag v1.2.0 ; git push origin v1.2.0 ; gh run watch"}, "b2"
            ),
            result("b2", "ok"),
            say("src/money.py holds the rounding"),
        )

    def ctx(self) -> Ctx:
        seg = self.seg()
        text = cardrun.build(self.cfg(), seg, routing.card_targets(seg), self.path)
        return Ctx(self.cfg(), seg, text, ["handoffs/x.md"], time.time(), run="card-test")

    def go_all(self) -> dict[str, Any]:
        data = with_extract(card(), extract_data(self.full()))
        return self.run_card(data, transcript=self.path)

    def test_propose_writes_nothing(self) -> None:
        ctx = self.ctx()
        data = extract_data(self.full())
        before = tree(self.sb.vault)
        for kind in (knowledge, pitfalls, procedures, threads, ticket):
            items, dropped = kind.propose(ctx, data)
            self.assertTrue(items, kind.KEY)
            self.assertIsInstance(dropped, dict)
        self.assertEqual(tree(self.sb.vault), before)
        self.assertEqual(writelog.read(self.cfg()), [])

    def test_every_kind_lands_one_row_with_actor_and_run(self) -> None:
        row = self.go_all()
        self.assertEqual(
            {k: v for k, v in self.sections(row).items() if v != "none"},
            {
                "card": "ok",
                "knowledge": "ok",
                "pitfalls": "ok",
                "procedures": "ok",
                "threads": "ok",
                "ticket": "ok",
            },
        )
        rows = [r for r in writelog.read(self.cfg()) if r["verb"] != "card"]
        by_file = {r["file"]: r for r in rows}
        self.assertEqual(len(by_file), len(rows))
        self.assertEqual(
            {r["verb"] for r in rows},
            {"knowledge", "pitfall", "procedure", "thread", "task-log"},
        )
        self.assertEqual(
            set(by_file),
            {
                "projects/billing-api.md",
                "knowledge/money-rounding.md",
                "pitfalls.md",
                "procedures/release-tag.md",
                "threads.md",
                f"tasks/{KEY}.md",
            },
        )
        runs = {r["run"] for r in rows}
        self.assertEqual(len(runs), 1)
        self.assertRegex(runs.pop(), r"^card-[0-9a-f]{8}$")
        for r in rows:
            self.assertEqual((r["actor"], r["engine"]), ("job:card", True), r["file"])

    def test_undo_run_restores_every_touched_file_byte_for_byte(self) -> None:
        before = tree(self.sb.vault)
        self.go_all()
        rows = [r for r in writelog.read(self.cfg()) if r.get("run")]
        rid = str(rows[0]["run"])
        touched = {str(r["file"]) for r in rows}
        self.assertEqual(len(touched), 6)
        self.assertEqual(undo.undo_run(self.cfg(), argparse.Namespace(), self.seg(), rid), 0)
        after = tree(self.sb.vault)
        for rel in touched:
            self.assertEqual(after.get(rel), before.get(rel), rel)

    def test_kinds_parameter_narrows_the_prompt_parts(self) -> None:
        seg, cfg = self.seg(), self.cfg()
        everything = learnio.instructions(cfg, seg, "d")
        self.assertEqual(learnio.instructions(cfg, seg, "d", kinds=None), everything)
        self.assertEqual(
            learnio.vault_state(cfg, seg, "d", kinds=learnkinds.KINDS),
            learnio.vault_state(cfg, seg, "d"),
        )
        only = learnio.instructions(cfg, seg, "d", kinds=(pitfalls,))
        self.assertIn('"pitfalls"', "\n".join(only))
        self.assertNotIn('"knowledge": at most', "\n".join(only))
        self.assertNotIn("Procedure files", learnio.vault_state(cfg, seg, "d", kinds=(pitfalls,)))
