"""#65: a card writer compacts the handoff file it wrote once it holds more than 20 cards, through
the gate, so `juno writes` lists it and one `juno undo` puts the moved cards back."""

import contextlib
import io
import json
import time
import unittest

from juno import cli
from juno.adapters import cardjob, writelog
from juno.core import compact
from tests.support.cardcase import KEY, CardCase, card
from tests.support.hooks import SID
from tests.support.write import WriteCase


def old_card(n: int) -> str:
    return (
        f"## 2026-09-{n % 28 + 1:02d} 09:00 · {KEY} · step {n} · {n:08x}\n"
        f"Repos: billing-api\nTickets: {KEY}\nDid step {n}.\nLearned: none\n\n"
    )


def count(text: str) -> int:
    return len(compact.split_blocks(text)[1])


class AfterCard(CardCase):
    def fill(self, n: int) -> None:
        self.write(
            f"handoffs/{KEY}.md", f"# Handoffs · {KEY}\n\n" + "".join(map(old_card, range(n)))
        )

    def juno(self, *argv: str) -> tuple[int, str]:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.main(list(argv), dict(self.env, CLAUDE_CODE_SESSION_ID=SID))
        return code, buffer.getvalue()

    def test_a_21st_card_compacts_back_to_the_limit(self) -> None:
        self.fill(20)
        self.dirty()
        row = self.run_card(card())
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["compacted"], {f"handoffs/{KEY}.md": 1})
        kept = self.handoff()
        self.assertEqual(count(kept), 20)
        self.assertIn("refund rounding", kept)
        archive = self.read("archive/handoffs/2026-09.md")
        self.assertIn(f"## From handoffs/{KEY}.md", archive)
        self.assertEqual(count(archive), 1)

    def test_15_cards_leave_the_archive_alone(self) -> None:
        self.fill(15)
        self.dirty()
        row = self.run_card(card())
        self.assertNotIn("compacted", row)
        self.assertEqual(count(self.handoff()), 16)
        self.assertFalse(self.exists("archive/handoffs/2026-09.md"))

    def test_the_compaction_is_listed_and_undone_in_one_step(self) -> None:
        self.fill(20)
        self.dirty()
        self.run_card(card())
        rows = [r for r in writelog.read(self.cfg()) if r.get("verb") == "compact"]
        self.assertEqual(len(rows), 2)
        main = next(r for r in rows if not r.get("link"))
        self.assertEqual(rows[1].get("link"), main["id"])
        _code, out = self.juno("writes", "--json")
        listed = {w["id"] for w in json.loads(out)["writes"]}
        self.assertIn(main["id"], listed)
        code, out = self.juno("undo", str(main["id"]))
        self.assertEqual(code, 0, out)
        self.assertEqual(count(self.handoff()), 21)
        self.assertFalse(self.exists("archive/handoffs/2026-09.md"))

    def test_a_stub_compacts_too(self) -> None:
        from juno.adapters import stubs

        self.fill(20)
        self.dirty()
        stubs.write_stub(self.cfg(), self.seg(), time.time())
        self.assertEqual(count(self.handoff()), 20)
        self.assertEqual(count(self.read("archive/handoffs/2026-09.md")), 1)

    def test_a_busy_lock_skips_the_compaction(self) -> None:
        from juno.adapters import fs

        self.fill(21)
        self.dirty()
        with fs.locked(f"{self.sb.state}/vault.lock"):
            from juno.adapters import handoffcompact

            result = handoffcompact.after_card(self.cfg(), self.seg(), [f"handoffs/{KEY}.md"])
        self.assertEqual(result["skipped"], {f"handoffs/{KEY}.md": "TimeoutError"})
        self.assertEqual(cardjob.read_runs(self.cfg()), [])

    def exists(self, rel: str) -> bool:
        import os

        return os.path.exists(self.vp(rel))


class AtTheLimit(WriteCase):
    def test_a_file_at_the_limit_is_left_alone(self) -> None:
        self.put(
            f"handoffs/{KEY}.md", f"# Handoffs · {KEY}\n\n" + "".join(map(old_card, range(20)))
        )
        self.juno("compact")
        self.assertEqual(count(self.get(f"handoffs/{KEY}.md")), 20)
        _code, out = self.juno("compact", "--json")
        self.assertEqual(json.loads(out)["writes"], [])


class ManualCompact(WriteCase):
    def test_manual_compact_prints_an_undo_id(self) -> None:
        self.put("handoffs/app.md", "# Handoffs · app\n\n" + "".join(map(old_card, range(22))))
        code, out = self.juno("compact")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"undo with juno undo w-[0-9a-f]{8}")
        wid = out.rsplit("juno undo ", 1)[1].strip()
        self.assertEqual(self.juno("undo", wid)[0], 0)
        self.assertEqual(count(self.get("handoffs/app.md")), 22)


if __name__ == "__main__":
    unittest.main()
