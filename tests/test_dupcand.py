"""Reworded copies of a pitfall or a self line (#8): what the engine finds on its own, what the
session-end model decides, and what the engine refuses to believe."""

import json
import os
import shlex
import time
import unittest
from typing import Any
from unittest import mock

from juno.adapters import learnio
from juno.core import doctor_dups, doctor_vault, dupcand, pitfalldup, selfmodel, topics, writegate
from juno.core.redact import redact
from tests.support import REPO
from tests.support.cardcase import CardCase
from tests.support.dupscore import Score, score
from tests.support.write import WriteCase

EXEC = (
    "zsh passes an unquoted variable that holds several file names to an exec command as one "
    "argument; use an array"
)
LOOP = "A for loop over a space-separated string runs once in zsh because it is not split"
LITERAL_EXEC = "a variable holding several words is not word-split in an exec command"
LITERAL_LOOP = "a variable holding several names is not word-split in a for loop"
QUOTE = "this is the first typed prompt"


def line(text: str, triggers: str = "-", evidence: str = "ev", day: str = "2026-11-01") -> str:
    return f"- {text} · triggers: {triggers} · {evidence}; segment abcd1234 · {day}"


class Learn(CardCase):
    """Through the session-end engine; the model's answer is a recorded one."""

    def learn(self, kind: str, *items: dict[str, Any], said: str = "ev seen") -> dict[str, Any]:
        self.dirty(said)
        raw = json.dumps({kind: list(items)})
        result, _ = learnio.apply(self.cfg(), self.seg(), raw, said, [])
        found = result[kind]
        assert isinstance(found, dict)
        return found

    def rows(self, rel: str = "pitfalls.md") -> list[str]:
        return [x for x in self.read(rel).splitlines() if x.startswith("- ")]

    def seed(self, *lines: str, rel: str = "pitfalls.md") -> None:
        self.write(rel, "# File\n\n" + "\n".join(lines) + "\n")

    def pid(self, text: str) -> str:
        return dupcand.line_id("p", text)


