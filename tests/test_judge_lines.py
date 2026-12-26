"""What a judgement may touch (#125): only the lines a session was shown, only the sessions the
judge was asked about, only the labels the user gave."""

import os
import time
import unittest
from typing import Any

from juno.adapters import evidenceio, firesio, judgeio, judgeview, stalefix
from juno.adapters.learnkinds import judgements
from juno.cmd import doctor_judge
from juno.core import evidence, judge, linekey
from tests.support.cardcase import SID, card, with_extract
from tests.test_judge import KNOWLEDGE, NOW, SessionEnd, Weekly

ONE, TWO = "j1a2b3c", "jabcdef"
PORT = "- Port is 8443 in staging · src: user abcd1234 · 2026-01-01"
LOGS = "- Logs live in the ops bucket · src: user abcd1234 · 2026-01-01"
FORCE = "- Never --force on the shared branch · src: user abcd1234 · 2026-01-01"
HEAD = "---\ntitle: Push facts\ntriggers: zebra push, --force\n"
FILE = "knowledge/push.md"


class Typed(unittest.TestCase):
    def test_a_word_counts_only_with_its_id(self) -> None:
        for text, wanted in (
            (f"{ONE} used", {ONE: "used"}),
            (f"{ONE} was used, yes", {ONE: "used"}),
            (f"{ONE}=not_relevant {TWO}=used", {ONE: "not_relevant", TWO: "used"}),
            (f"{ONE} used, {TWO} not relevant", {ONE: "used", TWO: "not_relevant"}),
            (f"{ONE} and {TWO} not relevant", {ONE: "not_relevant", TWO: "not_relevant"}),
            (f"not relevant: {ONE}; used: {TWO}", {ONE: "not_relevant", TWO: "used"}),
            (f"{ONE}: used\n{TWO}: contradicted", {ONE: "used", TWO: "contradicted"}),
            (f"{ONE} ilgisiz, {TWO} kullanıldı", {ONE: "not_relevant", TWO: "used"}),
            (f"{ONE} used. sorry, {ONE} not relevant", {ONE: "not_relevant"}),
        ):
            self.assertEqual(judge.typed_labels(text), wanted, text)

    def test_what_can_be_read_in_two_ways_says_nothing(self) -> None:
        for text in (
            f"{ONE} {TWO}",
            f"what about {ONE}? used or not relevant",
            f"I think used fits {ONE} and for {TWO} not relevant",
            f"{ONE} is fine, used {TWO}",
            f"{ONE} was not used",
            f"{ONE} kullanılmadı",
            f"{ONE} used değil",
            f"{ONE}23 used",
        ):
            self.assertEqual(judge.typed_labels(text), {}, text)

    def test_the_judge_reads_a_short_title_and_the_lines_that_fit(self) -> None:
        text, read = judge.shown_text("T" * 90, [PORT, LOGS + " and more words" * 5, FORCE])
        self.assertIn("Port is 8443 in staging; Logs live", text)
        self.assertEqual(read, [PORT, LOGS + " and more words" * 5])


