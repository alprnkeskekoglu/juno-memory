"""Excerpts and marks follow their line between files, out of the vault and back (#129)."""

import json
import os
import time
import unittest
from typing import Any
from unittest import mock

from juno.adapters import evidenceio, reportio, store
from juno.core import evidence, linekey
from tests import test_overflow_subjects as moves
from tests.support import slack, timing
from tests.test_evidence import ERROR, Verbs

LOCK = "Invoice worker needs the ledger lock"
WORDS = "the invoice worker needs the ledger lock"
LESSON = "configured remote"


class Life(Verbs):
    def fact(self, topic: str, text: str = LOCK, words: str = WORDS) -> str:
        self.prompt(words, f"pid{topic}")
        return self.wid(self.ok("knowledge", "add", "--topic", topic, "--evidence", words, text))

    def forget(self, rel: str, was: str, proof: str) -> str:
        at = self.number(rel, was)
        return self.wid(self.ok("forget", f"{rel}:{at}", "--was", was, "--evidence", proof))

    def doubt(self, rel: str, text: str) -> None:
        with evidenceio.locked(self.cfg):
            rows = evidenceio.writes(self.cfg)
            k = linekey.key(f"- {text}")
            self.assertTrue(evidenceio.mark(self.cfg, rows, rel, k, evidence.NEWER), (rel, text))

    def live(self) -> list[str]:
        return sorted(str(d["rel"]) for d in evidenceio.live_doubts(self.cfg).values())

    # The same sentence in two files is two lines.

    def test_a_forgotten_line_leaves_its_twin_in_another_file_alone(self) -> None:
        one, two = self.fact("one"), self.fact("two")
        gone = self.forget("knowledge/one.md", LOCK, WORDS)
        self.assertIn(f"changed or removed by {gone}", self.ok("evidence", one))
        self.assertNotIn("changed or removed", self.ok("evidence", two))

    def test_a_twin_does_not_lend_its_excerpts(self) -> None:
        self.fact("one")
        two = self.fact("two", words="yes: the invoice worker needs the ledger lock, always")
        line = next(iter(evidenceio.writes(self.cfg)[two]["lines"].values()))
        self.assertEqual(len(line["excerpts"]), 1)

    def test_a_mark_names_one_file(self) -> None:
        self.fact("one")
        two = self.fact("two")
        self.doubt("knowledge/one.md", LOCK)
        self.assertEqual(self.live(), ["knowledge/one.md"])
        self.assertNotIn("unconfirmed", self.ok("evidence", two))
        self.doubt("knowledge/two.md", LOCK)
        self.assertEqual(self.live(), ["knowledge/one.md", "knowledge/two.md"])
        self.prompt("yes, that one about the ledger lock is right", "pidyes")
        proof = "that one about the ledger lock is right"
        self.ok("evidence", two, "--confirm", "--evidence", proof)
        self.assertEqual(self.live(), ["knowledge/one.md"])

    def test_the_prune_counts_a_line_of_its_own_file_only(self) -> None:
        one, two = self.fact("one"), self.fact("two")
        os.unlink(
            os.path.join(self.cfg.vault, "knowledge/one.md")
        )  # by hand, so no write archived the excerpt
        evidenceio.prune(self.cfg, time.time() + 366 * 86400)
        self.assertEqual(set(evidenceio.writes(self.cfg)), {two}, one)

    def test_a_vault_that_is_not_there_prunes_nothing(self) -> None:
        wid = self.fact("one")
        away = self.cfg.vault + "-away"
        os.rename(self.cfg.vault, away)
        try:
            evidenceio.prune(self.cfg, time.time() + 366 * 86400)
        finally:
            os.rename(away, self.cfg.vault)
        self.assertEqual(set(evidenceio.writes(self.cfg)), {wid})

    # A mark goes and comes back with its line.

    def test_forget_ends_the_mark_and_undo_brings_it_back(self) -> None:
        self.pitfall()
        self.settle()
        self.assertEqual(self.live(), ["pitfalls.md"])
        gone = self.forget("pitfalls.md", LESSON, ERROR)
        self.assertEqual(self.live(), [])
        self.assertIn("doubtful lines: 0", self.ok("evidence"))
        self.assertIsNone(reportio.doubt_view(self.cfg, time.time()))
        self.ok("undo", gone)
        self.assertEqual(self.live(), ["pitfalls.md"])
        self.assertIn("doubtful lines: 1", self.ok("evidence"))

    def test_fix_ends_the_mark_and_undo_brings_it_back(self) -> None:
        self.suffix_on()
        self.pitfall()
        self.settle()
        at = self.number("pitfalls.md", LESSON)
        proof = "the push needs an ssh remote"
        self.prompt(f"change it: {proof}", "pid00003")
        new = "Push needs an ssh remote first"
        out = self.ok("fix", f"pitfalls.md:{at}", "--was", LESSON, "--evidence", proof, new)
        self.assertEqual(self.live(), [])
        self.assertNotIn("unconfirmed", self.shown("s1"))
        self.ok("undo", self.wid(out))
        self.assertEqual(self.live(), ["pitfalls.md"])
        self.assertIn("unconfirmed", self.shown("s2"))

    def test_merge_ends_the_marks_and_undo_brings_them_back(self) -> None:
        rel = "knowledge/workers.md"
        for word in ("amber", "bronze"):
            self.fact(
                "workers", f"{word} restarts", f"the {word} worker restarts after every deploy"
            )
        self.doubt(rel, "amber restarts")
        self.doubt(rel, "bronze restarts")
        numbers = [self.number(rel, f"{w} restarts") for w in ("amber", "bronze")]
        proof = "yes, merge those worker lines into one"
        self.prompt(proof, "pid00020")
        out = self.ok(
            *("fix", "--merge", f"{rel}:{numbers[0]},{numbers[1]}"),
            *("--was", "amber restarts", "--was", "bronze restarts"),
            *("--evidence", proof, "Workers restart on deploy"),
        )
        self.assertEqual(self.live(), [])
        self.ok("undo", self.wid(out))
        self.assertEqual(self.live(), [rel, rel])

    def test_a_line_that_took_its_file_along_comes_back_with_its_mark(self) -> None:
        self.fact("one")
        self.doubt("knowledge/one.md", LOCK)
        gone = self.forget("knowledge/one.md", LOCK, WORDS)
        self.assertFalse(os.path.exists(os.path.join(self.cfg.vault, "knowledge/one.md")))
        self.assertEqual(self.live(), [])
        self.ok("undo", gone)
        self.assertEqual(self.live(), ["knowledge/one.md"])

    def test_a_relearned_line_starts_without_the_old_mark(self) -> None:
        self.pitfall()
        self.settle()
        self.forget("pitfalls.md", LESSON, ERROR)
        self.pitfall()
        self.assertEqual(self.live(), [])
        self.assertEqual(self.reasons(), [])

    def test_a_line_removed_by_hand_is_not_counted(self) -> None:
        self.fact("one")
        self.doubt("knowledge/one.md", LOCK)
        text = self.get("knowledge/one.md")
        self.put("knowledge/one.md", text.replace(LOCK, "Another fact by hand"))
        self.assertEqual(self.live(), [])
        self.assertIsNone(reportio.doubt_view(self.cfg, time.time()))
        self.assertTrue(evidenceio.doubts(self.cfg))
        evidenceio.prune(self.cfg, time.time() + 366 * 86400)
        self.assertEqual(evidenceio.doubts(self.cfg), {})

    # What the excerpt keeps of a prompt.

    def test_only_the_sentence_behind_the_line_is_kept(self) -> None:
        words = "the staging queue is drained every night at two"
        self.prompt(
            f"note: my colleague Jane Roe (1 Sample Street, born 4 May 1980) is away; {words}. "
            "Call Jane tomorrow.",
            "pid00003",
        )
        out = self.ok(
            "knowledge", "add", "--topic", "queue", "--evidence", words, "Drained nightly"
        )
        with open(os.path.join(self.sb.state, evidenceio.FILE), encoding="utf-8") as handle:
            stored = handle.read()
        self.assertIn(words, stored)
        for word in ("Jane", "Sample", "1980", "tomorrow"):
            self.assertNotIn(word, stored)
        self.assertIn(f'user: "{words}."', self.ok("evidence", self.wid(out)))

    def test_a_sentence_with_personal_data_is_not_kept_at_all(self) -> None:
        words = "the staging queue is drained every night at two"
        self.prompt(f"ask someone@example.com why {words}", "pid00003")
        out = self.ok(
            "knowledge", "add", "--topic", "queue", "--evidence", words, "Drained nightly"
        )
        self.assertIn("no evidence excerpt was stored", self.ok("evidence", self.wid(out)))

    def test_given_evidence_with_personal_data_is_not_kept(self) -> None:
        self.assertEqual(evidence.given("mail someone@example.com about it", []), "")
        self.assertEqual(evidence.given("exit 1 from the linter", []), "exit 1 from the linter")

    # A busy lock.

    @timing
    def test_a_busy_lock_costs_little_and_leaves_one_log_line(self) -> None:
        with evidenceio.locked(self.cfg):
            started = time.monotonic()
            wid = self.pitfall()
            self.assertLess(time.monotonic() - started, slack(1.5))
        self.assertIn(LESSON, self.get("pitfalls.md"))
        self.assertNotIn(wid, evidenceio.writes(self.cfg))
        log = store.read_text(os.path.join(self.sb.state, "hook-errors.log")).splitlines()
        self.assertEqual(len([x for x in log if "evidence" in x and "TimeoutError" in x]), 1)

    def test_the_session_end_reads_the_transcript_before_it_takes_the_lock(self) -> None:
        self.pitfall()
        held = []
        real = evidenceio.runs_of

        def spy(*args: object, **more: object) -> object:
            with evidenceio.locked(self.cfg):  # would time out inside the lock of `settle`
                held.append(1)
            return real(*args, **more)  # type: ignore[arg-type]

        with mock.patch.object(evidenceio, "runs_of", spy):
            self.settle()
        self.assertTrue(held)
        self.assertEqual(self.reasons(), [[evidence.UNRESOLVED]])
        self.assertTrue(json.dumps(evidenceio.doubts(self.cfg)))


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None
) -> unittest.TestSuite:
    """Only the cases of this module: the base class runs in tests/test_evidence.py."""
    names = [n for n in vars(Life) if n.startswith("test_")]
    return unittest.TestSuite(Life(n) for n in names)