class Pitfalls(Learn):
    def item(self, text: str, triggers: list[str], **more: str) -> dict[str, Any]:
        return {"text": text, "evidence": "ev seen", "triggers": triggers, **more}

    def test_the_issues_word_split_pair_updates_the_line_the_model_names(self) -> None:
        for triggers in (["for-loop"], ["for-loop", "word-split"]):
            self.seed(line(LITERAL_EXEC, "word-split"))
            claim = {"same_as": self.pid(LITERAL_EXEC)}
            self.learn("pitfalls", self.item(LITERAL_LOOP, triggers, **claim))
            (kept,) = self.rows()
            self.assertIn(LITERAL_EXEC, kept)
            self.assertIn("triggers: word-split, for-loop", kept)
        self.seed(line(LITERAL_EXEC, "word-split"))
        self.learn("pitfalls", self.item(LITERAL_LOOP, ["for-loop"]))
        self.assertEqual(len(self.rows()), 2)  # nobody said that they are one

    def test_a_reworded_lesson_the_model_names_updates_the_existing_line(self) -> None:
        self.assertFalse(pitfalldup.near_text(EXEC, LOOP))
        self.seed(line(EXEC, "zsh, word-split"))
        out = self.learn(
            "pitfalls", self.item(LOOP, ["word-split", "for-loop"], same_as=self.pid(EXEC))
        )
        (kept,) = self.rows()
        self.assertIn(EXEC, kept)
        self.assertIn("triggers: zsh, word-split, for-loop ·", kept)
        self.assertTrue(kept.endswith(time.strftime(" · %Y-%m-%d")), kept)
        self.assertEqual(out["written"][0]["same_as"], "merged")

    def test_without_a_named_line_the_reworded_lesson_is_a_new_line(self) -> None:
        self.seed(line(EXEC, "zsh, word-split"))
        self.learn("pitfalls", self.item(LOOP, ["zsh", "word-split"]))
        self.assertEqual(len(self.rows()), 2)  # a shared trigger alone merges nothing

    def test_only_an_id_the_prompt_showed_is_accepted(self) -> None:
        self.seed(line(EXEC, "zsh, word-split"))
        for claim in ("pffffff", "3", EXEC):
            with self.subTest(claim):
                self.seed(line(EXEC, "zsh, word-split"))
                out = self.learn("pitfalls", self.item(LOOP, ["word-split"], same_as=claim))
                self.assertEqual(len(self.rows()), 2)
                self.assertEqual(out["written"][0]["same_as"], "unknown")

    def test_a_wrong_answer_cannot_merge_lines_that_share_only_kubectl(self) -> None:
        old = "kubectl logs shows only the newest container run; add --previous to read the crash"
        new = "Applying with a stale context changed the wrong cluster; print the context first"
        self.seed(line(old, "kubectl"))
        out = self.learn("pitfalls", self.item(new, ["kubectl"], same_as=self.pid(old)))
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(out["written"][0]["same_as"], "unrelated")

    def test_two_lessons_that_share_only_kubectl_stay_two_lines(self) -> None:
        self.seed(line("kubectl logs shows only the newest container run", "kubectl"))
        self.learn("pitfalls", self.item("Print the current context before an apply", ["kubectl"]))
        self.assertEqual(len(self.rows()), 2)

    def test_a_claim_alone_keeps_the_old_text_and_records_the_new_one(self) -> None:
        old = "An unquoted glob that matches nothing aborts the zsh command line; quote it"
        new = (
            "An unquoted variable with several names is passed as one word by zsh, so rm and "
            "docker exec see one long file name; keep the names in an array"
        )
        proof = "zsh: no matches found: *.txt; segment abcd1234"
        self.seed(
            f"- {old} · triggers: zsh, glob · guard: rm \\*.txt · error: no matches · {proof} · "
            "2026-11-01"
        )
        item = self.item(new, ["zsh", "word-split"], same_as=self.pid(old))
        out = self.learn("pitfalls", item)
        self.assertEqual(
            self.rows(),
            [
                f"- {old} · triggers: zsh, glob, word-split · guard: rm \\*.txt · error: no matches"
                f" · {proof} · {time.strftime('%Y-%m-%d')}"
            ],
        )
        (note,) = out["written"]
        self.assertEqual((note["into"], note["text"], note["evidence"]), (old, new, "ev seen"))

    def test_a_claim_on_a_line_with_no_room_for_triggers_still_sets_the_date(self) -> None:
        old = "Old lesson about word-split " + "a" * 120
        triggers = ", ".join(["word-split", *(f"trigger-number-{i}-{'x' * 30}" for i in range(4))])
        self.seed(line(old, triggers, "e" * 260))
        item = self.item("New lesson about a loop", ["word-split", "l" * 38], same_as=self.pid(old))
        with mock.patch.object(topics, "PITFALL_LINE_CHARS", len(self.rows()[0]) + 10):
            self.learn("pitfalls", item)
        (kept,) = self.rows()
        self.assertIn(old, kept)
        self.assertTrue(kept.endswith(time.strftime(" · %Y-%m-%d")), kept)

    def test_a_pair_said_to_be_different_is_not_merged_at_session_end(self) -> None:
        near = EXEC.replace("an unquoted variable that holds", "unquoted variables that hold")
        self.assertTrue(dupcand.same_lines(line(EXEC), line(near)))
        for new, claim in ((LOOP, self.pid(EXEC)), (near, self.pid(EXEC)), (near, "")):
            with self.subTest(new=new, claim=claim):
                self.seed(line(EXEC, "zsh, word-split"))
                self.write(dupcand.ACK_FILE, dupcand.add_acks("", "pitfalls.md", [EXEC, new], {}))
                out = self.learn("pitfalls", self.item(new, ["word-split"], same_as=claim))
                self.assertEqual(len(self.rows()), 2)
                self.assertEqual(out["written"][0].get("same_as"), "distinct" if claim else None)

    def test_a_merge_keeps_the_guard_and_the_error_pattern(self) -> None:
        self.seed(
            f"- {EXEC} · triggers: zsh, word-split · guard: docker exec · error: cannot remove · "
            "ev; segment abcd1234 · 2026-11-01"
        )
        self.learn("pitfalls", self.item(LOOP, ["word-split", "for-loop"], same_as=self.pid(EXEC)))
        (kept,) = self.rows()
        self.assertIn(" · guard: docker exec · error: cannot remove · ", kept)