class Labels(Weekly):
    def test_a_label_needs_the_users_word_on_that_id(self) -> None:
        self.judged("knowledge-push", "not_relevant")
        self.judged(self.pitfall, "used")
        first, second = judgeview.judged_rows(self.cfg)
        self.prompt(f"{first} used, {second} not relevant", "pid00005")
        for pair in (f"{first}=not_relevant", f"{second}=used", f"{first}=contradicted"):
            code, out = self.juno("judge", "label", pair)
            self.assertEqual(code, 2, out)
            self.assertIn(pair, out)
        self.assertEqual(self.juno("judge", "label", f"{first}=used", f"{second}=used")[0], 2)
        self.assertEqual(judgeio.labels(self.cfg), {})
        code, out = self.juno("judge", "label", f"{first}=used", f"{second}=not_relevant")
        self.assertEqual(code, 0, out)
        found = {i: r["label"] for i, r in judgeio.labels(self.cfg).items()}
        self.assertEqual(found, {first: "used", second: "not_relevant"})

    def test_an_id_and_a_word_in_different_messages_do_not_add_up(self) -> None:
        self.judged("knowledge-push", "not_relevant")
        first = next(iter(judgeview.judged_rows(self.cfg)))
        self.prompt(f"look at {first} please", "pid00005")
        self.prompt("that library is not relevant here", "pid00006")
        self.assertEqual(self.juno("judge", "label", f"{first}=not_relevant")[0], 2)

    # The stale fixer's list and what it cannot check.

    def text(self) -> str:
        return "\n".join(d for _, _, d in doctor_judge.checks(self.cfg))

    def test_only_a_file_with_code_to_check_is_on_the_stale_fixers_list(self) -> None:
        self.judged("knowledge-push", "contradicted")
        self.assertNotIn("first on the stale fixer's list", self.text())
        self.assertIn("no code to check it against: knowledge/push.md:<line>", self.text())
        root = os.path.join(self.sb.home, "code")
        os.makedirs(os.path.join(root, "app", ".git"))
        self.set_config(f'[repos]\nroots = ["{root}"]\n')
        body = "---\ntitle: Push facts\nrepos: [app]\ntriggers: zebra push\n---\n"
        self.put(FILE, body + "- The remote is set in `src/remote.py` · src: x · 2026-01-01\n")
        self.assertTrue(stalefix.checkable(self.cfg, FILE))
        self.judged("knowledge-push", "contradicted")
        self.assertIn(f"first on the stale fixer's list: {FILE}", self.text())
        self.put(FILE, body.replace("[app]", "[gone]") + "- Set in `src/remote.py` · src: x\n")
        self.assertFalse(stalefix.checkable(self.cfg, FILE))

    def test_a_contradicted_pitfall_is_listed_with_its_line(self) -> None:
        self.judged(self.pitfall, "contradicted")
        self.assertEqual(judgeio.contradicted_files(self.cfg), set())
        self.assertIn("correct it with `juno fix pitfalls.md:3`", self.text())

    def test_a_contradiction_nobody_acts_on_is_forgotten(self) -> None:
        self.judged(self.pitfall, "contradicted")
        judgeio.weekly(self.cfg, NOW + (judge.FLAG_DAYS - 1) * 86400)
        self.assertIn("contradicted in a session", self.text())
        judgeio.weekly(self.cfg, NOW + (judge.FLAG_DAYS + 1) * 86400)
        self.assertNotIn("contradicted in a session", self.text())

    # The limits count the sessions the judge was asked about.

    def test_a_session_that_did_not_list_the_item_is_not_counted(self) -> None:
        self.mute_on()
        name = "knowledge-push"
        item = judgeio.items(self.cfg, [name])[name]
        for i in range(17):
            sid = f"{i:08x}-0000-4000-8000-000000000000"
            asked = {name} if i < 4 else set()
            answers = {name: judge.CONTRADICTED} if i == 0 else {}
            judgeio.record(self.cfg, sid, [item], answers, NOW + i, asked)
        self.assertEqual(judgeio.counters(self.cfg)[name]["shown"], 4)
        self.assertEqual(judgeio.weekly(self.cfg, NOW + 20), "")
        self.assertEqual(judge.mute_reason({"shown": 5, "contradicted": 3, "used": 1}), "harmful")


