"""Issue #120: a moved Gotchas line is not a checked one, so a move makes no `verified` date."""

import datetime
import json
import os
import re
import shutil
import time

from juno.adapters import queues, writelog
from juno.core import migrate, movedates, vaultfmt
from juno.core.movedates import moved_provenance
from tests.support.write import WriteCase

QUOTE = "this is the first typed prompt"
TODAY = "2026-12-17"
AUTO = "auto:overflow:r123456"


def ago(days: int) -> str:
    return (datetime.date.today() - datetime.timedelta(days=days)).isoformat()


def head(*fields: str) -> list[str]:
    return ["---", "repo: demo", *fields, "---", "# demo"]


class Provenance(WriteCase):
    def fields(self, profile: list[str], *moved: str) -> dict[str, str]:
        return moved_provenance(profile, list(moved), AUTO, TODAY)

    def test_without_a_profile_date_the_oldest_line_says_when_it_was_written(self) -> None:
        found = self.fields(head(), "- One · 2026-10-20", "- Two · 2026-11-02", "- Three")
        self.assertEqual(
            found, {"sources": f"[{AUTO}]", "valid_from": "2026-10-20", "updated": "2026-10-20"}
        )

    def test_the_profile_verified_date_is_kept(self) -> None:
        found = self.fields(head("verified: 2026-11-01", "updated: 2026-12-01"), "- A · 2026-10-20")
        self.assertEqual((found["verified"], found["valid_from"]), ("2026-11-01", "2026-10-20"))
        self.assertNotIn("updated", found)

    def test_lines_without_a_date_take_the_profile_updated(self) -> None:
        found = self.fields(head("updated: 2026-09-01"), "- Seen on 2025-01-01 in a log")
        self.assertEqual((found["updated"], found["valid_from"]), ("2026-09-01", "2026-09-01"))

    def test_an_invalid_or_future_date_counts_as_none(self) -> None:
        for bad in ("2026-13-40", "2026-02-30", "2027-01-01"):
            found = self.fields(head("updated: 2026-09-01"), f"- A · {bad}")
            self.assertEqual(found["updated"], "2026-09-01", bad)
        found = self.fields(head("verified: soon"), "- A · 2026-10-20")
        self.assertNotIn("verified", found)

    def test_a_profile_dated_in_the_future_is_dated_today(self) -> None:
        self.assertEqual(self.fields(head("updated: 2999-01-01"), "- a")["updated"], TODAY)
        got = self.fields(head("verified: 2999-01-01", "updated: 2026-01-05"), "- a")
        self.assertEqual((got.get("verified"), got["updated"]), (None, "2026-01-05"))
        file = {"verified": "2999-01-01", "updated": "2999-01-01", "valid_from": "2999-01-01"}
        got = movedates.absorbed(file, head("updated: 2999-01-01"), ["- a"], "x", ago(0))
        self.assertEqual((got["verified"], got["updated"], got["valid_from"]), ("", *[ago(0)] * 2))
        text = "---\nverified: 2999-01-01\n---\n\n- a\n"
        got_text = movedates.unchecked(text, ago(0), {"updated": "2999-01-01"})
        self.assertIn(f"updated: {ago(0)}\n", got_text)

    def test_no_date_anywhere_is_today_and_still_not_verified(self) -> None:
        found = self.fields(["# demo"], "- A")
        self.assertEqual((found["updated"], found["valid_from"]), (TODAY, TODAY))
        self.assertNotIn("verified", found)


class Moves(WriteCase):
    def setUp(self) -> None:
        super().setUp()
        self.line = f"- The batch command stops at a refused item · {ago(67)}"
        self.put("projects/demo.md", f"# demo\n\n## Gotchas\n{self.line}\n- Other line here\n")

    def test_the_verb_writes_updated_and_stale_lists_the_file(self) -> None:
        code, out = self.juno(
            *("knowledge", "move", "projects/demo.md:4", "--topic", "batch"),
            *("--triggers", "batch-run", "--was", "The batch command", "--evidence", QUOTE),
        )
        self.assertEqual(code, 0, out)
        fields, _ = vaultfmt.parse_frontmatter(self.get("knowledge/demo-batch.md"))
        self.assertNotIn("verified", fields)
        self.assertEqual(fields["updated"], ago(67))
        code, out = self.juno("stale", "--days", "60")
        self.assertIn("knowledge/demo-batch.md", out)