class Self(Learn):
    OLD = "Wants the tool designed for general use"
    NEW = "Wants the tool kept generic, with nothing specific to one setup"
    REL = "self/values.md"
    Q1 = "this has to be useful for everybody, not only for my own machine"
    Q2 = "keep it generic please, nothing in it may know about my setup"

    def seed_self(self, *texts: str) -> None:
        self.seed(
            *(f'- {t} · 2026-11-01 · src: user abcd1234 · "{self.Q1}"' for t in texts), rel=self.REL
        )

    def say(self, text: str, **more: str) -> dict[str, Any]:
        item = {"file": "values", "text": text, "quote": self.Q2, **more}
        return self.learn("self", item, said=self.Q2)

    def seen(self) -> list[int]:
        return [selfmodel.parse(x).seen for x in self.rows(self.REL)]

    def test_a_repeated_preference_in_other_words_raises_the_count(self) -> None:
        self.seed_self(self.OLD)
        out = self.say(self.NEW, same_as=dupcand.line_id("s", self.OLD))
        self.assertEqual((self.seen(), out["same_as"]), ([2], {"merged": 1}))
        self.assertIn(self.OLD, self.rows(self.REL)[0])

    def test_two_subjects_that_share_common_words_stay_two_lines(self) -> None:
        fast, small = "Wants the tool kept fast", "Wants the tool kept free of dependencies"
        self.seed_self(fast)
        self.say(small)
        self.assertEqual(self.seen(), [1, 1])
        self.seed_self(fast)
        out = self.say(small, same_as=dupcand.line_id("s", fast))  # a wrong answer
        self.assertEqual((self.seen(), out["same_as"]), ([1, 1], {"unrelated": 1}))

    def test_an_unknown_id_is_a_new_line_and_a_superseded_line_is_not_shown(self) -> None:
        self.seed_self(self.OLD)
        self.assertEqual(self.say(self.NEW, same_as="s000000")["same_as"], {"unknown": 1})
        self.assertEqual(self.seen(), [1, 1])
        self.seed_self(self.OLD)
        gone = self.rows(self.REL)[0] + " · superseded 2026-11-02"
        self.seed(gone, rel=self.REL)
        claim = self.say(self.NEW, same_as=dupcand.line_id("s", self.OLD))
        self.assertEqual(claim["same_as"], {"unknown": 1})

    def test_one_segment_counts_a_line_once_however_often_the_run_repeats(self) -> None:
        self.seed_self(self.OLD)
        key = dupcand.line_id("s", self.OLD)
        for quote in (self.Q2, self.Q2, "and once more: general, not for my machine only"):
            item = {"file": "values", "text": self.NEW, "quote": quote, "same_as": key}
            out = self.learn("self", item, said=quote)
            self.assertEqual(self.seen(), [2])
        self.assertEqual(out["dropped"], {"duplicate": 1})
        joined = {"into": self.OLD, "text": self.NEW, "quote": quote}
        self.assertEqual(out["merged"], [joined])

    def test_a_private_text_of_a_claim_is_not_copied_into_the_run_row(self) -> None:
        self.seed_self(self.OLD)
        text = "Wants it general, ask jane.doe@example.com"
        out = self.say(text, same_as=dupcand.line_id("s", self.OLD))
        self.assertNotIn("jane.doe", json.dumps(out))
        self.assertEqual(self.seen(), [2])

    def test_opposite_wishes_are_not_one_line(self) -> None:
        old, new = "Wants short answers in the terminal", "Wants long answers in review documents"
        self.seed_self(old)
        out = self.say(new, same_as=dupcand.line_id("s", old))
        self.assertEqual((self.seen(), out["same_as"]), ([1, 1], {"unrelated": 1}))
        self.seed_self(old)
        twin = old.replace("short", "long")
        self.assertIsNone(writegate.duplicate([old], twin, "none"))
        self.say(twin)
        self.assertEqual(self.seen(), [1, 1])

    def test_a_self_pair_said_to_be_different_is_not_merged(self) -> None:
        for new, claim in ((self.NEW, "distinct"), (self.OLD.replace("the tool", "tools"), None)):
            self.seed_self(self.OLD)
            acks = dupcand.add_acks("", self.REL, [self.OLD, new], {})
            self.write(dupcand.ACK_FILE, acks)
            more = {"same_as": dupcand.line_id("s", self.OLD)} if claim else {}
            out = self.say(new, **more)
            self.assertEqual(self.seen(), [1, 1])
            self.assertEqual(out.get("same_as"), {claim: 1} if claim else None)

    def test_the_same_quote_again_does_not_raise_the_count(self) -> None:
        self.seed_self(self.OLD)
        key = dupcand.line_id("s", self.OLD)
        self.say(self.NEW, same_as=key)
        self.assertEqual(self.seen(), [2])
        item = {"file": "values", "text": self.NEW, "quote": self.Q1, "same_as": key}
        out = self.learn("self", item, said=self.Q1)
        self.assertEqual((self.seen(), out["dropped"]), ([2], {"duplicate": 1}))

    def test_a_line_named_as_both_repeated_and_reversed_is_reversed(self) -> None:
        self.seed_self(self.OLD)
        key = dupcand.line_id("s", self.OLD)
        out = self.say("Wants it tied to one machine", same_as=key, supersedes=key)
        self.assertEqual(out["same_as"], {"reversed": 1})
        old, new = self.rows(self.REL)
        self.assertIn("superseded", old)
        self.assertIn("Wants it tied to one machine", new)

    def test_supersedes_takes_the_id_too(self) -> None:
        self.seed_self(self.OLD)
        self.say("Wants it tied to one machine", supersedes=dupcand.line_id("s", self.OLD))
        self.assertIn("superseded", self.rows(self.REL)[0])


