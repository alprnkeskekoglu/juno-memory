"""A vault file that is not UTF-8 is read with U+FFFD in it, and never written back that way."""

import os
import unittest
from unittest import mock

from juno.adapters import decisionmoveio, emptyio, ledgerio
from juno.cmd import initmigrate
from juno.core import migrate
from tests.test_empty_files import KNOW, QUOTE, Base

REPLACED = "\N{REPLACEMENT CHARACTER}".encode()
ODD = "# eski\n\n- Stop the queue first: göç sırasında şema değişir\n".encode("cp1254")


class Verbs(Base):
    def refused(self, rel: str, *argv: str) -> None:
        with self.subTest(argv=argv):
            before = self.raw(rel)
            code, out = self.juno(*argv)
            self.assertNotEqual(code, 0, out)
            self.assertIn(f"{rel} is not UTF-8", out)
            self.assertEqual(self.raw(rel), before)

    def test_no_verb_turns_letters_into_marks(self) -> None:
        self.put_raw(KNOW, ODD)
        add = ("knowledge", "add", "--topic", "app-batch", "--evidence", QUOTE)
        self.refused(KNOW, *add, "A new fact about the staging queue")
        self.refused(
            KNOW, "fix", f"{KNOW}:3", "--was", "Stop the queue", "--evidence", QUOTE, "New text"
        )
        self.refused(KNOW, "forget", f"{KNOW}:3", "--was", "Stop the queue", "--evidence", QUOTE)
        self.refused(KNOW, "knowledge", "triggers", KNOW, "--set", "batch-run", "--evidence", QUOTE)
        rules = "rules/global.md"
        self.put_raw(rules, ODD)
        said = "Always write the output in short sentences"
        self.prompt(said, "pid00002")
        self.refused(rules, "rule", "add", "--scope", "global", "--quote", said, said)

    def test_reading_and_the_doctor_go_on(self) -> None:
        self.put_raw(KNOW, ODD)
        self.assertIn(KNOW, self.ok("search", "queue"))
        found = self.checks("encoding")
        self.assertEqual([s for s, _ in found], ["WARN"])
        self.assertIn(KNOW, found[0][1])
        self.put(KNOW, "# eski\n\n- Göç sırasında\n")
        self.assertEqual(self.checks("encoding"), [])

    def test_a_move_whose_profile_is_not_utf8_leaves_no_copy(self) -> None:
        rel = "projects/app.md"
        self.put_raw(rel, b"# app\n\n## Gotchas\n- The batch-run job stops at \xf6 items\n")
        tool = {"ev": "tool", "tool": "Read", "repos": [["app", None]], "agent": False}
        ledgerio.append(self.cfg, self.sid, tool)
        ref = ("knowledge", "move", f"{rel}:4", "--topic", "batch", "--triggers", "batch-run")
        code, out = self.juno(*ref, "--was", "The batch-run job", "--evidence", QUOTE)
        self.assertNotEqual(code, 0, out)
        self.assertIn("is not UTF-8", out)
        self.assertFalse(self.there("knowledge/app-batch.md"))


class Schema(Base):
    def schema(self, version: int) -> None:
        toml = "juno-brain.toml"
        self.put(toml, migrate.write_schema(self.get(toml), version))


class Migrations(Schema):
    def test_the_steps_leave_such_a_file_as_it_is(self) -> None:
        files = {
            "knowledge/bare.md": "---\ntitle: Boş\n---\n\n# Boş\n",
            "notes/2026-01-01-bare.md": "---\ntitle: Boş\n---\n",
            "notes/2026-01-02-link.md": "# Göç\n\nBak [[app]]\n",
            "decisions/app.md": "---\ntopic: app\n---\n\n## Current\n- 2026-01-01 · Göç gece yapılır\n",
        }
        self.put("projects/app.md", "# app\n\n## Purpose\nA repo.\n")
        self.put("handoffs/app.md", "# app\n")
        for rel, text in files.items():
            self.put_raw(rel, text.encode("cp1254"))
        before = {rel: self.raw(rel) for rel in files}
        self.schema(5)
        self.ok("migrate")
        for flag in ("--links", "--empty", "--notes", "--decisions", "--cards"):
            self.ok("migrate", flag)
        self.assertEqual({rel: self.raw(rel) for rel in files}, before)
        self.assertEqual(emptyio.find(self.cfg), {})
        self.assertEqual(decisionmoveio.plan_for(self.cfg).moves, [])
        self.assertNotIn("notes", [f for f, _ in initmigrate.pending(self.cfg, self.sb.settings)])
        for base, _, names in os.walk(self.sb.vault):
            for name in names if ".git" not in base and "_generated" not in base else []:
                with open(os.path.join(base, name), "rb") as handle:
                    self.assertNotIn(REPLACED, handle.read(), name)

    def test_a_core_that_is_not_utf8_stops_the_migration_with_its_name(self) -> None:
        self.put_raw("core.md", self.raw("core.md") + "Göç\n".encode("cp1254"))
        before = self.raw("core.md")
        self.schema(4)
        code, out = self.juno("migrate")
        self.assertEqual(code, 1, out)
        self.assertIn("core.md is not UTF-8", out)
        self.assertEqual(self.raw("core.md"), before)


class Backup(Schema):
    def backups(self) -> list[str]:
        root = os.path.join(self.sb.state, "backups")
        names = sorted(os.listdir(root)) if os.path.isdir(root) else []
        return [n for n in names if n.startswith("migrate-")]

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_an_unreadable_file_is_named_and_leaves_no_partial_backup(self) -> None:
        self.put(KNOW, "# x\n\n- A fact that stays\n")
        self.put("notes/deep/x.md", "x\n")
        for rel in (KNOW, "notes/deep"):
            with self.subTest(rel=rel):
                self.schema(12)
                mode = os.stat(self.vp(rel)).st_mode
                os.chmod(self.vp(rel), 0)
                try:
                    code, out = self.juno("migrate")
                finally:
                    os.chmod(self.vp(rel), mode)
                self.assertEqual(code, 1, out)
                self.assertIn(rel, out)
                self.assertNotIn("Traceback", out)
                self.assertIn("schema_version = 12", self.get("juno-brain.toml"))
                self.assertEqual(self.backups(), [])
        self.ok("migrate")
        self.assertEqual(len(self.backups()), 2)

    def test_a_folder_nobody_may_change_leaves_no_partial_backup(self) -> None:
        self.put("notes/locked/x.md", "x\n")
        self.schema(12)
        os.chmod(self.vp("notes/locked"), 0o555)
        try:
            with mock.patch("shutil.copystat", side_effect=PermissionError(13, "denied", "y")):
                code, out = self.juno("migrate")
        finally:
            os.chmod(self.vp("notes/locked"), 0o755)
        self.assertEqual((code, self.backups()), (1, []), out)

    def test_two_migrations_in_one_second_keep_two_backups(self) -> None:
        with mock.patch("time.strftime", return_value="20260101T000000"):
            for _ in range(2):
                self.schema(13)
                self.ok("migrate")
        self.assertEqual(len(self.backups()), 2)


del Base, Schema

if __name__ == "__main__":
    unittest.main()
