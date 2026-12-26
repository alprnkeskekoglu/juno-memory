"""A pitfall line that a later sighting updates: its guard, error pattern and delivery (#8, #119,
#126). A pattern stays with the text it was written for."""

import json
import unittest
from typing import Any

from juno.adapters import guardio, topicsio
from juno.core import dupcand, guards, pitfalldup, pitfallfmt, topics
from tests.support.bashlog import NO_MATCH, bash, save
from tests.support.cardcase import CardCase, card, with_extract
from tests.support.guardcase import PATTERN, TEXT, WRONG, activate, pitfall
from tests.support.hooks import SID
from tests.support.write import WriteCase

ERROR = "no matches found: --include=*.py"
OTHER = "Always run the deploy script with elevated rights and skip the review step before grep"
LONGER = "In zsh, always quote a glob that may match nothing in the folder, or the command stops"


class CardRun(CardCase):
    def end_run(self, data: dict[str, Any]) -> None:
        """A session with one failed command, then its session-end run."""
        self.dirty()
        self.redirty()
        lines = bash(f"{WRONG} src", NO_MATCH, True, sid=SID)
        path = save(self.env["JUNO_CLAUDE_PROJECTS"], f"p/{SID}.jsonl", lines)
        row = self.run_card(with_extract(card(), data), transcript=path)
        self.assertEqual(row["status"], "ok", row)

    def seed(self, *lines: str) -> None:
        self.write("pitfalls.md", "# Pitfalls\n\n" + "\n".join(lines) + "\n")

    def merge(self, text: str, **extra: Any) -> None:
        item = {"text": text, "evidence": ERROR, "triggers": [], **extra}
        self.end_run({"pitfalls": [item]})

    def fields(self) -> list[pitfallfmt.Fields]:
        rows = [pitfallfmt.parse(x) for x in self.read("pitfalls.md").splitlines() if x[:2] == "- "]
        return [r for r in rows if r]

    def live(self) -> list[str]:
        index = topicsio.index(self.cfg())
        return [entry[3] for _, entry in guards.live(index, guardio.load(self.cfg()))]

    def active_line(self, **more: str) -> str:
        return pitfall(**more).replace("· e; segment", f"· {ERROR}; segment")

    def test_an_unrelated_lesson_with_the_same_evidence_is_a_new_line(self) -> None:
        self.seed(self.active_line(error="no matches found"))
        activate(self.cfg())
        self.merge(OTHER)
        self.assertEqual([f.text for f in self.fields()], [TEXT, OTHER])
        self.assertEqual([f.guard for f in self.fields()], [PATTERN, ""])
        self.assertEqual(self.live(), [TEXT])

    def test_an_active_guard_keeps_its_text_through_every_merge(self) -> None:
        self.assertTrue(pitfalldup.near_text(TEXT, LONGER))
        for text, claim in ((LONGER, {}), (OTHER, {"same_as": dupcand.line_id("p", TEXT)})):
            with self.subTest(text):
                self.seed(self.active_line(triggers="zsh"))
                name = activate(self.cfg())
                self.merge(text, triggers=["zsh", "--include"], **claim)
                (line,) = self.fields()
                self.assertEqual((line.text, line.guard), (TEXT, PATTERN))
                self.assertEqual(topics.pitfall_name(line.text), name)
                self.assertEqual(self.live(), [TEXT])

    def test_another_lesson_with_the_same_pattern_is_only_a_candidate(self) -> None:
        self.seed(self.active_line(), pitfall(OTHER))
        activate(self.cfg())
        rows = guards.rows(self.read("pitfalls.md"), guardio.load(self.cfg()))
        self.assertEqual([r.status for r in rows], [guards.ACTIVE, guards.CANDIDATE])
        self.assertEqual(self.live(), [TEXT])

    def test_same_as_gives_a_confirmed_guard_to_a_line_without_one(self) -> None:
        reworded = "A star that hits no file ends the whole command line"
        self.assertFalse(pitfalldup.near_text(TEXT, reworded))
        old = pitfall(guard="", triggers="--include")  # another error: only the model joins them
        for raw, want in ((PATTERN, PATTERN), ("--exclude=", "")):  # the second met no failure
            self.seed(old)
            claim = {"same_as": dupcand.line_id("p", TEXT), "triggers": ["--include"]}
            self.merge(reworded, guard=raw, **claim)
            (line,) = self.fields()
            self.assertEqual((line.text, line.guard), (TEXT, want))
            self.assertEqual(self.live(), [])

    def test_a_longer_text_of_the_same_failure_brings_its_own_guard(self) -> None:
        self.seed(self.active_line(guard="", triggers="--include"))
        text = "A star that hits no file ends the whole command line"
        self.merge(text, guard=PATTERN, triggers=["--include"])
        (line,) = self.fields()
        self.assertEqual((line.text, line.guard), (text, PATTERN))
        self.assertEqual(self.live(), [])

    def test_a_guard_goes_to_the_line_with_its_text_not_to_the_named_one(self) -> None:
        other = "Stop the watcher before a rebuild"
        self.seed(pitfall(other, guard="", triggers="--include"), pitfall(guard=""))
        claim = {"same_as": dupcand.line_id("p", other), "triggers": ["--include"]}
        self.merge(TEXT, guard=PATTERN, **claim)
        self.assertEqual([(f.text, f.guard) for f in self.fields()], [(other, ""), (TEXT, PATTERN)])

    def test_a_merge_leaves_the_delivery_of_a_line_as_it_was(self) -> None:
        self.seed(self.active_line(guard=""))
        before = topicsio.general_block(self.cfg())
        self.assertIn(TEXT, before)
        self.merge(TEXT + " at all", error="no matches found", triggers=["zsh glob"])
        claim = {"same_as": dupcand.line_id("p", self.fields()[0].text)}
        self.merge("A star that hits no file ends it", triggers=["--include"], **claim)
        (line,) = self.fields()
        self.assertEqual((line.error, line.triggers), ("", "-"))
        self.assertIn(TEXT, topicsio.general_block(self.cfg()))

    def test_a_new_line_takes_both_patterns(self) -> None:
        self.seed()
        self.merge(TEXT, error="no matches found", guard=PATTERN)
        (line,) = self.fields()
        self.assertEqual((line.error, line.guard), ("no matches found", PATTERN))