class Prompt(Learn):
    """The model can only name lines it sees, and on a full vault it saw none of these."""

    def fill(self) -> None:
        rule = "- 2026-01-01 · {} · src: unquoted\n"
        self.write("rules/global.md", "".join(rule.format(f"rule {n} " * 12) for n in range(60)))
        gotchas = "".join(f"- gotcha {n} about a part of the service\n" for n in range(120))
        self.write("projects/billing-api.md", "# billing-api\n\n## Gotchas\n" + gotchas)

    def test_pitfalls_and_self_lines_with_ids_survive_a_full_vault_state(self) -> None:
        self.fill()
        self.seed(
            *(line(f"Lesson number {n} about builds") for n in range(200)), line(EXEC, "word-split")
        )
        lines = [
            f'- Wants thing {n} done well · 2026-11-01 · src: user a · "q"' for n in range(250)
        ]
        self.seed(*lines, f'- {Self.OLD} · 2026-10-01 · src: user a · "q"', rel="self/values.md")
        self.dirty("the word-split bug again, and it must stay general")
        digest = "- the word-split bug again\n- it must stay general"
        state = learnio.vault_state(self.cfg(), self.seg(), digest)
        self.assertIn(f"- [{dupcand.line_id('p', EXEC)}] {EXEC}", state)
        self.assertIn(f"- [{dupcand.line_id('s', Self.OLD)}] values: {Self.OLD}", state)
        self.assertIn("rule 1", state)

    def test_every_shown_id_is_accepted_back(self) -> None:
        self.seed(*(line(f"Lesson number {n} about builds", f"build-{n}") for n in range(60)))
        self.dirty()
        state = learnio.vault_state(self.cfg(), self.seg(), "build")
        ids = [x.split("]")[0][3:] for x in state.splitlines() if x.startswith("- [p")]
        self.assertGreater(len(ids), 10)
        rows = self.read("pitfalls.md").splitlines()
        self.assertEqual(list(dupcand.closest(rows, "build", 2400)), ids)


