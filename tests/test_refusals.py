import datetime
import hashlib
import json
import os
import stat
import unittest
from unittest import mock

from juno import config
from juno.adapters import fs, gate, healthio, queues, refusallog
from juno.core import errors, isoweek, privacy, staged, writegate
from juno.core.errors import Refused
from juno.core.ledger import Segment
from tests.test_card_dry_run import tree
from tests.test_writegate_cli import NOTE, QUOTE, Base

WORDS = (
    "alpha",
    "bravo",
    "cobalt",
    "delta",
    "ember",
    "fjord",
    "garnet",
    "harbor",
    "indigo",
    "jasper",
    "krypton",
    "lumen",
)
PHONE = "Call +49 170 1234567 about the export timing"


class Rows(Base):
    def rows(self) -> list[dict[str, object]]:
        return refusallog.read(self.cfg)

    def path(self) -> str:
        return refusallog.path(self.cfg)


class Logged(Rows):
    def test_unanchored_knowledge_evidence_logs_one_exact_row(self) -> None:
        self.refused(
            "knowledge",
            "add",
            "--topic",
            "queues",
            "--evidence",
            "something nobody typed here",
            "Jobs retry",
        )
        (row,) = self.rows()
        self.assertEqual(
            {k: v for k, v in row.items() if k not in ("t", "reason", "vault", "schema")},
            {"sid": self.sid, "verb": "knowledge add", "code": "evidence"},
        )
        self.assertRegex(str(row["vault"]), r"^[0-9a-f]{8}$")
        self.assertIsInstance(row["schema"], int)
        self.assertTrue(str(row["reason"]).startswith("evidence is"))
        self.assertLessEqual(len(str(row["reason"])), refusallog.REASON_CHARS)
        self.assertIsInstance(row["t"], float)
        self.assertEqual(stat.S_IMODE(os.stat(self.path()).st_mode), 0o600)

    def test_privacy_row_has_the_kind_and_no_text_digits_or_hash(self) -> None:
        self.refused("note", PHONE)
        (row,) = self.rows()
        self.assertEqual((row["verb"], row["code"], row["kind"]), ("note", "privacy", "phone"))
        with open(self.path(), encoding="utf-8") as handle:
            raw = handle.read()
        digits = "491701234567"
        for needle in (PHONE, "1234567", "export", hashlib.sha256(PHONE.encode()).hexdigest()[:12]):
            self.assertNotIn(needle, raw)
        self.assertNotIn(digits, raw)
        self.assertNotIn(hashlib.sha256(digits.encode()).hexdigest()[:12], raw)

    def test_free_arguments_never_reach_the_verb_field(self) -> None:
        self.refused("note", "--slug", "Bad Slug", NOTE)
        (row,) = self.rows()
        self.assertEqual((row["verb"], row["code"]), ("note", "format"))
        self.assertNotIn("Bad Slug", json.dumps(row))

    def test_codes_through_the_verbs(self) -> None:
        self.refused("note", "too short")
        self.refused("note", NOTE, env={"CLAUDE_CODE_SESSION_ID": "no-such-ledger"})
        self.refused(
            "knowledge",
            "add",
            "--topic",
            "queues",
            "--evidence",
            "not typed anywhere",
            "Jobs retry",
        )
        self.assertEqual([r["code"] for r in self.rows()], ["length", "session", "evidence"])

    def test_run_cap_and_busy(self) -> None:
        self.set_config("[caps]\nrun_max = 1\n")
        self.ok("note", "--slug", "one-note", NOTE)
        self.refused("note", "--slug", "two-note", NOTE + " and more words about the export")
        with mock.patch.object(fs, "locked", side_effect=TimeoutError):
            self.refused(
                "note", "--slug", "three-note", "A third note about the nightly import job"
            )
        self.assertEqual([r["code"] for r in self.rows()], ["cap", "busy"])

    def test_dry_run_refusal_records_nothing_and_state_is_identical(self) -> None:
        before = tree(self.sb.vault, self.sb.state)
        self.refused(
            "card",
            "--dry-run",
            "--label",
            "x",
            "--learned",
            "none",
            "Did it.",
            "Next.",
            env={"CLAUDE_CODE_AGENT_ID": "a1"},
        )
        self.assertEqual(tree(self.sb.vault, self.sb.state), before)
        self.assertEqual(self.rows(), [])
        self.refused(
            "card",
            "--label",
            "x",
            "--learned",
            "none",
            "Did it.",
            "Next.",
            env={"CLAUDE_CODE_AGENT_ID": "a1"},
        )
        self.assertEqual([r["code"] for r in self.rows()], ["session"])

    def test_undo_run_records_each_refused_revert(self) -> None:
        out = self.ok("note", "--slug", "one-note", NOTE)
        wid = self.wid(out)
        log = os.path.join(self.sb.state, "writes.jsonl")
        with open(log, encoding="utf-8") as handle:
            rows = [json.loads(x) for x in handle.read().splitlines()]
        rows[0]["run"] = "job1"
        with open(log, "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(r) for r in rows) + "\n")
        for name in os.listdir(self.vp("notes")):
            self.put(f"notes/{name}", "rewritten by hand, nothing of the note is left\n")
        code, out = self.juno("undo", "--run", "job1")
        self.assertEqual(code, 2, out)
        self.assertIn(wid, out)
        (row,) = self.rows()
        self.assertEqual((row["verb"], row["code"]), ("undo", "conflict"))

    def test_batch_file_row_keeps_the_inner_code(self) -> None:
        from juno.cmd import tasklog

        row = {"section": "Findings", "key": "k", "line": PHONE}
        path = self.body_file(json.dumps(row) + "\n", "rows.jsonl")
        with self.assertRaises(Refused) as caught:
            tasklog.parse_batch(self.cfg, path)
        self.assertIn("--batch-file row 1", str(caught.exception))
        self.assertEqual((caught.exception.code, caught.exception.kind), ("privacy", "phone"))

    def test_task_set_and_task_log_refusals_are_recorded(self) -> None:
        self.set_config('[jira]\nprefixes = ["ABC"]\n')
        agent = {"CLAUDE_CODE_AGENT_ID": "a1"}
        code, out = self.juno("task", "set", "ABC-1", "--title", "t", "--status", "open", env=agent)
        self.assertEqual(code, 2, out)
        code, out = self.juno(
            "task",
            "log",
            "ABC-1",
            "--section",
            "Findings",
            "--key",
            "k",
            "--evidence",
            QUOTE,
            "x" * 12,
            env=agent,
        )
        self.assertEqual(code, 2, out)
        self.assertEqual(
            [(r["verb"], r["code"]) for r in self.rows()],
            [("task set", "session"), ("task log", "session")],
        )


class Codes(unittest.TestCase):
    def test_every_raise_site_class_has_its_code(self) -> None:
        cfg = config.load({"HOME": "/nonexistent", "JUNO_VAULT": "/nonexistent/v"})
        table = {
            errors.PRIVACY: lambda: privacy.check(PHONE, "text"),
            errors.EVIDENCE: lambda: gate.scan_evidence(cfg, "", "evidence"),
            errors.LENGTH: lambda: writegate.check_line("x", "line"),
            errors.FORMAT: lambda: writegate.check_slug("Bad Slug"),
            errors.PATH: lambda: gate.vault_file(cfg, "../outside.md"),
        }
        for code, raiser in table.items():
            with self.subTest(code), self.assertRaises(Refused) as caught:
                raiser()
            self.assertEqual(caught.exception.code, code)

    def test_privacy_kinds(self) -> None:
        for text, kind in (
            (PHONE, "phone"),
            ("Ask jo@example.com about it", "email"),
            ("Partner 1234567 has it", "id"),
        ):
            with self.assertRaises(Refused) as caught:
                privacy.check(text, "text")
            self.assertEqual((caught.exception.code, caught.exception.kind), ("privacy", kind))
        with self.assertRaises(Refused) as caught:
            privacy.check("token " + "ghp_" + "a1B2c3D4e5F6" * 3, "text")
        self.assertEqual(caught.exception.kind, "secret")

    def test_uncoded_is_other_and_unknown_codes_are_coerced(self) -> None:
        self.assertEqual(Refused("x").code, "other")
        self.assertEqual(Refused("x", "nonsense", "phone").code, "other")
        self.assertIsNone(Refused("x", "length", "phone").kind)
        self.assertEqual(
            sorted(errors.CODES),
            sorted(
                [
                    "session",
                    "missing",
                    "usage",
                    "conflict",
                    "io",
                    "privacy",
                    "evidence",
                    "length",
                    "format",
                    "cap",
                    "busy",
                    "path",
                    "other",
                ]
            ),
        )


class RotateAndDoctor(Rows):
    def test_rotates_at_256kb_and_both_files_are_read(self) -> None:
        with open(self.path(), "w", encoding="utf-8") as handle:
            handle.write(
                json.dumps({"t": 1.0, "sid": "s", "verb": "note", "code": "length"}) + "\n"
            )
            handle.write(" " * refusallog.MAX_BYTES + "\n")
        refusallog.record(self.cfg, "note", Refused("x", "format"))
        self.assertTrue(os.path.exists(self.path() + ".1"))
        self.assertEqual([r["code"] for r in self.rows()], ["length", "format"])

    def doctor(self) -> tuple[str, str]:
        _, out = self.sb.cli("doctor", *self.sb.install_args(), "--json")
        found = {c["name"]: (c["status"], c["detail"]) for c in json.loads(out)["checks"]}
        return found["refusals"]

    def seed(self, codes: list[str]) -> None:
        for code in codes:
            refusallog.record(self.cfg, "note", Refused("x", code))

    def test_info_with_counts_by_code_and_writes(self) -> None:
        self.ok("note", "--slug", "one-note", NOTE)
        self.seed(["evidence"] * 3 + ["privacy"] * 2 + ["length"])
        status, detail = self.doctor()
        self.assertEqual(status, "INFO")
        self.assertEqual(detail, "7 days: 6 refused (evidence 3, privacy 2, length 1); 1 writes")

    def test_warns_at_the_threshold_when_refusals_outnumber_writes(self) -> None:
        self.seed(["evidence"] * 9)
        self.assertEqual(self.doctor()[0], "INFO")
        self.seed(["evidence"])
        self.assertEqual(self.doctor()[0], "WARN")

    def test_many_writes_keep_it_info(self) -> None:
        self.seed(["evidence"] * 10)
        for n in range(11):
            self.ok(
                "note",
                "--slug",
                f"note-{n}-x",
                f"{WORDS[n]} changed in the {WORDS[-n - 1]} step of the pipeline",
            )
        self.assertEqual(self.doctor()[0], "INFO")

    def test_old_rows_are_not_counted(self) -> None:
        self.seed(["evidence"] * 12)
        with open(self.path(), encoding="utf-8") as handle:
            rows = [json.loads(x) for x in handle.read().splitlines()]
        for row in rows:
            row["t"] = 5.0
        with open(self.path(), "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(r) for r in rows) + "\n")
        self.assertEqual(self.doctor()[1], "7 days: 0 refused; 0 writes")
        self.assertEqual(healthio.refusal_rows(self.cfg, 10.0), rows)


class Report(Rows):
    def test_pipeline_section_is_counts_only(self) -> None:
        self.refused("note", "too short")
        self.refused("note", PHONE)
        code, out = self.juno(
            "report", "--week", isoweek.week_label(datetime.date.today()), "--json"
        )
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out)["pipeline"]["refusals"], {"length": 1, "privacy": 1})
        text = self.get("_generated/reports/" + json.loads(out)["week"] + ".md")
        self.assertIn("## Pipeline", text)
        self.assertIn("- refusals: 2 (length 1, privacy 1)", text)
        self.assertNotIn(self.sid, text)
        self.assertNotIn("1234567", text)


