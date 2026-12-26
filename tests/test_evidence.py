import json
import os
import re
import time
import unittest
from typing import Any

from juno.adapters import evidenceio, judgeio, ledgerio, topicsio, usageio, writelog
from juno.adapters.learnkinds import judgements
from juno.core import evidence, judge, linekey
from juno.core.evidence import Run
from tests.support.cardcase import SID, CardCase, card, with_extract
from tests.support.write import WriteCase

TOKEN = "ghp_" + "a1B2" * 9
ERROR = "error: remote origin was never configured"
COMMAND = "zebra push --force origin main"
PITFALL = "- {} · triggers: {} · evidence; segment abcd1234 · 2026-01-01"


def call(tid: str, command: str, output: str, failed: bool = False) -> list[dict[str, Any]]:
    use = {"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": command}}
    result = {"type": "tool_result", "tool_use_id": tid, "is_error": failed, "content": output}
    return [
        {"type": "assistant", "message": {"content": [use]}},
        {"type": "user", "message": {"content": [result]}},
    ]


class Pure(unittest.TestCase):
    def test_an_excerpt_is_at_most_300_characters_with_command_and_error(self) -> None:
        run = Run("zebra push " + "x" * 400, True, "noise\n" * 500 + ERROR)
        text = evidence.run_excerpt(run, [])
        self.assertLessEqual(len(text), evidence.EXCERPT_CHARS)
        self.assertTrue(text.startswith("$ zebra push"))
        self.assertTrue(text.endswith(ERROR))

    def test_the_text_is_redacted_before_it_is_cut(self) -> None:
        for pad in range(0, 400, 7):
            run = Run(f"curl -H {TOKEN}", True, f"{'e' * pad} {TOKEN} {'z' * 280}")
            text = evidence.run_excerpt(run, [])
            self.assertNotIn("a1B2a1B2", text, pad)
            said = evidence.words_excerpt("w" * pad + f" {TOKEN} " + "v" * 280, "", [])
            self.assertNotIn("a1B2a1B2", said, pad)
            self.assertLessEqual(len(said), evidence.EXCERPT_CHARS)

    def test_personal_data_is_masked(self) -> None:
        run = Run("notify someone@example.com", True, "no user 12345678901")
        text = evidence.run_excerpt(run, [])
        self.assertNotIn("someone@example.com", text)
        self.assertNotIn("12345678901", text)

    def test_the_quote_stays_in_a_long_prompt(self) -> None:
        text = "a " * 400 + "always use the blue queue" + " b" * 400
        self.assertIn("always use the blue queue", evidence.words_excerpt(text, "blue queue", []))

    def test_the_key_ignores_triggers_source_and_date(self) -> None:
        same = [
            "- Push needs a remote · triggers: a · ev; segment abcd1234 · 2026-01-01",
            "- Push needs a remote · triggers: b, c · other; segment 12345678 · 2026-02-02",
            "- Push needs a remote (seen in run(1) failed (x); segment abcd1234).",
            "- Push needs a remote · src: user 1234abcd · 2026-03-03",
            "Push needs a remote",
        ]
        self.assertEqual(len({linekey.key(x) for x in same}), 1)
        self.assertNotEqual(linekey.key("- Push needs a host"), linekey.key(same[0]))
        self.assertEqual(evidence.cited(same[2]), "seen in run(1) failed (x)")
        self.assertEqual(evidence.cited(same[0]), "ev")

    def test_the_run_the_evidence_quotes_is_found(self) -> None:
        runs = [
            Run("make lint", False, "ok"),
            Run(COMMAND, True, ERROR),
            Run("zebra status", False, "clean"),
        ]
        self.assertEqual(evidence.match(runs, ERROR, "Push needs a remote"), 1)
        self.assertEqual(evidence.match(runs, f"$ {COMMAND} -> {ERROR}", ""), 1)
        self.assertIsNone(evidence.match(runs, "nothing of the kind happened", ""))

    def test_a_failure_is_unresolved_until_a_related_command_passes(self) -> None:
        failed = Run("make deploy", True, "boom")
        self.assertTrue(evidence.unresolved([failed], 0))
        self.assertFalse(evidence.unresolved([failed, Run("make deploy X=1", False, "ok")], 0))
        self.assertTrue(evidence.unresolved([failed, Run("ruff check .", False, "ok")], 0))
        self.assertFalse(evidence.unresolved([Run("grep x y", True, "")], 0))

    def test_three_excerpts_are_kept_the_newest_and_each_once(self) -> None:
        rows = [[{"text": str(i), "t": i}] for i in (4, 1, 3, 2)] + [[{"text": "4", "t": 4}]]
        self.assertEqual([x["text"] for x in evidence.merged(rows)], ["2", "3", "4"])

    def test_the_rate_counts_only_an_opening_after_the_injection(self) -> None:
        def row(ev: str, sid: str, item: str, t: float) -> dict[str, Any]:
            return {"ev": ev, "sid8": sid, "item": item, "t": t}

        now = 100 * 86400.0
        rows = [
            row("doubt_shown", "s1", "w-1", now - 100),
            row("evidence", "s1", "w-1", now - 50),
            row("doubt_shown", "s2", "w-1", now - 100),
            row("evidence", "s2", "w-1", now - 200),
            row("doubt_shown", "s3", "w-1", now - 15 * 86400),
            row("evidence", "s4", "w-1", now),
        ]
        self.assertEqual(evidence.rate(rows, now), (1, 2))