class Normalise(unittest.TestCase):
    def test_paths_globs_quotes_and_numbers_are_one_error(self) -> None:
        same = [
            ("no matches found: --include=*.txt", "zsh: no matches found: --include=*.php"),
            ("zsh: no matches found: build/*.log", "(eval):1: no matches found: dist/*.map"),
            ("cannot remove 'a b.txt'", 'cannot remove "c.txt"'),
            ("item 4 was refused by the server", "item 12 was refused by the server"),
        ]
        for a, b in same:
            self.assertEqual(dupcand.normalised(a), dupcand.normalised(b), (a, b))
        self.assertNotEqual(
            dupcand.normalised("no matches found: x"), dupcand.normalised("command not found: x")
        )

    def test_redaction_leaves_the_ids_whole(self) -> None:
        for name in ("p123456", "s000000", "p1a2b3c"):
            self.assertEqual(redact(f"- [{name}] One"), f"- [{name}] One")

    def test_results_and_bare_system_messages_are_not_an_error_in_common(self) -> None:
        for evidence in (
            "Ran 90 tests OK",
            "src/money.py",
            "ENOENT: no such file or directory, open 'x'",
            "not found",
        ):
            self.assertEqual(dupcand.error_keys(evidence), [], evidence)
        self.assertEqual(len(dupcand.error_keys("first note; zsh: no matches found: *.txt")), 1)


class Groups(unittest.TestCase):
    def found(self, *lines: str, acked: Any = ()) -> list[list[int]]:
        return [numbers for _, numbers in dupcand.groups(list(enumerate(lines, 1)), acked)]

    def test_a_tool_name_or_a_trigger_of_half_the_file_makes_no_group(self) -> None:
        self.assertEqual(self.found(line("One", "kubectl"), line("Two", "kubectl")), [])
        many = [line(f"Lesson {n}", "billing-api") for n in range(dupcand.MAX_HOLDERS + 1)]
        self.assertEqual(self.found(*many), [])
        self.assertEqual(self.found(*many[1:]), [[1, 2, 3, 4, 5]])

    def test_groups_are_not_chained_through_one_line(self) -> None:
        rows = [line("One", "--aa"), line("Two", "--aa, --bb"), line("Three", "--bb")]
        self.assertEqual(self.found(*rows), [[1, 2], [2, 3]])

    def test_a_pair_said_to_be_different_leaves_the_group(self) -> None:
        rows = [line("One", "--aa"), line("Two", "--aa"), line("Three", "--aa")]
        acked = {dupcand.pair_key("One", "Two"), dupcand.pair_key("One", "Three")}
        self.assertEqual(self.found(*rows, acked=acked), [[2, 3]])
        self.assertEqual(self.found(*rows[:2], acked=acked), [])

    def test_doctor_shows_them_as_info_and_keeps_the_pass_line(self) -> None:
        text = "\n".join([line("One", "--aa"), line("Two", "--aa")])
        out = doctor_vault.pitfall_checks(text, "none")
        self.assertEqual([c[0] for c in out], ["PASS", "INFO"])
        self.assertIn("lines 1/2", out[1][2])
        acked = {dupcand.pair_key("One", "Two")}
        self.assertEqual(doctor_dups.pitfall_checks(text, "none", acked), [])

    def test_a_broken_record_is_ignored(self) -> None:
        text = 'x\n[]\n{"pair": [1, 2]}\n{"pair": ["b", "a"], "file": "pitfalls.md"}\n'
        self.assertEqual(dupcand.parse_acks(text, "pitfalls.md"), {("a", "b")})
        self.assertEqual(dupcand.parse_acks(text, "other.md"), frozenset())