if __name__ == "__main__":
    unittest.main()


class Typed(Rows):
    """#68: every refusal in cmd/ carries a typed code; the thread cap is traceable."""

    def fill_threads(self, count: int = 30) -> None:
        lines = "".join(
            f"- [t{n}] open question number {n} about things · since 2026-01-01\n"
            for n in range(count)
        )
        with open(os.path.join(self.sb.vault, "threads.md"), "w", encoding="utf-8") as handle:
            handle.write("# Threads\n\n" + lines)

    def test_a_full_thread_file_logs_cap_file_and_holds_the_text(self) -> None:
        """#75: the refused thread is held in the staged queue, not lost."""
        self.fill_threads()
        code, out = self.juno("thread", "add", "--tag", "app", "some new open question here")
        self.assertEqual(code, 2, out)
        self.assertIn("held as r", out)
        (held,) = staged.held(queues.pending(self.cfg, queues.RULES))
        self.assertEqual(held["fields"]["text"], "some new open question here")
        self.assertEqual(held["cap"], "file")
        (row,) = self.rows()
        self.assertEqual((row["verb"], row["code"], row["kind"]), ("thread add", "cap", "file"))
        self.assertIn("30 open threads", str(row["reason"]))

    def test_doctor_warns_that_threads_md_is_full(self) -> None:
        from juno.cmd import doctor_health

        self.fill_threads()
        code, out = self.juno("thread", "add", "--tag", "app", "some new open question here")
        self.assertEqual(code, 2, out)
        self.assertIn("30 open threads", out)
        checks = doctor_health.refusal_checks(self.cfg)
        full = [c for c in checks if c[1] == "threads"]
        self.assertEqual(full[0][0], "WARN")
        self.assertIn("threads.md is full; 1 threads were refused", full[0][2])
        self.assertIn("held until a slot frees", full[0][2])

    def test_a_reason_the_privacy_scan_flags_is_not_stored(self) -> None:
        refusallog.record(
            self.cfg, "note", Refused("bad token ghp_" + "a1B2c3D4e5F6" * 3, "format")
        )
        refusallog.record(self.cfg, "note", Refused("plain reason", "privacy", "secret"))
        refusallog.record(
            self.cfg, "note", Refused("x" * 75 + " id 12345678 straddles the cut", "format")
        )
        first, second, third = self.rows()
        self.assertNotIn("reason", first)
        self.assertNotIn("reason", second)
        self.assertNotIn("reason", third)

    def test_every_refused_in_cmd_has_a_code(self) -> None:
        import ast
        import glob

        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        missing = []
        for path in sorted(glob.glob(os.path.join(root, "juno", "cmd", "*.py"))):
            source = open(path, encoding="utf-8").read()
            if "class Refused" in source:
                continue  # a module's own local error, not logged to refusals.jsonl
            for node in ast.walk(ast.parse(source)):
                func = node.func if isinstance(node, ast.Call) else None
                name = getattr(func, "id", getattr(func, "attr", None))
                if name != "Refused":
                    continue
                code = (
                    node.args[1]
                    if len(node.args) > 1
                    else next((k.value for k in node.keywords if k.arg == "code"), None)
                )
                if (
                    code is None
                    or (isinstance(code, ast.Name) and code.id == "OTHER")
                    or (isinstance(code, ast.Constant) and code.value not in errors.CODES[:-1])
                ):
                    missing.append(f"{os.path.relpath(path, root)}:{node.lineno}")
        self.assertEqual(missing, [])


