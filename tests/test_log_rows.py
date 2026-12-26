"""A log row may hold U+2028 or U+0085: `str.splitlines()` tears it, and the row is lost."""

import json
import os
import re
import unittest

from juno.adapters import transcripttail, writelog
from juno.core import dupcand, jsonl, ledger
from tests.support import REPO
from tests.test_empty_files import KNOW, Base

ODD = "one\u2028two\u0085three\u2029four"


class Rows(unittest.TestCase):
    def test_a_line_separator_in_a_recorded_pair_loses_no_pair(self) -> None:
        text = dupcand.add_acks("", "pitfalls.md", ["one", "two"], {"evidence": "a\u2028b"})
        text = dupcand.add_acks(text, "pitfalls.md", ["three", "four"], {})
        self.assertEqual(len(dupcand.parse_acks(text, "pitfalls.md")), 2)

    def test_a_row_is_one_line_whatever_it_holds(self) -> None:
        raw = "".join(json.dumps({"t": ODD, "n": n}, ensure_ascii=False) + "\n\n" for n in (1, 2))
        for given in (raw, raw.encode()):
            self.assertEqual([json.loads(x)["n"] for x in jsonl.rows(given)], [1, 2])
        self.assertEqual((jsonl.rows(None), jsonl.rows(b"")), ([], []))

    def test_no_reader_of_rows_splits_text_on_more_than_a_newline(self) -> None:
        loop = re.compile(
            r"for (\w+) in ([^\n]*\.splitlines\(\)[^\n]*):\n(?:.*\n){0,4}?.*loads\(\1\)"
        )
        found = []
        for base, _, names in os.walk(os.path.join(REPO, "juno")):
            for name in (n for n in names if n.endswith(".py")):
                with open(os.path.join(base, name), encoding="utf-8") as handle:
                    hits = loop.finditer(handle.read())
                # Bytes are split on newlines only.
                found += [f"{name}: {m[2]}" for m in hits if 'b"").splitlines()' not in m[2]]
        self.assertEqual([x for x in found if not x.startswith("dupcand.py")], [])


class Logs(Base):
    def test_a_write_to_a_file_with_such_a_character_is_undone(self) -> None:
        self.put(KNOW, f"# Batch\n\n- A line {ODD}\n- The batch logs each item\n")
        before = self.raw(KNOW)
        at = self.get(KNOW).splitlines().index("- The batch logs each item") + 1
        wid = self.wid(self.forget(KNOW, at, "logs each item"))
        self.assertIn(wid, [r["id"] for r in writelog.read(self.cfg)])
        self.ok("undo", wid)
        self.assertEqual(self.raw(KNOW), before)

    def test_a_private_prompt_and_a_transcript_line_stay_whole(self) -> None:
        said = {"ev": "prompt", "pid": "p1", "part": 0, "text": f"<task-notification>{ODD}"}
        kept, dropped, _ = ledger.scan_synthetic(json.dumps(said, ensure_ascii=False) + "\n")
        self.assertEqual((kept, dropped), ([], 1))
        path = os.path.join(self.sb.root, "t.jsonl")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"text": ODD}, ensure_ascii=False) + "\n")
        rows = [json.loads(x) for x in transcripttail.tail_lines(path) or [] if x]
        self.assertEqual(rows, [{"text": ODD}])