class Verbs(WriteCase):
    def setUp(self) -> None:
        super().setUp()
        self.transcript = os.path.join(self.sb.home, "transcript.jsonl")
        self.entries: list[dict[str, Any]] = []
        self.say(call("b1", COMMAND, ERROR, True))
        ledgerio.append(self.cfg, self.sid, {"ev": "start", "transcript": self.transcript})
        self.prompt(f"the push says {ERROR}, remember this lesson please", "pid00002")

    def say(self, entries: list[dict[str, Any]]) -> None:
        self.entries += entries
        with open(self.transcript, "w", encoding="utf-8") as handle:
            handle.write("".join(json.dumps(e) + "\n" for e in self.entries))

    def ok(self, *argv: str) -> str:
        code, out = self.juno(*argv)
        self.assertEqual(code, 0, out)
        return out

    def pitfall(
        self, text: str = "Push needs a configured remote first", proof: str = ERROR
    ) -> str:
        out = self.ok("pitfall", "--triggers=--force", "--evidence", proof, text)
        return self.wid(out)

    def wid(self, out: str) -> str:
        found = re.search(r"write (w-[0-9a-f]{8})", out)
        assert found, out
        return found[1]

    def settle(self) -> None:
        evidenceio.settle(self.cfg, ledgerio.fold(self.cfg, self.sid))

    def reasons(self) -> list[list[str]]:
        return [d["reasons"] for d in evidenceio.doubts(self.cfg).values() if d.get("reasons")]

    def shown(self, sid: str) -> str:
        return topicsio.for_text(self.cfg, sid, None, COMMAND, 9000)

    def suffix_on(self) -> None:
        self.set_config("[evidence]\nsuffix = true\n")

    def number(self, rel: str, text: str) -> int:
        return next(i for i, x in enumerate(self.get(rel).splitlines(), 1) if text in x)

    def test_a_pitfall_from_a_failed_command_prints_the_command_and_the_error(self) -> None:
        wid = self.pitfall()
        out = self.ok("evidence", wid)
        self.assertIn(f"$ {COMMAND} -> {ERROR}", out)
        self.assertIn(f"transcript: {self.transcript}", out)
        entry = evidenceio.writes(self.cfg)[wid]
        for line in entry["lines"].values():
            for item in line["excerpts"]:
                self.assertLessEqual(len(item["text"]), 300)
        mode = os.stat(os.path.join(self.sb.state, evidenceio.FILE)).st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_a_secret_never_reaches_the_state_dir(self) -> None:
        self.say(call("b2", f"zebra login {TOKEN}", f"error: {TOKEN} was refused by host", True))
        self.prompt("error: login was refused by host, note it down", "pid00003")
        wid = self.pitfall("Log in with a fresh token", "was refused by host, note it down")
        self.assertIn("was refused by host", self.ok("evidence", wid))
        with open(os.path.join(self.sb.state, evidenceio.FILE), encoding="utf-8") as handle:
            self.assertNotIn("a1B2a1B2", handle.read())

    def test_a_short_password_in_a_command_reaches_neither_state_nor_vault(self) -> None:
        typed = "PGPASSWORD=hunter2 psql -h db"
        self.say(call("b2", typed, "+ mysql -phunter2 db\nlogin was refused by policy", True))
        self.prompt(f"{typed} says login was refused by policy, note it down", "pid00003")
        wid = self.pitfall("Log in with a fresh password", "login was refused by policy")
        shown = "PGPASSWORD=[masked] psql -h db"
        self.assertIn(f"$ {shown} -> + mysql -p[masked] db", self.ok("evidence", wid))
        self.pitfall("Name the host of the database first", f"{typed} says login was refused")
        self.assertIn(f"{shown} says login was refused", self.get("pitfalls.md"))
        self.assertNotIn("hunter2", self.get("pitfalls.md"))
        with open(os.path.join(self.sb.state, evidenceio.FILE), encoding="utf-8") as handle:
            self.assertNotIn("hunter2", handle.read())

    def test_a_quote_from_the_digest_finds_its_masked_command(self) -> None:
        runs = [Run("PGPASSWORD=hunter2 psql -h db", True, "refused"), Run("ls", False, "a b")]
        self.assertEqual(evidence.match(runs, "PGPASSWORD=[masked] psql -h db", ""), 0)

    def test_a_deleted_transcript_leaves_the_excerpt(self) -> None:
        wid = self.pitfall()
        os.unlink(self.transcript)
        out = self.ok("evidence", wid)
        self.assertIn(ERROR, out)
        self.assertIn("the transcript is gone", out)

    def test_a_fact_keeps_the_users_words(self) -> None:
        words = "the staging queue is drained every night at two"
        self.prompt(f"please note that {words}, thanks", "pid00003")
        out = self.ok(
            "knowledge", "add", "--topic", "queue", "--evidence", words, "Drained nightly"
        )
        self.assertIn(
            f'user: "please note that {words}, thanks"', self.ok("evidence", self.wid(out))
        )

    def test_a_write_without_an_excerpt_says_so_and_exits_0(self) -> None:
        wid = self.pitfall()
        os.unlink(os.path.join(self.sb.state, evidenceio.FILE))
        self.assertIn("no evidence excerpt was stored", self.ok("evidence", wid))

    def test_a_write_of_another_machine_says_so_and_exits_0(self) -> None:
        out = self.ok("evidence", "w-0123abcd")
        self.assertIn("on the machine that wrote the line", out)
        self.assertEqual(self.juno("evidence", "nonsense")[0], 2)

    def test_nosave_and_private_segments_store_nothing(self) -> None:
        seg = ledgerio.fold(self.cfg, self.sid)
        for flag in ("nosave", "private"):
            setattr(seg, flag, True)
            line = PITFALL.format(f"Lesson {flag} here", "x")
            evidenceio.follow(
                self.cfg, seg, "w-00000001", "pitfall", "pitfalls.md", "", line + "\n", ERROR, {}
            )
            setattr(seg, flag, False)
        self.assertEqual(evidenceio.writes(self.cfg), {})

    def test_the_store_can_be_turned_off(self) -> None:
        self.set_config("[evidence]\nstore = false\n")
        self.pitfall()
        self.assertEqual(evidenceio.writes(self.cfg), {})

    def test_forget_archives_the_excerpt_and_undo_restores_both(self) -> None:
        wid = self.pitfall()
        at = self.number("pitfalls.md", "configured remote")
        out = self.ok(
            "forget", f"pitfalls.md:{at}", "--was", "configured remote", "--evidence", ERROR
        )
        gone = self.wid(out)
        self.assertIn(f"changed or removed by {gone}", self.ok("evidence", wid))
        self.ok("undo", gone)
        self.assertIn("configured remote", self.get("pitfalls.md"))
        out = self.ok("evidence", wid)
        self.assertNotIn("changed or removed", out)
        self.assertIn(ERROR, out)

    def test_undo_of_the_write_archives_its_excerpt(self) -> None:
        wid = self.pitfall()
        self.ok("undo", wid)
        self.assertIn("no longer the live line", self.ok("evidence", wid))

    def test_a_merged_line_keeps_the_excerpts_of_all_up_to_three(self) -> None:
        facts = []
        for n, word in enumerate(("amber", "bronze", "cobalt", "denim")):
            words = f"the {word} worker restarts after every deploy"
            self.prompt(words, f"pid0001{n}")
            self.ok(
                "knowledge", "add", "--topic", "workers", "--evidence", words, f"{word} restarts"
            )
            facts.append(word)
        numbers = [self.number("knowledge/workers.md", f"{w} restarts") for w in facts]
        was = [a for w in facts for a in ("--was", f"{w} restarts")]
        ref = "knowledge/workers.md:" + ",".join(map(str, numbers))
        self.prompt("yes, merge those worker lines into one", "pid00020")
        proof = "yes, merge those worker lines into one"
        out = self.ok("fix", "--merge", ref, *was, "--evidence", proof, "Workers restart on deploy")
        line = next(iter(evidenceio.writes(self.cfg)[self.wid(out)]["lines"].values()))
        self.assertEqual(len(line["excerpts"]), evidence.MAX_EXCERPTS)
        self.assertIn("denim", " ".join(x["text"] for x in line["excerpts"]))

    def test_an_unresolved_failure_marks_the_line_until_it_is_resolved(self) -> None:
        self.pitfall()
        self.settle()
        self.assertEqual(self.reasons(), [[evidence.UNRESOLVED]])
        self.say(call("b2", "zebra push origin main", "done"))
        self.settle()
        self.assertEqual(self.reasons(), [])

    def test_a_correction_after_the_write_marks_the_line(self) -> None:
        self.say(call("b2", "zebra push origin main", "done"))
        self.pitfall()
        self.settle()
        self.assertEqual(self.reasons(), [])
        self.prompt("no, that is wrong: the push needs no configured remote", "pid00003")
        self.settle()
        self.assertEqual(self.reasons(), [[evidence.CORRECTED]])

    def test_a_newer_contradicting_line_marks_the_older_one(self) -> None:
        ids = []
        for n, text in enumerate(
            (
                "The linter runs on generated files",
                "The linter does not run on generated files",
            )
        ):
            self.prompt(f"please keep this in mind: {text}", f"pid0001{n}")
            out = self.ok("knowledge", "add", "--topic", "db", "--evidence", text, text)
            ids.append(self.wid(out))
        self.assertEqual(self.get("knowledge/db.md").count("on generated files"), 2)
        marks = [d for d in evidenceio.doubts(self.cfg).values() if d.get("reasons")]
        self.assertEqual([(d["id"], d["reasons"]) for d in marks], [(ids[0], [evidence.NEWER])])

    def test_a_line_moved_to_another_file_keeps_its_excerpt_and_undo_brings_it_back(self) -> None:
        proof = "the invoice job needs the ledger lock"
        self.prompt(proof, "pid00011")
        ledgerio.append(self.cfg, self.sid, {"ev": "tool", "repos": [["app", None]]})
        self.put(
            "projects/app.md",
            "---\nrepo: app\n---\n## Purpose\nx\n\n## Gotchas\n- Old gotcha\n- Another one\n",
        )
        out = self.ok("project", "gotchas", "--repo", "app", "--evidence", proof, "Invoice lock")
        wid = self.wid(out)
        at = self.number("projects/app.md", "Invoice lock")
        moved = self.wid(
            self.ok(
                *("knowledge", "move", f"projects/app.md:{at}", "--topic", "invoices"),
                *("--triggers", "make invoices", "--was", "Invoice lock", "--evidence", proof),
            )
        )
        rows = evidenceio.writes(self.cfg)
        now = [w for w, e in rows.items() if e["rel"] == "knowledge/app-invoices.md"]
        self.assertEqual(len(now), 1)
        self.assertIn(proof, self.ok("evidence", now[0]))
        self.assertIn(f"changed or removed by {moved}", self.ok("evidence", wid))
        self.ok("undo", moved)
        self.assertNotIn("changed or removed", self.ok("evidence", wid))
        self.assertIn("changed or removed", self.ok("evidence", now[0]))

    def test_a_doubtful_pitfall_carries_the_suffix_only_when_it_is_on(self) -> None:
        wid = self.pitfall()
        self.settle()
        self.assertNotIn("unconfirmed", self.shown("s1"))
        self.suffix_on()
        self.put(
            "pitfalls.md", self.get("pitfalls.md") + PITFALL.format("Another", "zebra push") + "\n"
        )
        text = self.shown("s2")
        self.assertIn(
            f"remote first (unconfirmed; check with juno evidence {wid} before use)", text
        )
        self.assertEqual(text.count("unconfirmed"), 1)
        self.assertNotIn(ERROR, text)

    def test_the_users_confirmation_removes_the_suffix(self) -> None:
        self.suffix_on()
        wid = self.pitfall()
        self.settle()
        self.assertIn("unconfirmed", self.shown("s1"))
        self.assertEqual(self.juno("evidence", wid, "--confirm")[0], 2)
        self.assertEqual(
            self.juno("evidence", wid, "--confirm", "--evidence", "made up words " * 3)[0], 2
        )
        self.prompt("yes, the lesson about the remote is right", "pid00004")
        proof = "the lesson about the remote is right"
        self.assertIn("1 lines", self.ok("evidence", wid, "--confirm", "--evidence", proof))
        self.assertNotIn("unconfirmed", self.shown("s2"))
        self.settle()
        self.assertNotIn("unconfirmed", self.shown("s3"))  # the same session's failure is no news

    def test_a_repo_check_removes_the_mark(self) -> None:
        self.pitfall()
        self.settle()
        line = next(x for x in self.get("pitfalls.md").splitlines() if "configured remote" in x)
        self.assertEqual(evidenceio.supported(self.cfg, "pitfalls.md", [line]), 1)
        self.assertEqual(self.reasons(), [])

    def test_only_the_doubtful_line_of_a_knowledge_file_carries_the_suffix(self) -> None:
        self.suffix_on()
        body = "- First fact · src: user a · 2026-01-01\n- Second fact · src: user b · 2026-01-01\n"
        self.put("knowledge/zebra.md", f"---\ntitle: Zebra\ntriggers: zebra push\n---\n{body}")
        second = evidenceio.spot("knowledge/zebra.md", linekey.key("- Second fact"))
        mark = {"id": "w-1234abcd", "rel": "knowledge/zebra.md", "reasons": ["newer"]}
        evidenceio.save(self.cfg, evidenceio.DOUBTS_FILE, "lines", {second: mark})
        rows = self.shown("s1").splitlines()
        marked = [x for x in rows if "unconfirmed" in x]
        self.assertEqual(len(marked), 1)
        self.assertIn("Second fact", marked[0])

    def test_a_general_pitfall_carries_the_suffix_too(self) -> None:
        self.suffix_on()
        self.put("pitfalls.md", PITFALL.format("Read the whole error", "-") + "\n")
        mark = {"id": "w-1234abcd", "rel": "pitfalls.md", "reasons": ["newer"]}
        rows = {evidenceio.spot("pitfalls.md", linekey.key("- Read the whole error")): mark}
        evidenceio.save(self.cfg, evidenceio.DOUBTS_FILE, "lines", rows)
        self.assertIn("juno evidence w-1234abcd", topicsio.general_block(self.cfg, "s1"))

    def test_the_check_rate_after_an_injection_is_measured(self) -> None:
        self.suffix_on()
        wid = self.pitfall()
        self.settle()
        self.shown(self.sid)
        self.shown("other-session")
        self.assertEqual(evidenceio.rate(self.cfg, time.time()), (0, 2))
        self.ok("evidence", wid)
        self.assertEqual(evidenceio.rate(self.cfg, time.time() + 1), (1, 2))
        self.assertEqual(usageio.read_rows(self.sb.state), [])
        usageio.prune(self.sb.state, 365, time.time())
        self.assertEqual(evidenceio.rate(self.cfg, time.time() + 1), (1, 2))

    def test_broken_state_files_stop_neither_a_write_nor_an_injection(self) -> None:
        self.suffix_on()
        for name in (evidenceio.FILE, evidenceio.DOUBTS_FILE):
            for text in ("{broken", '{"writes": [1], "lines": {"a": 3}}'):
                self.body_file(text, name)
                self.assertNotIn("unconfirmed", self.shown(f"s{len(text)}{name}"))
        wid = self.pitfall()
        self.assertIn(ERROR, self.ok("evidence", wid))

    def test_a_new_trigger_keeps_the_excerpt_and_the_mark(self) -> None:
        wid = self.pitfall()
        self.settle()
        text = self.get("pitfalls.md")
        self.put("pitfalls.md", text.replace("triggers: --force", "triggers: --force, extra"))
        self.suffix_on()
        self.assertIn("unconfirmed", self.shown("s1"))
        self.assertIn(ERROR, self.ok("evidence", wid))

    def test_old_archived_excerpts_are_pruned_and_live_ones_stay(self) -> None:
        kept = self.pitfall()
        self.prompt("another lesson: check the lock file before a release", "pid00005")
        gone = self.pitfall(
            "Check the lock file before a release", "check the lock file before a release"
        )
        self.ok("undo", gone)
        evidenceio.prune(self.cfg, time.time() + 366 * 86400)
        self.assertEqual(set(evidenceio.writes(self.cfg)), {kept})

    def test_the_list_shows_doubtful_lines_and_the_newest_excerpts(self) -> None:
        wid = self.pitfall()
        self.settle()
        out = self.ok("evidence")
        self.assertIn(f"{wid} pitfalls.md: its session ended with the same command", out)
        self.assertIn(ERROR, out)
        self.assertEqual(len(json.loads(self.ok("evidence", "--json"))["excerpts"]), 1)