class Verbs(WriteCase):
    A = line("Quote the pattern of the flag", "grep", "zsh: no matches found: --include=*.txt")
    B = line(
        "A star that hits nothing ends the command", "star", "no matches found: --include=*.php"
    )

    def setUp(self) -> None:
        super().setUp()
        self.put("pitfalls.md", "\n".join(["# Pitfalls", "", self.A, line("Other"), self.B]) + "\n")

    def ok(self, *argv: str) -> str:
        code, out = self.juno(*argv)
        self.assertEqual(code, 0, out)
        return out

    def distinct(self, *more: str) -> tuple[int, str]:
        return self.juno(
            "fix", "--distinct", "pitfalls.md:3,5", "--was", "Quote the pattern",
            "--was", "A star that hits", "--evidence", QUOTE, *more,
        )  # fmt: skip

    def test_consolidate_lists_the_same_error_with_other_values_in_one_group(self) -> None:
        out = self.ok("consolidate", "pitfalls.md")
        self.assertIn("(error: no matches found: --include=<v>): lines 3, 5", out)
        self.assertIn("juno fix --merge pitfalls.md:3,5", out)

    def test_not_a_duplicate_sticks_and_undo_takes_it_back(self) -> None:
        before = self.get("pitfalls.md")
        code, out = self.distinct()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.get("pitfalls.md"), before)
        self.assertNotIn("Possible duplicates", self.ok("consolidate", "pitfalls.md"))
        self.put("pitfalls.md", before.replace("# Pitfalls\n", "# Pitfalls\n\nMoved down.\n"))
        self.assertNotIn("Possible duplicates", self.ok("consolidate", "pitfalls.md"))
        self.assertIn("already recorded", self.ok(*self.moved()))
        self.ok("undo", out.split("(write ")[1].split(";")[0])
        self.assertIn("Possible duplicates", self.ok("consolidate", "pitfalls.md"))

    def moved(self) -> list[str]:
        return [
            "fix", "--distinct", "pitfalls.md:5,7", "--was", "Quote the pattern",
            "--was", "A star that hits", "--evidence", QUOTE,
        ]  # fmt: skip

    def test_a_near_duplicate_pair_can_be_called_different_too(self) -> None:
        a = line("The export job of the shop stops above ten thousand rows of orders")
        b = line("Export jobs of the shop stop above ten thousand rows of orders")
        self.put("pitfalls.md", f"{a}\n{b}\n")
        self.assertIn("group 1: lines 1, 2", self.ok("consolidate", "pitfalls.md"))
        self.ok(
            "fix", "--distinct", "pitfalls.md:1,2", "--was", "rows of orders",
            "--was", "Export jobs", "--evidence", QUOTE,
        )  # fmt: skip
        self.assertIn("no near-duplicate lines", self.ok("consolidate", "pitfalls.md"))

    def test_a_pitfall_written_by_hand_names_its_possible_duplicate(self) -> None:
        self.put("pitfalls.md", f"# Pitfalls\n\n{line(EXEC, 'zsh, word-split')}\n")
        said = "the loop printed one line for three files"
        self.prompt(said, "pid00002")
        argv = ("pitfall", LOOP, "--triggers", "zsh,word-split", "--evidence", said)
        out = self.ok(*argv)
        notice = out.strip().splitlines()[-1]
        self.assertIn("line 4 may repeat line 3 (trigger: word-split)", notice)
        self.assertEqual(len([x for x in out.splitlines() if "may repeat" in x]), 1)
        command = notice.split("two lessons: juno ")[1].replace("--evidence E", "")
        self.ok(*shlex.split(command), "--evidence", said)
        self.assertNotIn("Possible duplicates", self.ok("consolidate", "pitfalls.md"))
        merge = notice.split("One lesson: juno ")[1].split("; two lessons")[0]
        self.ok(*shlex.split(merge.replace("--evidence E", ""))[:-1], "--evidence", said, "- One")
        self.assertIn("- One", self.get("pitfalls.md"))

    def test_a_hand_written_pitfall_is_not_merged_into_one_said_to_be_different(self) -> None:
        near = EXEC.replace("an unquoted variable that holds", "unquoted variables that hold")
        said = "the loop printed one line for three files"
        self.prompt(said, "pid00002")
        text = f"# Pitfalls\n\n{line(EXEC, 'zsh, word-split')}\n"
        argv = ("pitfall", near, "--triggers", "word-split", "--evidence", said)
        self.put("pitfalls.md", text)
        self.put(dupcand.ACK_FILE, dupcand.add_acks("", "pitfalls.md", [EXEC, near], {}))
        self.assertNotIn("may repeat", self.ok(*argv))
        self.assertIn(line(EXEC, "zsh, word-split"), self.get("pitfalls.md"))
        self.assertIn(f"- {near} ·", self.get("pitfalls.md"))

    def test_wrong_arguments_are_refused_and_write_nothing(self) -> None:
        self.assertEqual(self.distinct("some new text")[0], 2)
        argv = self.moved()
        argv[2] = "pitfalls.md:3"
        self.assertEqual(self.juno(*argv)[0], 2)
        self.assertEqual(self.juno(*self.moved())[0], 2)  # --was does not match those lines
        self.assertFalse(os.path.exists(self.vp(dupcand.ACK_FILE)))