class Step(WriteCase):
    REL = "knowledge/demo-batch.md"

    def setUp(self) -> None:
        super().setUp()
        self.put("projects/demo.md", "---\nrepo: demo\nupdated: 2026-09-09\n---\n# demo\n")

    def file(self, rel: str = REL, verified: str = "2026-12-17", src: str = AUTO, **kw: str) -> str:
        line = kw.get("line", "- It stops · 2026-10-20")
        text = (
            f"---\ntitle: demo batch\nrepos: [demo]\nsources: [{src}]\nvalid_from: 2026-10-20\n"
            f"verified: {verified}\ntriggers: [batch-run]\n---\n\n# demo-batch\n\n{line}\n"
        )
        self.put(rel, text)
        return text

    def log(self, verb: str, verified: str, wid: str = "w-00000001", **extra: object) -> None:
        stamp = time.mktime(time.strptime(verified, "%Y-%m-%d")) + 3600
        writelog.append(
            self.cfg,
            {
                "id": wid,
                "t": stamp,
                "verb": verb,
                "file": self.REL,
                "hunks": [[0, [], ["---", f"verified: {verified}"]]],
                **extra,
            },
        )

    def migrate(self, *argv: str) -> str:
        toml = self.vp("juno-brain.toml")
        with open(toml, encoding="utf-8") as handle:
            text = handle.read()
        with open(toml, "w", encoding="utf-8") as handle:
            handle.write(migrate.write_schema(text, 12))
        # Two runs in one second would share a backup name.
        shutil.rmtree(os.path.join(self.sb.state, "backups"), ignore_errors=True)
        code, out = self.juno("migrate", "--to", "13", *argv)
        self.assertEqual(code, 0, out)
        return out

    def test_the_move_day_becomes_the_day_the_line_was_written(self) -> None:
        before = self.file()
        out = self.migrate("--dry-run")
        self.assertIn(f"{self.REL}: would replace `verified`", out)
        self.assertEqual(self.get(self.REL), before)
        self.assertIn(self.REL, self.migrate())
        self.assertEqual(
            self.get(self.REL), before.replace("verified: 2026-12-17", "updated: 2026-10-20")
        )

    def test_a_second_run_changes_nothing(self) -> None:
        self.file()
        self.migrate()
        once = self.get(self.REL)
        self.assertNotIn(self.REL, self.migrate())
        self.assertEqual(self.get(self.REL), once)

    def test_undated_lines_take_the_profile_date_and_a_gone_profile_the_file_one(self) -> None:
        self.file(line="- It stops")
        self.migrate()
        self.assertIn("updated: 2026-09-09\n", self.get(self.REL))
        self.file(line="- It stops")
        os.unlink(self.vp("projects/demo.md"))
        self.migrate()
        self.assertIn("updated: 2026-10-20\n", self.get(self.REL))

    def test_other_files_are_left_alone(self) -> None:
        kept = {
            "knowledge/demo-user.md": self.file("knowledge/demo-user.md", src="user abcd1234"),
            "knowledge/demo-none.md": self.file("knowledge/demo-none.md", verified="none"),
        }
        self.migrate()
        for rel, text in kept.items():
            self.assertEqual(self.get(rel), text)
        self.put("projects/demo.md", "---\nverified: 2026-11-01\n---\n# demo\n")
        text = self.file(verified="2026-11-01")
        self.migrate()
        self.assertEqual(self.get(self.REL), text)

    def test_line_endings_and_a_bom_are_kept(self) -> None:
        raw = ("\ufeff" + self.file()).replace("\n", "\r\n").encode("utf-8")
        with open(self.vp(self.REL), "wb") as handle:
            handle.write(raw)
        self.migrate()
        with open(self.vp(self.REL), "rb") as handle:
            self.assertEqual(
                handle.read(), raw.replace(b"verified: 2026-12-17", b"updated: 2026-10-20")
            )

    def test_a_date_set_after_the_move_is_kept(self) -> None:
        text = self.file(verified="2026-12-20")
        self.log("move-knowledge", "2026-12-17")
        self.log("verify", "2026-12-20", "w-00000002")
        self.migrate()
        self.assertEqual(self.get(self.REL), text)

    def test_a_hand_edited_date_is_kept_and_an_undone_check_is_not(self) -> None:
        text = self.file(verified="2026-12-20")
        self.log("move-knowledge", "2026-12-17")
        self.migrate()  # the file no longer says what the move wrote
        self.assertEqual(self.get(self.REL), text)
        self.file()
        self.log("verify", "2026-12-20", "w-00000002")
        self.log("undo", "2026-12-17", "w-00000003", of="w-00000002")
        self.migrate()
        self.assertNotIn("verified", self.get(self.REL))

    def test_without_the_log_the_queue_day_decides(self) -> None:
        done = time.mktime(time.strptime("2026-12-17", "%Y-%m-%d")) + 3600
        self.seed_queue(
            queues.RULES,
            [{"id": "r123456", "kind": "overflow", "status": "accepted", "decided_t": done}],
        )
        text = self.file(verified="2026-12-20")
        self.migrate()
        self.assertEqual(self.get(self.REL), text)
        self.file()
        self.migrate()
        self.assertNotIn("verified", self.get(self.REL))

    def test_a_profile_checked_after_the_move_does_not_vouch_for_the_file(self) -> None:
        self.put("projects/demo.md", "---\nverified: 2026-12-21\n---\n# demo\n")
        self.file()
        self.log("move-knowledge", "2026-12-17")
        self.migrate()
        self.assertIn("updated: 2026-10-20\n", self.get(self.REL))

    def test_an_init_at_the_older_schema_shows_the_files(self) -> None:
        self.file()
        out = self.migrate("--dry-run")
        self.assertTrue(re.search(r"schema 12 -> 13 \(dry run\)\nmigrate: knowledge/demo", out))
        self.assertEqual(json.dumps(movedates.auto_ids({"sources": [AUTO]})), '["r123456"]')
