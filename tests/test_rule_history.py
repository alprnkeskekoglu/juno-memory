"""`juno rule add|change|remove|move` go through the write gate: each prints a write id that
`juno undo` reverts, and the wording a change or remove replaces is kept, with its date and
source, in `archive/rules/history.md`, which is never injected (upstream #1182)."""

import json
import os

from juno.adapters import writelog
from juno.core import vaultfmt
from tests.support.write import WriteCase

OLD = "Always keep replies to at most three lines."
REV = "Never keep replies to at most three lines; reply in full detail."
TESTS = "Keep tests small and fast."
LINE = '- 2026-11-20 · {} · src: user abcd1234 · "keep replies to at most three lines"'
TYPED = "never keep replies to at most three lines, reply in full detail; keep tests small and fast"
QUOTE = "never keep replies to at most three lines"
HEAD = "# Rules: global\n\n"
HISTORY = "archive/rules/history.md"


class Base(WriteCase):
    def setUp(self) -> None:
        super().setUp()
        self.prompt(TYPED, "pid00002")
        self.put("rules/global.md", HEAD + LINE.format(OLD) + "\n")

    def ok(self, *argv: str) -> str:
        code, out = self.juno(*argv)
        self.assertEqual(code, 0, out)
        return out

    def wid(self, out: str) -> str:
        return out.split("(write ")[1].split(";")[0]

    def change(self, index: str = "1", rule: str = REV, quote: str = QUOTE) -> str:
        return self.ok("rule", "change", "--scope", "global", "--quote", quote, index, rule)

    def history(self) -> str:
        return self.get(HISTORY) if os.path.exists(self.vp(HISTORY)) else ""


class Change(Base):
    def test_change_prints_a_write_id_that_undo_reverts(self) -> None:
        before = self.get("rules/global.md")
        out = self.change()
        self.assertRegex(out, r"write w-[0-9a-f]{8}; revert with `juno undo w-[0-9a-f]{8}`")
        wid = self.wid(out)
        rows = {r["id"]: r for r in writelog.read(self.cfg)}
        self.assertEqual(rows[wid]["verb"], "rule-change")
        self.assertEqual(rows[wid]["file"], "rules/global.md")
        self.assertIn(OLD, self.history())
        self.ok("undo", wid)
        self.assertEqual(self.get("rules/global.md"), before)
        self.assertNotIn(OLD, self.history())

    def test_replaced_line_is_kept_with_its_date_and_source(self) -> None:
        out = self.change()
        history = self.history()
        self.assertIn(LINE.format(OLD)[2:], history)
        self.assertIn(self.wid(out), history)
        self.assertNotIn(OLD, self.get("rules/global.md"))

    def test_history_file_is_never_injected_nor_listed_as_rules(self) -> None:
        self.change()
        self.assertEqual(vaultfmt.kind_of(HISTORY), "archive")
        self.assertIn(vaultfmt.kind_of(HISTORY), vaultfmt.NEVER_INJECTED_KINDS)
        self.assertIsNone(vaultfmt.rule_scope(HISTORY))
        listed = self.ok("rule", "list")
        self.assertNotIn(OLD, listed)
        self.assertNotIn("history", listed)

    def test_a_reversal_is_recorded_as_one(self) -> None:
        out = self.change()
        self.assertIn("reverses", out)
        [event] = [e for e in self.events() if e["ev"] == "rule_changed"]
        self.assertTrue(event.get("reversal"))
        row = next(r for r in writelog.read(self.cfg) if r["id"] == self.wid(out))
        self.assertTrue(row.get("reversal"))
        self.assertIn("reversed", self.history())

    def test_a_rewording_is_not_a_reversal(self) -> None:
        self.change(rule="Keep replies to at most three short lines.")
        [event] = [e for e in self.events() if e["ev"] == "rule_changed"]
        self.assertNotIn("reversal", event)

    def test_first_change_still_undoes_after_a_later_one(self) -> None:
        self.put("rules/global.md", HEAD + LINE.format(OLD) + "\n" + LINE.format(TESTS) + "\n")
        before = self.get("rules/global.md")
        first = self.wid(self.change())
        self.change("2", "Keep tests small, fast and isolated.", "keep tests small and fast")
        self.ok("undo", first)
        lines = self.get("rules/global.md").splitlines()
        self.assertIn(LINE.format(OLD), lines)
        self.assertNotIn(LINE.format(TESTS), lines)
        self.assertNotEqual(self.get("rules/global.md"), before)

    def test_rule_verbs_are_not_counted_by_run_max(self) -> None:
        self.set_config("[caps]\nrun_max = 1\n")
        self.put("rules/global.md", HEAD + LINE.format(OLD) + "\n" + LINE.format(TESTS) + "\n")
        self.change()
        self.change("2", "Keep tests small, fast and isolated.", "keep tests small and fast")
        self.assertEqual(len(self.get("rules/global.md").splitlines()), 4)