class OtherCase(unittest.TestCase):
    """Lines that share most words and differ in the one that matters are two lessons."""

    ERROR = "zsh: no matches found: --include=*.py"

    def merges(self, a: str, b: str, preset: str = "none") -> set[bool]:
        """Both ways round: which line is the older one changes nothing."""
        return {dupcand.same_lines(line(x), line(y), preset) for x, y in ((a, b), (b, a))}

    def test_a_different_number_place_time_or_negation_keeps_two_lines(self) -> None:
        cases = [
            ("Restart the worker {} the queue is drained on the host", "before", "after"),
            (
                "Point the client at the {} database when you check a report",
                "staging",
                "production",
            ),
            ("Pass the context {} to kubectl when you restart the service", "dev", "prod"),
            ("{} rebuild the search index while the import job is running", "Always", "Never"),
            ("Start the import job {} the cache flag on a large table", "with", "without"),
            ("Give the import job {} workers on a large customer table", "2", "16"),
            ("The export plugin needs version {} of the client library", "v2.3", "v3.0"),
            ("The build cache must be {} while the import job is running", "enabled", "disabled"),
            ("Use the {} profile for the import job of the search service", "local", "remote"),
        ]
        for text, x, y in cases:
            a, b = text.format(x), text.format(y)
            self.assertTrue(pitfalldup.near_text(a, b), text)
            self.assertEqual(self.merges(a, b), {False}, text)

    def test_the_turkish_pairs(self) -> None:
        cases = [
            ("Kuyruk boşaldıktan {} servisi yeniden başlat ve logları kontrol et", "önce", "sonra"),
            ("Raporu kontrol ederken istemciyi {} veritabanına bağla", "canlı", "test"),
            ("Aktarım işi çalışırken arama önbelleği {} olmalı", "açık", "kapalı"),
            ("Aktarım işi büyük tabloda {} işçi ile çalışır", "iki", "sekiz"),
        ]
        for text, x, y in cases:
            a, b = text.format(x), text.format(y)
            self.assertTrue(pitfalldup.near_text(a, b, "tr"), text)
            self.assertEqual(self.merges(a, b, "tr"), {False}, text)
        yes = "Aktarım işi çalışırken arama dizini yeniden kurulmalı"
        self.assertEqual(self.merges(yes, yes.replace("malı", "maz"), "tr"), {False})

    def test_the_same_words_in_the_other_order_are_the_opposite_advice(self) -> None:
        a = "Use the queue client in the import job, not the plain socket"
        b = "Use the plain socket in the import job, not the queue client"
        self.assertEqual(self.merges(a, b), {False})
        a = "Run the migration before the deploy and the smoke check after the deploy"
        b = "Run the migration after the deploy and the smoke check before the deploy"
        self.assertEqual(self.merges(a, b), {False})

    def test_a_line_that_only_adds_a_plain_reason_is_the_same_lesson(self) -> None:
        a = "In zsh, quote a glob that may match nothing"
        for b, want in (
            ("In zsh, always quote a glob that may match nothing, because the command stops", True),
            ("In zsh, quote a glob that may match nothing, or the command does not start", False),
            ("In zsh, quote a glob that may match nothing before you run 2 commands", False),
        ):
            self.assertEqual(self.merges(a, b), {want}, b)

    def test_one_error_joins_no_two_lessons(self) -> None:
        old = line("Quote the value of --include in zsh", "--include", self.ERROR)
        for text in (
            "The vendor folder needs its own ignore file",
            "A zsh command fails there",
            "A star needs a quote there",
        ):
            new = line(text, "--include", self.ERROR)
            self.assertFalse(dupcand.same_lines(old, new), text)
            self.assertEqual(len(dupcand.groups([(1, old), (2, new)])), 1, text)  # listed