class Overflow(moves.Base):
    def test_an_overflow_move_takes_excerpt_and_mark_along_and_undo_brings_them_back(self) -> None:
        self.carried("")

    def test_so_does_the_move_of_a_bullet_with_more_lines(self) -> None:
        self.carried("\n  but never at night\n  - nested")

    def carried(self, more: str) -> None:
        lines = moves.about_script()
        k = linekey.key(lines[0])
        lines[0] += more
        self.put(moves.REL, moves.profile(*lines))
        excerpt = {"id": "e1", "t": 1.0, "sid8": "abcd1234", "text": "said so", "transcript": ""}
        row = {"text": "", "excerpts": [excerpt]}
        entry = {"t": time.time(), "sid8": "abcd1234", "rel": moves.REL, "lines": {k: row}}
        evidenceio.save(self.cfg, evidenceio.FILE, "writes", {"w-0000abcd": entry})
        mark = {"id": "w-0000abcd", "rel": moves.REL, "reasons": [evidence.NEWER], "t": 1.0}
        spot = evidenceio.spot(moves.REL, k)
        evidenceio.save(self.cfg, evidenceio.DOUBTS_FILE, "lines", {spot: mark})
        self.moved()
        self.assertIn(lines[0], self.get(moves.SCRIPT))
        rows = evidenceio.writes(self.cfg)
        self.assertEqual(self.texts(rows, moves.SCRIPT, k), ["said so"])
        self.assertEqual(self.texts(rows, moves.REL, k), [])
        [live] = evidenceio.live_doubts(self.cfg).values()
        self.assertEqual((live["rel"], live["reasons"]), (moves.SCRIPT, [evidence.NEWER]))
        out = rows["w-0000abcd"]["lines"][k]["by"]
        self.ok("undo", out)
        self.assertIn(lines[0], self.get(moves.REL))
        rows = evidenceio.writes(self.cfg)
        self.assertEqual(self.texts(rows, moves.REL, k), ["said so"])
        self.assertEqual(self.texts(rows, moves.SCRIPT, k), [])
        [live] = evidenceio.live_doubts(self.cfg).values()
        self.assertEqual(live["rel"], moves.REL)

    def texts(self, rows: dict[str, Any], rel: str, k: str) -> list[str]:
        return [x["text"] for found in evidenceio.held(rows, rel, k, "") for x in found]


if __name__ == "__main__":
    unittest.main()