class CardRun(CardCase):
    def setUp(self) -> None:
        super().setUp()
        self.transcript = os.path.join(self.sb.home, "transcript.jsonl")

    def begin(self, entries: list[dict[str, Any]]) -> None:
        with open(self.transcript, "w", encoding="utf-8") as handle:
            handle.write("".join(json.dumps(e) + "\n" for e in entries))
        start = self.payload("SessionStart", transcript_path=self.transcript)
        self.hook("session_start", start)
        self.dirty()

    def learn(self) -> str:
        item = {
            "text": "Push needs a configured remote before anything else",
            "evidence": ERROR,
            "triggers": ["zebra push"],
        }
        text = with_extract(card(), {"pitfalls": [item]})
        row = self.run_card(text, transcript=self.transcript)
        self.assertEqual(self.sections(row)["pitfalls"], "ok", row)
        records = [r for r in writelog.read(self.cfg()) if r["verb"] == "pitfall"]
        return str(records[-1]["id"])

    def test_a_learned_pitfall_keeps_the_failed_command_and_is_doubtful(self) -> None:
        self.begin(call("b1", COMMAND, ERROR, True))
        wid = self.learn()
        line = next(iter(evidenceio.writes(self.cfg())[wid]["lines"].values()))
        self.assertEqual(line["excerpts"][0]["text"], f"$ {COMMAND} -> {ERROR}")
        marks = list(evidenceio.doubts(self.cfg()).values())
        self.assertEqual([(d["id"], d["reasons"]) for d in marks], [(wid, [evidence.UNRESOLVED])])

    def test_a_learned_pitfall_whose_failure_was_fixed_is_not_doubtful(self) -> None:
        fixed = call("b2", "zebra push origin main", "done")
        self.begin([*call("b1", COMMAND, ERROR, True), *fixed])
        wid = self.learn()
        self.assertIn(wid, evidenceio.writes(self.cfg()))
        self.assertEqual(evidenceio.doubts(self.cfg()), {})

    def test_an_item_judged_contradicted_is_a_doubtful_line(self) -> None:
        self.begin(call("b1", COMMAND, ERROR, True))
        self.learn()
        evidenceio.save(self.cfg(), evidenceio.DOUBTS_FILE, "lines", {})
        self.hook(
            "pre_tool_use",
            self.payload(
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": COMMAND},
                tool_use_id="t9",
            ),
        )
        names = [i.name for i in judgeio.uncounted(self.cfg(), SID)]
        self.assertEqual(len(names), 1)
        self.redirty()
        answers = {judge.short_id(names[0]): judge.CONTRADICTED}
        self.run_card(with_extract(card(), {judgements.KEY: answers}), transcript=self.transcript)
        reasons = [d["reasons"] for d in evidenceio.doubts(self.cfg()).values()]
        self.assertEqual(len(reasons), 1)
        self.assertIn(evidence.CONTRADICTED, reasons[0])


if __name__ == "__main__":
    unittest.main()
