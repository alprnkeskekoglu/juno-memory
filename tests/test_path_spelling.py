"""macOS opens `rules/global.md` for `Rules/global.md`: a guard by path holds for both."""

import os
import unicodedata
import unittest

from juno.adapters import ledgerio, store, writelog
from juno.core import writegate
from juno.core.errors import Refused
from tests.test_empty_files import KNOW, QUOTE, RULE, Base

RULES = "rules/global.md"
FACTS = "# Batch\n\n- The batch command logs each item\n- The batch command sorts the rows\n"


class Guard(unittest.TestCase):
    def test_no_spelling_of_a_guarded_path_is_corrected(self) -> None:
        for rel in (
            *("rules/global.md", "Rules/global.md", "RULES/topics/x.md", "rule\u017f/global.md"),
            *("Core.md", "CORE.md", "Protocol/links.md", "Archive/x.md", ".GIT/x.md"),
        ):
            for forget in (True, False):
                with self.subTest(rel=rel, forget=forget), self.assertRaises(Refused):
                    writegate.check_target(rel, forget)
        with self.assertRaises(Refused):
            writegate.check_target("Threads.md", True)
        for rel in ("knowledge/rules.md", "Knowledge/core.md", "rulesets.md"):
            writegate.check_target(rel, True)


class Spelling(Base):
    def setUp(self) -> None:
        super().setUp()
        self.put(KNOW, FACTS)
        self.put("projects/app.md", "# app\n\n## Purpose\nA repo.\n")
        if not os.path.exists(self.vp(KNOW.upper())):
            self.skipTest("this disk tells upper case from lower case")

    def test_a_rule_or_the_core_does_not_change_without_the_users_words(self) -> None:
        self.put(RULES, f"# Rules: global\n\n{RULE}\n")
        tool = {"ev": "tool", "tool": "Read", "repos": [["app", None]], "agent": False}
        ledgerio.append(self.cfg, self.sid, tool)
        core = self.get("core.md").splitlines()
        at = next(n for n, x in enumerate(core, 1) if len(x) > 20 and x[0].isalpha())
        proof = ("--evidence", "repo:app")
        for rel, line, was in (("Rules/global.md", 3, RULE[2:30]), ("Core.md", at, core[at - 1])):
            before = self.raw(rel)
            for argv in (
                ("fix", f"{rel}:{line}", "--was", was, *proof, "Always write long output"),
                ("forget", f"{rel}:{line}", "--was", was, *proof),
                ("fix", "--merge", f"{rel}:{line},1", "--was", was, "--was", was, *proof, "Long"),
                ("fix", "--distinct", f"{rel}:{line},1", "--was", was, "--was", was, *proof),
            ):
                with self.subTest(argv=argv[:3]):
                    self.assertNotEqual(self.juno(*argv)[0], 0)
                    self.assertEqual(self.raw(rel), before)

    def test_a_write_is_logged_and_undone_under_the_name_on_disk(self) -> None:
        odd = "Knowledge/App-Batch.md"
        was = ("--was", "The batch command logs", "--evidence", QUOTE)
        out = self.ok("fix", f"{odd}:3", *was, "The batch command logs every item")
        self.assertEqual([r["file"] for r in writelog.read(self.cfg)], [KNOW])
        self.ok("undo", self.wid(out))
        out = self.ok("forget", f"{odd}:3", *was)
        self.assertIn(f"from {KNOW} ", self.get(next(iter(self.archives()))))
        self.ok("undo", self.wid(out))
        self.ok("knowledge", "triggers", odd, "--set", "batch-run", "--evidence", QUOTE)
        self.ok("link", odd, "--link", "projects/app:the repo it runs in", "--evidence", QUOTE)
        written = {str(r["file"]) for r in writelog.read(self.cfg)}
        self.assertEqual({x for x in written if not x.startswith("archive/")}, {KNOW})

    def archives(self) -> list[str]:
        root = self.vp("archive")
        return [
            os.path.relpath(os.path.join(base, n), self.sb.vault)
            for base, _, names in os.walk(root)
            for n in names
            if "forgotten" in n
        ]

    def test_a_composed_and_a_decomposed_name_are_one(self) -> None:
        name = "knowledge/g\u00f6\u00e7.md"
        self.put(unicodedata.normalize("NFD", name), FACTS)
        self.assertEqual(store.spelled(self.cfg, name.upper()), name)
        self.assertEqual(store.spelled(self.cfg, "knowledge/new.md"), "knowledge/new.md")
        self.assertEqual(store.spelled(self.cfg, "Knowledge/None.md"), "knowledge/None.md")


if __name__ == "__main__":
    unittest.main()