class Lengths(Rows):
    """A length refusal names the actual length and the overflow or shortfall (#89)."""

    def test_an_oversized_gotcha_names_its_length_and_overflow(self) -> None:
        line = ("The export job retries forever when the queue is full " * 7)[:342]
        out = self.refused("project", "gotchas", "--repo", "app", "--evidence", QUOTE, line)
        self.assertIn("must be 8-300 characters (got 342, 42 over)", out)
        (row,) = self.rows()
        self.assertEqual((row["verb"], row["code"]), ("project", errors.LENGTH))

    def test_a_short_line_names_the_shortfall(self) -> None:
        with self.assertRaises(Refused) as caught:
            writegate.check_line("tiny", "line")
        self.assertEqual(str(caught.exception), "line must be 8-300 characters (got 4, 4 under)")
        self.assertEqual(caught.exception.code, errors.LENGTH)

    def test_length_counts_characters_not_bytes(self) -> None:
        with self.assertRaises(Refused) as caught:
            writegate.check_line("ç" * 301, "line")
        self.assertIn("(got 301, 1 over)", str(caught.exception))

    def test_an_oversized_note_names_its_length_and_overflow(self) -> None:
        text = (NOTE + " ") * 50
        out = self.refused("note", "--slug", "long-note", text.strip())
        size = len(text.strip())
        self.assertIn(f"(got {size}, {size - writegate.TEXT_MAX['note']} over)", out)
        (row,) = self.rows()
        self.assertEqual(row["code"], errors.LENGTH)


class ShortEvidence(unittest.TestCase):
    def test_user_only_evidence_under_the_minimum_mentions_option_labels(self) -> None:
        cfg = config.load({"HOME": "/nonexistent", "JUNO_VAULT": "/nonexistent/v"})
        for text, hinted in (("Continue", True), ("words that nobody typed in here", False)):
            with self.subTest(text), self.assertRaises(Refused) as caught:
                gate.anchor(cfg, Segment("s"), text, user_only=True)
            self.assertEqual(caught.exception.code, errors.EVIDENCE)
            reason = str(caught.exception)
            self.assertTrue(reason.startswith("evidence must be words you typed"), reason)
            self.assertEqual("option label" in reason, hinted)
