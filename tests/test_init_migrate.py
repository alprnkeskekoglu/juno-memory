import json
import os
import unittest
from unittest import mock

from juno import config
from juno.cmd import init, initmigrate
from juno.core.migrate import CODE_SCHEMA_VERSION
from tests.support import SandboxCase

SCHEMA_Q = "Migrate the vault now"
CLEANUP_Q = "Apply these now?"
BODYLESS = "notes/2026-11-01-empty.md"


class Base(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        with mock.patch.object(init, "interactive", return_value=False):
            code, out = self.sb.cli("init", *self.sb.install_args())
        self.assertEqual(code, 0, out)

    def path(self, rel: str) -> str:
        return os.path.join(self.sb.vault, *rel.split("/"))

    def schema(self) -> int | None:
        with open(self.path("juno-brain.toml"), encoding="utf-8") as handle:
            text = handle.read()
        return init.migrate.read_schema(text)

    def set_schema(self, version: int) -> None:
        toml = self.path("juno-brain.toml")
        with open(toml, encoding="utf-8") as handle:
            text = handle.read()
        with open(toml, "w", encoding="utf-8") as handle:
            handle.write(init.migrate.write_schema(text, version))

    def add_pending(self) -> None:
        os.unlink(self.path("protocol/links.md"))
        with open(self.path(BODYLESS), "w", encoding="utf-8") as handle:
            handle.write("---\ndate: 2026-11-01\n---\n")

    def backups(self) -> list[str]:
        folder = os.path.join(self.sb.state, "backups")
        return sorted(os.listdir(folder)) if os.path.isdir(folder) else []

    def init(
        self, answers: dict[str, str], tty: bool = True, *extra: str
    ) -> tuple[int, str, list[str]]:
        asked: list[str] = []

        def fake_input(question: str) -> str:
            asked.append(question)
            for start, value in answers.items():
                if start in question:
                    return value
            return "n"

        with (
            mock.patch.object(init, "interactive", return_value=tty),
            mock.patch("builtins.input", fake_input),
        ):
            code, out = self.sb.cli("init", *self.sb.install_args(), *extra)
        return code, out, asked


class OlderSchema(Base):
    def test_yes_shows_the_steps_migrates_with_a_backup_and_goes_on(self) -> None:
        self.set_schema(11)
        code, out, asked = self.init({SCHEMA_Q: "y"})
        self.assertEqual(code, 0, out)
        self.assertEqual(sum(SCHEMA_Q in q for q in asked), 1)
        self.assertIn("migrate: schema 11 -> 12 (dry run)", out)
        self.assertLess(out.index("(dry run)"), out.index("migrate: now at schema 12"))
        self.assertIn(f"vault: {self.sb.vault} migrated to schema {CODE_SCHEMA_VERSION}", out)
        self.assertIn("settings:", out)  # init went on
        self.assertEqual(self.schema(), CODE_SCHEMA_VERSION)
        self.assertTrue(
            any(b.startswith("migrate-") and b.endswith("-v11") for b in self.backups())
        )

    def test_empty_answer_is_yes(self) -> None:
        self.set_schema(11)
        code, out, _ = self.init({SCHEMA_Q: ""})
        self.assertEqual(code, 0, out)
        self.assertEqual(self.schema(), CODE_SCHEMA_VERSION)

    def test_no_stops_as_before(self) -> None:
        self.set_schema(11)
        code, out, _ = self.init({SCHEMA_Q: "n"})
        self.assertEqual(code, 2, out)
        self.assertIn(
            f"Juno: vault: schema 11 is older than {CODE_SCHEMA_VERSION}; run juno migrate", out
        )
        self.assertNotIn("settings:", out)
        self.assertEqual(self.schema(), 11)
        self.assertEqual(self.backups(), [])

    def test_end_of_input_is_no(self) -> None:
        self.set_schema(11)
        with (
            mock.patch.object(init, "interactive", return_value=True),
            mock.patch("builtins.input", side_effect=EOFError),
        ):
            code, out = self.sb.cli("init", *self.sb.install_args())
        self.assertEqual(code, 2, out)
        self.assertEqual(self.schema(), 11)

    def test_non_interactive_and_dry_run_are_unchanged(self) -> None:
        self.set_schema(11)
        for tty, extra in ((False, ()), (True, ("--dry-run",))):
            with self.subTest(tty=tty, extra=extra):
                code, out, asked = self.init({}, tty, *extra)
                self.assertEqual(code, 2, out)
                self.assertEqual(asked, [])
                self.assertNotIn("dry run)", out)
                self.assertTrue(
                    out.rstrip().endswith(f"older than {CODE_SCHEMA_VERSION}; run juno migrate")
                )
                self.assertEqual(self.schema(), 11)

    def test_a_vault_without_schema_is_not_offered(self) -> None:
        with open(self.path("juno-brain.toml"), "w", encoding="utf-8") as handle:
            handle.write("created = 2026-11-01\n")
        code, out, asked = self.init({SCHEMA_Q: "y"})
        self.assertEqual(code, 2, out)
        self.assertEqual(asked, [])

    def test_no_migration_step_means_no_question(self) -> None:
        self.set_schema(11)
        with mock.patch("juno.adapters.migratesteps.steps_for", return_value={}):
            code, out, asked = self.init({SCHEMA_Q: "y"})
        self.assertEqual(code, 2, out)
        self.assertEqual(asked, [])
        self.assertEqual(self.schema(), 11)


class Cleanups(Base):
    def test_a_fresh_vault_has_nothing_pending_and_no_question(self) -> None:
        cfg = config.load(self.sb.env)
        self.assertEqual(initmigrate.pending(cfg, self.sb.settings), [])
        code, out, asked = self.init({})
        self.assertEqual(code, 0, out)
        self.assertFalse(any(CLEANUP_Q in q for q in asked))
        self.assertNotIn("migrate:", out)

    def test_pending_is_listed_once_with_the_flag_and_yes_applies_it(self) -> None:
        self.add_pending()
        code, out, asked = self.init({CLEANUP_Q: "y"})
        self.assertEqual(code, 0, out)
        self.assertEqual(sum(CLEANUP_Q in q for q in asked), 1)
        self.assertEqual(out.count("(juno migrate --protocol)"), 1)
        self.assertEqual(out.count("(juno migrate --notes)"), 1)
        self.assertIn("migrate: 1 protocol file out of date or missing", out)
        self.assertTrue(os.path.isfile(self.path("protocol/links.md")))
        self.assertFalse(os.path.exists(self.path(BODYLESS)))
        self.assertIn("protocol: restored protocol/links.md", out)
        self.assertEqual(initmigrate.pending(config.load(self.sb.env), self.sb.settings), [])

    def test_an_empty_rule_file_is_offered_and_archived(self) -> None:
        rel = "rules/topics/old.md"
        os.makedirs(os.path.dirname(self.path(rel)), exist_ok=True)
        with open(self.path(rel), "w", encoding="utf-8") as handle:
            handle.write("# Rules: topic:old\ntriggers: alpha-x\n")
        code, out, _ = self.init({CLEANUP_Q: "y"})
        self.assertEqual(code, 0, out)
        self.assertIn("1 knowledge or rule file with no content to archive", out)
        self.assertFalse(os.path.exists(self.path(rel)))

    def test_no_prints_the_commands_and_changes_nothing(self) -> None:
        self.add_pending()
        code, out, _ = self.init({CLEANUP_Q: "n"})
        self.assertEqual(code, 0, out)
        self.assertIn("migrate: left as is; run later: juno migrate --protocol", out)
        self.assertIn("migrate: left as is; run later: juno migrate --notes", out)
        self.assertFalse(os.path.exists(self.path("protocol/links.md")))
        self.assertTrue(os.path.isfile(self.path(BODYLESS)))

    def test_non_interactive_says_nothing_new(self) -> None:
        self.add_pending()
        code, out, asked = self.init({}, False)
        self.assertEqual(code, 0, out)
        self.assertEqual(asked, [])
        self.assertNotIn("migrate", out)
        self.assertFalse(os.path.exists(self.path("protocol/links.md")))

    def test_an_edited_protocol_file_is_never_pending(self) -> None:
        with open(self.path("protocol/links.md"), "a", encoding="utf-8") as handle:
            handle.write("\nmy own line\n")
        cfg = config.load(self.sb.env)
        self.assertEqual(initmigrate.pending(cfg, self.sb.settings), [])

    def test_a_retired_style_is_pending_and_renamed_on_yes(self) -> None:
        with open(self.sb.settings, encoding="utf-8") as handle:
            data = json.load(handle)
        data["outputStyle"] = "juno:juno"
        self.sb.write_settings(json.dumps(data, indent=2).encode() + b"\n")
        cfg = config.load(self.sb.env)
        flags = [flag for flag, _ in initmigrate.pending(cfg, self.sb.settings)]
        self.assertEqual(flags, ["style"])
        code, out, _ = self.init({CLEANUP_Q: "y"})
        self.assertEqual(code, 0, out)
        with open(self.sb.settings, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["outputStyle"], "juno:juno-calm")

    def test_card_copies_are_pending_only_when_migrate_would_change_them(self) -> None:
        card = (
            "## 2026-11-01 10:00 · - · work · aaaa0001\nRepos: alpha\nTickets: -\n"
            "Did it.\nLearned: none\n\n"
        )
        for name in ("alpha", "beta"):
            with open(self.path(f"handoffs/{name}.md"), "w", encoding="utf-8") as handle:
                handle.write(f"# Handoffs · {name}\n\n{card}")
        cfg = config.load(self.sb.env)
        self.assertIn("cards", [flag for flag, _ in initmigrate.pending(cfg, self.sb.settings)])
        code, out, _ = self.init({CLEANUP_Q: "y"})
        self.assertEqual(code, 0, out)
        self.assertNotIn("cards", [f for f, _ in initmigrate.pending(cfg, self.sb.settings)])


class Relay(unittest.TestCase):
    def test_lines_before_a_failure_are_still_shown(self) -> None:
        said: list[str] = []

        def step() -> int:
            print("migrate: now at schema 11 (backup /b)")
            raise RuntimeError("step failed")

        with (
            mock.patch.object(initmigrate.initui, "fancy", return_value=True),
            mock.patch.object(initmigrate, "say", said.append),
        ):
            with self.assertRaises(RuntimeError):
                initmigrate.relay(step)
        self.assertEqual(said, ["migrate: now at schema 11 (backup /b)"])


class Summary(unittest.TestCase):
    def test_row_and_steps(self) -> None:
        self.assertEqual(initmigrate.summary_row([]), ("Migrations", "none pending", True))
        left = [("protocol", "x"), ("notes", "y")]
        self.assertEqual(initmigrate.summary_row(left), ("Migrations", "2 pending", False))
        self.assertEqual(
            initmigrate.summary_steps(left), ["juno migrate --protocol", "juno migrate --notes"]
        )


if __name__ == "__main__":
    unittest.main()