class Remove(Base):
    def test_remove_keeps_the_line_and_undo_restores_it(self) -> None:
        before = self.get("rules/global.md")
        out = self.ok("rule", "remove", "--scope", "global", "--quote", QUOTE, "1")
        self.assertNotIn(OLD, self.get("rules/global.md"))
        self.assertIn(LINE.format(OLD)[2:], self.history())
        self.ok("undo", self.wid(out))
        self.assertEqual(self.get("rules/global.md"), before)

    def test_undo_brings_back_a_scoped_file_the_remove_deleted(self) -> None:
        rel = "rules/repos/demo.md"
        self.put(rel, "# Rules: repo:demo\n\n" + LINE.format(OLD) + "\n")
        before = self.get(rel)
        out = self.ok("rule", "remove", "--scope", "repo:demo", "--quote", QUOTE, "1")
        self.assertFalse(os.path.exists(self.vp(rel)))
        self.ok("undo", self.wid(out))
        self.assertEqual(self.get(rel), before)


class AddMove(Base):
    def test_add_prints_a_write_id_that_undo_reverts(self) -> None:
        before = self.get("rules/global.md")
        out = self.ok(
            "rule", "add", "--scope", "global", "--quote", "keep tests small and fast", TESTS
        )
        self.assertIn(TESTS, self.get("rules/global.md"))
        self.ok("undo", self.wid(out))
        self.assertEqual(self.get("rules/global.md"), before)
        self.assertEqual(self.history(), "")

    def test_move_is_one_write_id_that_restores_both_files(self) -> None:
        before = self.get("rules/global.md")
        out = self.ok(
            "rule", "move", "--from", "global", "--to", "repo:demo", "--quote",
            "keep replies to at most three lines for demo", "1",
        )  # fmt: skip
        self.assertTrue(os.path.exists(self.vp("rules/repos/demo.md")))
        self.ok("undo", self.wid(out))
        self.assertEqual(self.get("rules/global.md"), before)
        self.assertFalse(os.path.exists(self.vp("rules/repos/demo.md")))

    def setUp(self) -> None:
        super().setUp()
        self.prompt("keep replies to at most three lines for demo; keep tests small", "pid00003")


class Reversal(Base):
    def test_add_of_a_reversal_says_it_reverses_the_rule(self) -> None:
        code, out = self.juno(
            "rule", "add", "--scope", "global", "--quote", QUOTE,
            "Never keep replies to at most three lines.",
        )  # fmt: skip
        self.assertEqual(code, 2, out)
        self.assertIn("reverses rule 1 of rules/global.md", out)
        self.assertNotIn("nearly the same", out)
        self.assertIn('`juno rule change --scope global --quote "<your words>" 1', out)
        self.assertNotIn("juno rule pin", out)
        self.assertEqual(self.get("rules/global.md"), HEAD + LINE.format(OLD) + "\n")

    def test_writes_jsonl_rows_are_json(self) -> None:
        self.change()
        with open(os.path.join(self.sb.state, "writes.jsonl"), encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle if line.strip()]
        verbs = sorted(str(r["verb"]) for r in rows)
        self.assertEqual(verbs, ["rule-change", "rule-history"])