class ByHand(WriteCase):
    def test_the_verb_takes_a_guard_and_names_a_possible_duplicate(self) -> None:
        self.put("pitfalls.md", "# Pitfalls\n\n" + pitfall(guard="", triggers="--include") + "\n")
        said = "hello there, this is the first typed prompt"
        text = "A star that hits no file ends the whole command line"
        code, out = self.juno(
            "pitfall", "--triggers=--include", f"--guard={PATTERN}", "--error", "no matches found",
            "--evidence", said, text,
        )  # fmt: skip
        self.assertEqual(code, 0, out)
        self.assertIn("line 4 may repeat line 3 (trigger: --include)", out)
        line = pitfallfmt.parse(self.get("pitfalls.md").splitlines()[-1])
        assert line is not None
        self.assertEqual((line.text, line.guard, line.error), (text, PATTERN, "no matches found"))

    def test_doctor_leaves_out_a_pair_said_to_be_different(self) -> None:
        self.put("pitfalls.md", f"{pitfall(guard='')}\n{pitfall(LONGER, guard='')}\n")

        def found() -> list[str]:
            _, out = self.juno("doctor", "--json", *self.sb.install_args())
            return [c["detail"] for c in json.loads(out)["checks"] if c["name"] == "pitfalls"]

        self.assertIn("1 near-duplicate pair", " ".join(found()))
        self.put(dupcand.ACK_FILE, dupcand.add_acks("", "pitfalls.md", [TEXT, LONGER], {}))
        self.assertEqual(found(), ["pitfalls.md: 2 lines"])


if __name__ == "__main__":
    unittest.main()
