import json
import os
import re
import unittest

from juno.core import exactlinks, links
from tests.support.write import WriteCase

NAMES = [
    "projects/alpha.md",
    "handoffs/alpha.md",
    "rules/repos/alpha.md",
    "tasks/ABC-1.md",
    "handoffs/ABC-1.md",
    "knowledge/solo.md",
]


def run(text: str) -> tuple[str, int]:
    return exactlinks.exact(text, links.build_index(NAMES))


class Exact(unittest.TestCase):
    def test_a_shared_name_gets_the_path_juno_resolves_and_keeps_its_text(self) -> None:
        text, count = run("Links: [[alpha]] (repo profile), [[ABC-1]] (ticket file)")
        self.assertEqual(
            text,
            "Links: [[projects/alpha|alpha]] (repo profile), [[tasks/ABC-1|ABC-1]] (ticket file)",
        )
        self.assertEqual(count, 2)

    def test_a_unique_name_a_path_and_an_unknown_name_stay(self) -> None:
        line = "See [[solo]], [[handoffs/alpha]] and [[nowhere]]."
        self.assertEqual(run(line), (line, 0))

    def test_alias_anchor_and_table_escape_are_kept(self) -> None:
        text, _ = run("[[alpha#Gotchas|the gotchas]] and | [[ABC-1\\|ticket]] |")
        self.assertEqual(
            text, "[[projects/alpha#Gotchas|the gotchas]] and | [[tasks/ABC-1\\|ticket]] |"
        )

    def test_front_matter_code_and_fences_are_left_alone(self) -> None:
        text = "---\nup: [[alpha]]\n---\nrun `[[alpha]]`\n```\n[[alpha]]\n```\n[[alpha]]\n"
        new, count = run(text)
        self.assertEqual(count, 1)
        self.assertTrue(new.endswith("```\n[[projects/alpha|alpha]]\n"))
        self.assertIn("up: [[alpha]]", new)
        self.assertIn("run `[[alpha]]`", new)

    def test_a_second_pass_changes_nothing(self) -> None:
        once, _ = run("[[alpha]] [[ABC-1]]")
        self.assertEqual(run(once), (once, 0))

    def test_rules_protocol_generated_and_archive_are_not_rewritten(self) -> None:
        for rel in ("rules/global.md", "protocol/links.md", "_generated/learned.md", "core.md"):
            self.assertFalse(exactlinks.applies(rel), rel)
        self.assertFalse(exactlinks.applies("archive/handoffs/alpha.md"))
        self.assertTrue(exactlinks.applies("handoffs/alpha.md"))


class OnWrite(WriteCase):
    def setUp(self) -> None:
        super().setUp()
        for rel in ("projects/alpha.md", "handoffs/alpha.md"):
            self.put(rel, "# alpha\n")

    def put(self, rel: str, text: str) -> None:
        path = os.path.join(self.sb.vault, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def test_a_note_link_to_a_shared_name_is_written_exact(self) -> None:
        self.prompt("note the alpha deploy order for the next release please", "p1")
        code, out = self.juno(
            "note",
            "--link",
            "alpha:the repo whose deploy order this is",
            "Deploy alpha after the schema change lands",
        )
        self.assertEqual(code, 0, out)
        notes = os.path.join(self.sb.vault, "notes")
        (name,) = [n for n in os.listdir(notes) if n.endswith(".md")]
        with open(os.path.join(notes, name), encoding="utf-8") as handle:
            self.assertIn("[[projects/alpha|alpha]] (the repo whose deploy order", handle.read())


class MigrateLinks(WriteCase):
    def put(self, rel: str, text: str) -> None:
        path = os.path.join(self.sb.vault, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def doctor_links(self) -> str:
        _, out = self.juno("doctor", "--json", *self.sb.install_args())
        checks = json.loads(out)["checks"]
        return "\n".join(c["detail"] for c in checks if c["name"] == "links")

    def test_a_name_shared_later_is_made_exact_by_migrate_links(self) -> None:
        self.put("projects/alpha.md", "# alpha\n")
        self.put(
            "knowledge/alpha-notes.md",
            "---\ntitle: Alpha notes\n---\n- A fact.\n\nLinks: [[alpha]] (the repo)\n",
        )
        self.assertNotIn("bare links name a stem", self.doctor_links())
        self.put("handoffs/alpha.md", "# Handoffs · alpha\n")
        self.assertIn("juno migrate --links", self.doctor_links())
        code, out = self.juno("migrate", "--links", "--dry-run")
        self.assertIn("would make 1 links", out)
        code, out = self.juno("migrate", "--links")
        self.assertEqual(code, 0, out)
        with open(
            os.path.join(self.sb.vault, "knowledge", "alpha-notes.md"), encoding="utf-8"
        ) as h:
            self.assertIn("[[projects/alpha|alpha]] (the repo)", h.read())
        self.assertNotIn("bare links name a stem", self.doctor_links())


class Undo(MigrateLinks):
    QUOTE = "link the alpha notes to the alpha repo profile please"

    def write_id(self, out: str) -> str:
        return re.search(r"w-[0-9a-f]{8}", out).group(0)  # type: ignore[union-attr]

    def notes_text(self) -> str:
        with open(
            os.path.join(self.sb.vault, "knowledge", "alpha-notes.md"), encoding="utf-8"
        ) as h:
            return h.read()

    def test_undo_restores_a_hand_written_bare_link_byte_for_byte(self) -> None:
        self.put("projects/alpha.md", "# alpha\n")
        self.put("handoffs/alpha.md", "# Handoffs · alpha\n")
        self.put("knowledge/beta.md", "---\ntitle: Beta\n---\n- B.\n")
        before = "---\ntitle: Alpha notes\n---\n- See [[alpha]] first.\n"
        self.put("knowledge/alpha-notes.md", before)
        self.prompt(self.QUOTE, "p1")
        code, out = self.juno(
            "link",
            "knowledge/alpha-notes.md",
            "--link",
            "beta:the beta facts it builds on",
            "--evidence",
            self.QUOTE,
        )
        self.assertEqual(code, 0, out)
        self.assertIn("[[projects/alpha|alpha]] first", self.notes_text())
        code, out = self.juno("undo", self.write_id(out))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.notes_text(), before)

    def test_undo_of_a_write_the_links_step_rewrote_after(self) -> None:
        self.put("projects/alpha.md", "# alpha\n")
        self.put("knowledge/beta.md", "---\ntitle: Beta\n---\n- B.\n")
        before = "---\ntitle: Alpha notes\n---\n- See [[alpha]] first.\n"
        self.put("knowledge/alpha-notes.md", before)
        self.prompt(self.QUOTE, "p1")
        code, out = self.juno(
            "link",
            "knowledge/alpha-notes.md",
            "--link",
            "beta:the beta facts it builds on",
            "--evidence",
            self.QUOTE,
        )
        wid = self.write_id(out)
        self.assertIn("[[alpha]] first", self.notes_text())
        self.put("handoffs/alpha.md", "# Handoffs · alpha\n")
        self.assertEqual(self.juno("migrate", "--links")[0], 0)
        rewritten = self.notes_text()
        self.assertIn("[[projects/alpha|alpha]] first", rewritten)
        code, out = self.juno("undo", wid)
        self.assertEqual(code, 0, out)
        # Only that write's own hunk (the Links line) goes; the later rewrite stays.
        self.assertEqual(self.notes_text(), before.replace("[[alpha]]", "[[projects/alpha|alpha]]"))


if __name__ == "__main__":
    unittest.main()