class Labelled(unittest.TestCase):
    """Precision and recall on tests/fixtures/dup_pairs.json. The rules were chosen on the `tune`
    half; the `check` half was scored once, after they were fixed. The numbers are pinned so a
    change of the rules shows what it costs. The model's part is not measured here:
    `python -m tests.probes.dup_model` does that."""

    def pairs(self) -> list[dict[str, Any]]:
        with open(os.path.join(REPO, "tests", "fixtures", "dup_pairs.json"), encoding="utf-8") as f:
            pairs: list[dict[str, Any]] = json.load(f)["pairs"]
        return pairs

    def test_the_set_is_large_enough_and_half_duplicates(self) -> None:
        for kind, least in (("pitfall", 20), ("self", 10)):
            for half in ("tune", "check"):
                rows = [p for p in self.pairs() if (p["kind"], p["half"]) == (kind, half)]
                self.assertEqual(sum(p["same"] for p in rows) * 2, len(rows), (kind, half))
            self.assertGreaterEqual(sum(p["kind"] == kind for p in self.pairs()), least)

    def got(self, kind: str, half: str, step: str) -> Score:
        rows = [p for p in self.pairs() if (p["kind"], p["half"]) == (kind, half)]
        steps = {
            ("pitfall", "auto"): lambda a, b: dupcand.same_lines(line(a["text"]), line(b["text"])),
            ("pitfall", "listed"): lambda a, b: bool(
                dupcand.groups(
                    [
                        (n, line(x["text"], ", ".join(x["triggers"]), x["evidence"]))
                        for n, x in enumerate((a, b), 1)
                    ]
                )
            ),
            ("pitfall", "believed"): lambda a, b: dupcand.related(
                line(a["text"], ", ".join(a["triggers"]), a["evidence"]),
                b["text"], b["triggers"], b["evidence"],
            ),
            ("self", "auto"): lambda a, b: (
                writegate.duplicate([a["text"]], b["text"], "none") is not None
            ),
            ("self", "believed"): lambda a, b: dupcand.related_self(a["text"], b["text"]),
        }  # fmt: skip
        return score((p["same"], steps[kind, step](p["a"], p["b"])) for p in rows)

    def test_merging_without_the_model_joins_no_different_pair_and_misses_most_copies(self) -> None:
        self.assertEqual(self.got("pitfall", "tune", "auto"), Score(0, 0, 6))
        self.assertEqual(self.got("pitfall", "check", "auto"), Score(0, 0, 6))
        self.assertEqual(self.got("self", "tune", "auto"), Score(0, 0, 4))
        self.assertEqual(self.got("self", "check", "auto"), Score(0, 0, 3))

    def test_the_possible_duplicates_list(self) -> None:
        tune, check = (self.got("pitfall", half, "listed") for half in ("tune", "check"))
        self.assertEqual((tune, check), (Score(6, 2, 0), Score(4, 3, 2)))
        self.assertEqual((round(tune.precision, 2), tune.recall), (0.75, 1.0))
        self.assertEqual((round(check.precision, 2), round(check.recall, 2)), (0.57, 0.67))

    def test_what_a_claim_of_the_model_may_join(self) -> None:
        """Recall is what counts here; the wrong pairs it lets through are the model's to refuse."""
        self.assertEqual(self.got("pitfall", "tune", "believed"), Score(6, 4, 0))
        self.assertEqual(self.got("pitfall", "check", "believed"), Score(6, 4, 0))
        self.assertEqual(self.got("self", "tune", "believed"), Score(4, 2, 0))
        self.assertEqual(self.got("self", "check", "believed"), Score(2, 1, 1))


if __name__ == "__main__":
    unittest.main()
