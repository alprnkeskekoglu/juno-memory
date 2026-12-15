"""#71: a vault write brings an existing search index up to date in the same process."""

import os
import sqlite3
import time
import unittest

from juno.adapters import fs, indexsync
from tests.support import slack, timing
from tests.test_writegate_cli import QUOTE
from tests.test_writegate_cli import Base as WriteCase


class Sync(WriteCase):
    def db(self) -> str:
        return os.path.join(self.sb.state, "index.sqlite3")

    def indexed(self) -> set[str]:
        conn = sqlite3.connect(self.db())
        try:
            return {r[0] for r in conn.execute("SELECT relpath FROM files")}
        finally:
            conn.close()

    def note(self, text: str) -> tuple[int, str]:
        return self.juno("note", "--slug", "export-retries", text)

    def test_a_write_is_searchable_without_a_search_first(self) -> None:
        self.juno("search", "anything")
        before = self.indexed()
        code, out = self.note("The export job retries three times before it gives up")
        self.assertEqual(code, 0, out)
        self.assertGreater(len(self.indexed() - before), 0)

    def test_knowledge_add_is_in_the_files_table_before_any_search(self) -> None:
        self.juno("search", "anything")
        code, out = self.juno(
            "knowledge", "add", "--topic", "queues", "--evidence", QUOTE, "Jobs retry three times"
        )
        self.assertEqual(code, 0, out)
        self.assertIn("knowledge/queues.md", self.indexed())

    def test_after_writes_and_an_undo_indexed_equals_the_vault(self) -> None:
        from juno.core import dashboard_collect

        self.juno("search", "anything")
        self.note("The export job retries three times before it gives up")
        code, out = self.juno(
            "knowledge", "add", "--topic", "queues", "--evidence", QUOTE, "Jobs retry three times"
        )
        self.assertEqual(code, 0, out)
        self.juno("undo", self.wid(out))
        counts = dashboard_collect.index_counts(self.sb.state, self.sb.vault)
        self.assertEqual(counts["indexed"], counts["vault"])

    def test_no_index_means_no_index_is_built(self) -> None:
        code, out = self.note("The export job retries three times before it gives up")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.exists(self.db()))

    @timing
    def test_a_busy_index_never_fails_or_stalls_the_write(self) -> None:
        self.juno("search", "anything")
        with fs.locked(self.db() + ".lock", 1):
            start = time.monotonic()
            code, out = self.note("The export job retries three times before it gives up")
        self.assertEqual(code, 0, out)
        self.assertLess(time.monotonic() - start, indexsync.LOCK_SECONDS + slack(3))

    def test_flush_runs_once_per_process(self) -> None:
        self.juno("search", "anything")
        cfg = self.cfg
        indexsync.note(cfg)
        indexsync.note(cfg)
        self.assertEqual(indexsync.flush(), 1)
        self.assertEqual(indexsync.flush(), 0)


if __name__ == "__main__":
    unittest.main()
