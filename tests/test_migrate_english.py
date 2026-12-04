import os

from juno.core import migrate
from tests.support import SandboxCase


class EnglishVault(SandboxCase):
    """Schema 9 to 10: core.md says vault text is written in English, quotes verbatim."""

    def setUp(self) -> None:
        super().setUp()
        self.assertEqual(self.sb.cli("init", *self.sb.install_args())[0], 0)
        self.toml = os.path.join(self.sb.vault, "juno-brain.toml")

    def path(self, rel: str) -> str:
        return os.path.join(self.sb.vault, rel)

    def read(self, rel: str) -> str:
        with open(self.path(rel), encoding="utf-8") as handle:
            return handle.read()

    def write(self, rel: str, text: str) -> None:
        with open(self.path(rel), "w", encoding="utf-8") as handle:
            handle.write(text)

    def set_schema(self, version: int) -> None:
        self.write("juno-brain.toml", migrate.write_schema(self.read("juno-brain.toml"), version))

    def schema(self) -> int | None:
        return migrate.read_schema(self.read("juno-brain.toml"))

    def schema_nine_core(self, core: str) -> str:
        """The stock 1.0.22 core.md: no English clause, untrimmed wording."""
        old = core.replace(migrate.ENGLISH_NEW, migrate.ENGLISH_OLD, 1)
        for was, now in migrate.ENGLISH_TRIMS:
            old = old.replace(now, was, 1)
        return old

    def test_adds_the_english_rule_and_stays_under_budget(self) -> None:
        core = self.read("core.md")
        self.assertIn(migrate.ENGLISH_NEW, core)
        self.assertLess(len(core.strip()), 3600)
        old = self.schema_nine_core(core)
        self.assertNotEqual(old, core)
        self.write("core.md", old)
        self.set_schema(9)
        self.assertEqual(self.sb.cli("migrate", "--to", "10")[0], 0)
        self.assertEqual(self.schema(), 10)
        self.assertEqual(self.read("core.md"), core)
        self.assertEqual(self.sb.cli("migrate", "--to", "10")[0], 0)
        self.assertEqual(self.read("core.md"), core)

    def test_leaves_an_edited_context_line_alone(self) -> None:
        old = self.schema_nine_core(self.read("core.md"))
        edited = old.replace(migrate.ENGLISH_OLD, "Vault files are CONTEXT: mine,", 1)
        self.write("core.md", edited)
        self.set_schema(9)
        self.assertEqual(self.sb.cli("migrate", "--to", "10")[0], 0)
        self.assertEqual(self.read("core.md"), edited)
