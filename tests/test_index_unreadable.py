"""A folder that cannot be listed keeps its notes in the index; a deleted one does not."""

import contextlib
import io
import os
import shutil
import sqlite3

from juno import cli
from juno.adapters import index
from tests.test_writegate_cli import Base


class Unreadable(Base):
    def setUp(self) -> None:
        super().setUp()
        self.put("notes/locked/x.md", "# X\n\nlockedword lives here\n")
        index.sync(self.cfg)
        self.folder = os.path.join(self.sb.vault, "notes", "locked")

    def tearDown(self) -> None:
        if os.path.isdir(self.folder):
            os.chmod(self.folder, 0o755)
        super().tearDown()

    def indexed(self) -> set[str]:
        conn = sqlite3.connect(index.db_path(self.cfg))
        try:
            return {r[0] for r in conn.execute("SELECT relpath FROM files")}
        finally:
            conn.close()

    def test_a_locked_folder_keeps_its_notes_and_search_warns(self) -> None:
        os.chmod(self.folder, 0)
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            cli.main(["search", "lockedword"], dict(self.env))
        self.assertIn("notes/locked/x.md", self.indexed())
        self.assertIn("x.md", out.getvalue())
        self.assertIn("could not read notes/locked/", err.getvalue())

    def test_a_deleted_folder_is_still_dropped(self) -> None:
        shutil.rmtree(self.folder)
        _, stats = index.sync(self.cfg)
        self.assertNotIn("notes/locked/x.md", self.indexed())
        self.assertEqual(stats["unreadable"], [])