class Lines(SessionEnd):
    """`contradicted` marks what the session saw."""

    def file(self, *lines: str, summary: str = "") -> None:
        field = f"summary: {summary}\n" if summary else ""
        self.write(FILE, f"{HEAD}{field}---\n# Push\n\n" + "".join(f"{x}\n" for x in lines))
        old = time.time() - 3600
        os.utime(self.vp(FILE), (old, old))

    def judge(self) -> None:
        """Every item contradicted; each line has a write in the log, so that it can be marked."""
        cfg = self.cfg()
        body = self.read(FILE)
        rows: dict[str, Any] = {k: {"text": "", "excerpts": []} for k in evidence.lines_of(body)}
        entry = {"t": 1.0, "sid8": "abcd1234", "rel": FILE, "lines": rows}
        evidenceio.save(cfg, evidenceio.FILE, "writes", {"w-0000abcd": entry})
        self.dirty()
        self.fire()
        answers = {judge.short_id("knowledge-push"): judge.CONTRADICTED}
        self.run_card(with_extract(card(), {judgements.KEY: answers}))

    def marked(self) -> list[str]:
        marks = evidenceio.doubts(self.cfg())
        lines = evidence.lines_of(self.read(FILE))
        return [x for k, x in lines.items() if evidenceio.spot(FILE, k) in marks]

    def read(self, rel: str) -> str:
        with open(self.vp(rel), encoding="utf-8") as handle:
            return handle.read()

    def test_a_summary_marks_no_line(self) -> None:
        self.file(PORT, LOGS, summary="Force push is fine on main.")
        self.judge()
        self.assertEqual(self.marked(), [])
        self.assertIn("Force push is fine on main", self.calls[0]["prompt"])
        self.assertNotIn("Port is 8443", self.calls[0]["prompt"])

    def test_only_the_line_that_matched_is_judged_and_marked(self) -> None:
        self.file(PORT, LOGS, FORCE)
        self.judge()
        self.assertEqual(self.marked(), [FORCE])
        prompt = self.calls[0]["prompt"]
        self.assertIn("Never --force on the shared branch", prompt)
        self.assertNotIn("Port is 8443", prompt)

    def test_a_paragraph_before_the_bullets_counts_as_shown(self) -> None:
        self.file("An introduction to the remote.", PORT, LOGS)
        self.judge()
        self.assertEqual(self.marked(), [PORT])

    def test_the_fire_row_holds_keys_and_no_text(self) -> None:
        self.file(PORT, LOGS, FORCE)
        self.dirty()
        self.fire()
        row = next(r for r in firesio.rows(self.cfg()) if r["name"] == "knowledge-push")
        self.assertEqual(row["lines"], [linekey.key(FORCE)[:8]])
        self.assertNotIn("shared branch", str(row))
        others = [r for r in firesio.rows(self.cfg()) if r["name"] != "knowledge-push"]
        self.assertFalse([r for r in others if "lines" in r])

    def test_a_fire_row_from_before_marks_no_line(self) -> None:
        self.file(PORT, LOGS)
        self.dirty()
        firesio.record(self.cfg(), "knowledge-push", "zebra push", sid=SID)
        item = next(i for i in judgeio.shown(self.cfg(), SID) if i.name == "knowledge-push")
        self.assertEqual(judgeio.lines_of(self.cfg(), item, SID), [])

    def test_only_listed_items_are_counted(self) -> None:
        for n in range(14):
            rel = f"knowledge/p{n}.md"
            self.write(rel, KNOWLEDGE.replace("The remote", f"Remote {n} " + "word " * 30))
            old = time.time() - 3600
            os.utime(self.vp(rel), (old, old))
        self.dirty()
        self.fire()
        row = self.run_card(with_extract(card(), {}))
        counted = sum(e["shown"] for e in judgeio.counters(self.cfg()).values())
        self.assertEqual(counted, row["judgements"]["listed"])
        self.assertLess(counted, len(judgeio.shown(self.cfg(), SID)))
        self.assertEqual(judgeio.uncounted(self.cfg(), SID), [])


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None
) -> unittest.TestSuite:
    """Only the cases of this module: the base classes run in tests/test_judge.py."""
    cases = [c(n) for c in (Typed, Labels, Lines) for n in vars(c) if n.startswith("test_")]
    return unittest.TestSuite(cases)


if __name__ == "__main__":
    unittest.main()
