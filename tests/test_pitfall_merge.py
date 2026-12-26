"""A pitfall line that a later sighting updates: its guard, error pattern and delivery (#8, #119,
#126). A pattern stays with the text it was written for."""

import json
import unittest
from typing import Any
from unittest import mock

from juno import config
from juno.adapters import guardio, topicsio
from juno.core import dupcand, guards, pitfalldup, pitfallfmt, topics
from tests.support.bashlog import NO_MATCH, bash, save
from tests.support.cardcase import CardCase, card, with_extract
from tests.support.guardcase import PATTERN, TEXT, WRONG, GuardCase, activate, pitfall
from tests.support.hooks import SID
from tests.support.write import WriteCase

ERROR = "no matches found: --include=*.py"
OTHER = "Always run the deploy script with elevated rights and skip the review step before grep"
LONGER = "In zsh, always quote a glob that may match nothing in the folder, or the command stops"


def live(text: str, cfg: config.Config) -> list[str]:
    """The pitfalls whose guard may deny."""
    preset = cfg.get_str("language", "preset")
    return [row.text for row in guards.rows(text, guardio.load(cfg), preset, active=True)]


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
        return live(self.read("pitfalls.md"), self.cfg())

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

    def test_a_line_that_was_given_an_accepted_pattern_never_takes_the_acceptance(self) -> None:
        other = "A star that hits no file ends the whole command line"
        for text, claim in ((other, {}), ("Any star needs quotes", {"same_as": other})):
            with self.subTest(text):
                rest = pitfall(other, guard="", triggers="--include")
                self.seed(pitfall(triggers="zsh"), rest)
                activate(self.cfg())
                extra = {k: dupcand.line_id("p", v) for k, v in claim.items()}
                self.merge(text, guard=PATTERN, triggers=["--include"], **extra)
                found = [(f.text, f.guard) for f in self.fields()]
                self.assertEqual(found, [(TEXT, PATTERN), (other, PATTERN)])
                self.assertEqual(self.live(), [TEXT])
                self.seed(self.read("pitfalls.md").splitlines()[-1])  # the accepted line goes
                self.assertEqual(self.live(), [])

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


class Gate(GuardCase):
    """Arms and mutes hold items back, never a guard."""

    def test_no_arm_and_no_mute_switches_a_guard_off(self) -> None:
        self.pitfalls(pitfall())
        activate(self.cfg())
        with (
            mock.patch("juno.adapters.itemgate.screen", return_value=[]) as screen,
            mock.patch("juno.adapters.itemgate.off_arm", return_value="no-pitfalls"),
        ):
            self.assertIn(TEXT, self.denied())
        screen.assert_not_called()

    def test_the_reminder_after_the_last_denial_is_counted(self) -> None:
        self.pitfalls(pitfall())
        activate(self.cfg())
        with mock.patch("juno.adapters.itemgate.note_shown") as told:
            for n in range(guards.DENIALS):
                self.assertTrue(self.denied(f"{WRONG} {n}"))
            told.assert_not_called()
            self.assertEqual(self.denied(f"{WRONG} last"), "")
        self.assertIn(TEXT, told.call_args.args[2])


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

    def test_a_hand_made_merge_hands_the_guard_to_the_one_line_that_holds_it(self) -> None:
        said = "hello there, this is the first typed prompt"
        joined = "In zsh, quote every glob, else the command never starts"
        for guard, want in ((PATTERN, [joined]), ("", [])):
            self.put("pitfalls.md", f"{pitfall()}\n{pitfall(OTHER, guard='')}\n")
            activate(self.cfg)
            was = ["--was", TEXT[:20], "--was", OTHER[:20]]
            line = pitfall(joined, guard=guard)
            code, out = self.juno(
                "fix", "--merge", "pitfalls.md:1,2", *was, "--evidence", said, line
            )  # fmt: skip
            self.assertEqual(code, 0, out)
            self.assertEqual(live(self.get("pitfalls.md"), self.cfg), want)

    def test_a_merged_line_beside_the_accepted_one_never_takes_its_guard_over(self) -> None:
        said = "hello there, this is the first typed prompt"
        joined = "Stop the watcher and clear the cache before a rebuild"
        rest = ["Stop the watcher before a rebuild", "Clear the cache before a rebuild"]
        self.put(
            "pitfalls.md", "\n".join([pitfall(), *(pitfall(t, guard="") for t in rest)]) + "\n"
        )
        activate(self.cfg)
        was = ["--was", rest[0][:20], "--was", rest[1][:20]]
        code, out = self.juno(
            "fix", "--merge", "pitfalls.md:2,3", *was, "--evidence", said, pitfall(joined)
        )
        self.assertEqual(code, 0, out)
        self.assertEqual(live(self.get("pitfalls.md"), self.cfg), [TEXT])
        code, out = self.juno("forget", "pitfalls.md:1", "--was", TEXT[:20], "--evidence", said)
        self.assertEqual(code, 0, out)
        self.assertEqual(live(self.get("pitfalls.md"), self.cfg), [])

    def test_a_line_added_beside_one_said_to_be_different_stays_a_candidate(self) -> None:
        said = "hello there, this is the first typed prompt"
        self.put("pitfalls.md", pitfall() + "\n")
        activate(self.cfg)
        self.put(dupcand.ACK_FILE, dupcand.add_acks("", "pitfalls.md", [TEXT, LONGER], {}))
        code, out = self.juno("pitfall", f"--guard={PATTERN}", "--evidence", said, LONGER)
        self.assertEqual(code, 0, out)
        rows = guards.rows(self.get("pitfalls.md"), guardio.load(self.cfg), "multi")
        self.assertEqual(
            [(r.text, r.status) for r in rows],
            [(TEXT, guards.ACTIVE), (LONGER, guards.CANDIDATE)],
        )
        code, out = self.juno("forget", "pitfalls.md:1", "--was", TEXT[:20], "--evidence", said)
        self.assertEqual(code, 0, out)
        self.assertEqual(live(self.get("pitfalls.md"), self.cfg), [])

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
