"""Issue #124: a knowledge or rule file leaves the vault with its last content line, and one undo
brings back its bytes."""

import json
import os
import shutil
import time

from juno.adapters import gate, topicsio, writelog
from juno.adapters.vaultview import DiskVault
from juno.core import emptyfile, migrate
from tests.support.stalefix import OLD_LINE, REL, StaleCase
from tests.support.write import WriteCase

QUOTE = "this is the first typed prompt"
DAY = time.strftime("%Y-%m-%d")
FORGOTTEN = f"archive/decayed/forgotten-{DAY[:7]}.md"
HISTORY = "archive/rules/history.md"
KNOW = "knowledge/app-batch.md"
TYPED = "rules/topics/typed.md"
OTHER = "rules/topics/other.md"
HEAD = (
    "---\ntitle: app batch\nrepos: [app]\nsources: [user abcd1234]\ntriggers: [batch-run]\n---\n\n"
    "# app-batch\n\n"
)
FACT = "- The batch command stops at a refused item · 2026-01-01"
SECOND = "- The batch command logs each item · 2026-01-02"
RULE = '- 2026-01-01 · Keep the typed output short · src: user abcd1234 · "q"'


def topic(name: str, triggers: str, *rules: str) -> str:
    return f"# Rules: topic:{name}\ntriggers: {triggers}\n\n" + "".join(r + "\n" for r in rules)


class Base(WriteCase):
    def ok(self, *argv: str) -> str:
        code, out = self.juno(*argv)
        self.assertEqual(code, 0, out)
        return out

    def wid(self, out: str) -> str:
        return out.split("(write ")[1].split(";")[0]

    def there(self, rel: str) -> bool:
        return os.path.exists(self.vp(rel))

    def raw(self, rel: str) -> bytes:
        with open(self.vp(rel), "rb") as handle:
            return handle.read()

    def put_raw(self, rel: str, data: bytes) -> None:
        self.put(rel, "")
        with open(self.vp(rel), "wb") as handle:
            handle.write(data)

    def checks(self, name: str) -> list[tuple[str, str]]:
        _, out = self.juno("doctor", "--json", *self.sb.install_args())
        return [(c["status"], c["detail"]) for c in json.loads(out)["checks"] if c["name"] == name]

    def forget(self, rel: str = KNOW, line: int = 10, was: str = "The batch command") -> str:
        return self.ok("forget", f"{rel}:{line}", "--was", was, "--evidence", QUOTE)


class Forget(Base):
    def test_the_last_fact_takes_the_file_and_one_undo_restores_it(self) -> None:
        self.put(KNOW, HEAD + FACT + "\n\nLinks: [[projects/app]] (the profile)\n")
        before = self.raw(KNOW)
        self.assertIn("knowledge-app-batch", {str(e[0]) for e in topicsio.index(self.cfg)})
        out = self.forget()
        self.assertFalse(self.there(KNOW))
        self.assertIn(f"{KNOW} had no other content line and left the vault", out)
        self.assertEqual(topicsio.index(self.cfg), [])
        kept = self.get(FORGOTTEN)
        for part in (FACT, f"from {KNOW}", "triggers: [batch-run]", "Links: [[projects/app]]"):
            self.assertIn(part, kept)
        self.ok("undo", self.wid(out))
        self.assertEqual(self.raw(KNOW), before)
        self.assertFalse(self.there(FORGOTTEN))

    def test_undo_gives_the_same_bytes_whatever_the_line_ends(self) -> None:
        text = HEAD + FACT
        for data in (
            text.encode(),
            (text + "\n\n\n").encode(),
            ("\ufeff" + text + "\n").replace("\n", "\r\n").encode(),
        ):
            self.put_raw(KNOW, data)
            out = self.forget()
            self.assertFalse(self.there(KNOW))
            self.ok("undo", self.wid(out))
            self.assertEqual(self.raw(KNOW), data)

    def test_one_of_two_facts_leaves_the_file_with_the_other(self) -> None:
        data = ("\ufeff" + HEAD + FACT + "\n" + SECOND).encode()
        self.put_raw(KNOW, data)
        out = self.forget()
        self.assertIn(SECOND, self.get(KNOW))
        self.assertNotIn("left the vault", out)
        self.ok("undo", self.wid(out))
        self.assertEqual(self.raw(KNOW), data)

    def test_a_paragraph_or_a_summary_is_content(self) -> None:
        self.put(KNOW, HEAD + FACT + "\n\nA paragraph the user wrote.\n")
        self.forget()
        self.assertIn("A paragraph the user wrote.", self.get(KNOW))
        self.put(KNOW, HEAD.replace("title:", "summary: Batch stops.\ntitle:") + FACT + "\n")
        self.forget(line=11)
        self.assertTrue(self.there(KNOW))

    def test_two_forgets_in_a_month_are_undone_in_any_order(self) -> None:
        self.put(KNOW, HEAD + FACT + "\n")
        self.put("knowledge/app-log.md", HEAD + SECOND + "\n")
        first = self.wid(self.forget())
        second = self.wid(self.forget("knowledge/app-log.md"))
        self.ok("undo", first)
        self.assertEqual(self.get(KNOW), HEAD + FACT + "\n")
        self.assertIn(SECOND, self.get(FORGOTTEN))
        self.ok("undo", second)
        self.assertEqual(self.get("knowledge/app-log.md"), HEAD + SECOND + "\n")

    def test_undo_after_the_slug_was_reused_is_refused_with_the_reason(self) -> None:
        self.put(KNOW, HEAD + FACT + "\n")
        wid = self.wid(self.forget())
        archived = self.get(FORGOTTEN)
        self.ok("knowledge", "add", "--topic", "app-batch", "--evidence", QUOTE, "A new batch fact")
        new = self.get(KNOW)
        self.assertEqual(self.get(FORGOTTEN), archived)
        code, out = self.juno("undo", wid)
        self.assertEqual(code, 2, out)
        self.assertIn(f"{KNOW} was written again since", out)
        self.assertEqual(self.get(KNOW), new)
        self.put(KNOW, "# written by hand, not in the log\n")
        self.assertEqual(self.juno("undo", wid)[0], 2)
        self.assertEqual(self.get(KNOW), "# written by hand, not in the log\n")

    def test_at_the_session_cap_the_line_still_reaches_the_archive(self) -> None:
        self.set_config("[caps]\nrun_max = 1\n")
        self.put(KNOW, HEAD + FACT + "\n")
        self.forget()
        self.assertIn(FACT, self.get(FORGOTTEN))


class Merge(Base):
    def merge(self, text: str) -> str:
        was = ("--was", "The batch command", "--was", "The batch command")
        return self.ok("fix", "--merge", f"{KNOW}:10,11", *was, "--evidence", QUOTE, text)

    def test_a_merge_that_leaves_no_fact_follows_forget(self) -> None:
        self.put(KNOW, HEAD + FACT[2:] + "\n" + SECOND[2:] + "\n")
        before = self.raw(KNOW)
        out = self.merge("Links: [[projects/app]] (the profile)")
        self.assertFalse(self.there(KNOW))
        kept = self.get(FORGOTTEN)
        self.assertIn(FACT[2:], kept)
        self.assertIn(SECOND[2:], kept)
        self.assertIn("triggers: [batch-run]", kept)
        self.ok("undo", self.wid(out))
        self.assertEqual(self.raw(KNOW), before)

    def test_a_merge_into_a_fact_keeps_the_file(self) -> None:
        self.put(KNOW, HEAD + FACT + "\n" + SECOND + "\n")
        self.merge("The batch command logs each item and stops at a refused one")
        self.assertIn("stops at a refused one", self.get(KNOW))


class Rules(Base):
    def move(self, source: str = "topic:typed") -> str:
        return self.ok(
            *("rule", "move", "--from", source, "--to", "topic:other"),
            *("--quote", "this is the first typed prompt", "1"),
        )

    def test_a_moved_last_rule_takes_its_topic_file(self) -> None:
        self.put(TYPED, topic("typed", "alpha-x, beta-y", RULE))
        self.put(OTHER, topic("other", "gamma-z"))
        before = {rel: self.raw(rel) for rel in (TYPED, OTHER)}
        out = self.move()
        self.assertFalse(self.there(TYPED))
        self.assertIn(RULE, self.get(OTHER))
        self.assertIn(f"removed file {TYPED} · write {self.wid(out)}", self.get(HISTORY))
        self.assertIn("triggers: alpha-x, beta-y", self.get(HISTORY))
        self.ok("undo", self.wid(out))
        self.assertEqual({rel: self.raw(rel) for rel in before}, before)
        self.assertNotIn("removed file", self.get(HISTORY))

    def test_a_removed_last_rule_keeps_the_triggers_in_the_history(self) -> None:
        self.put(TYPED, topic("typed", "alpha-x", RULE))
        before = self.raw(TYPED)
        out = self.ok("rule", "remove", "--scope", "topic:typed", "--quote", QUOTE, "1")
        self.assertFalse(self.there(TYPED))
        history = self.get(HISTORY)
        self.assertIn("removed rule 1", history)
        self.assertIn("triggers: alpha-x", history)
        self.ok("undo", self.wid(out))
        self.assertEqual(self.raw(TYPED), before)

    def test_a_file_with_a_rule_or_a_paragraph_left_stays(self) -> None:
        self.put(OTHER, topic("other", "gamma-z"))
        second = RULE.replace("short", "plain")
        for rest in (second, "A paragraph the user wrote."):
            self.put(TYPED, topic("typed", "alpha-x", RULE, rest))
            self.ok("rule", "remove", "--scope", "topic:typed", "--quote", QUOTE, "1")
            self.assertIn(rest, self.get(TYPED))
        self.assertNotIn("removed file", self.get(HISTORY))


class Migration(Base):
    def seed(self) -> None:
        self.put(KNOW, HEAD)
        self.put("knowledge/app-hid.md", HEAD.replace("triggers: [batch-run]", "status: archived"))
        self.put("knowledge/app-full.md", HEAD + FACT + "\n")
        self.put("knowledge/app-text.md", HEAD + "A paragraph the user wrote.\n")
        self.put(TYPED, topic("typed", "alpha-x"))
        self.put(OTHER, topic("other", "gamma-z", RULE))

    def migrate(self, *argv: str) -> str:
        toml = self.vp("juno-brain.toml")
        with open(toml, encoding="utf-8") as handle:
            text = handle.read()
        with open(toml, "w", encoding="utf-8") as handle:
            handle.write(migrate.write_schema(text, 13))
        shutil.rmtree(os.path.join(self.sb.state, "backups"), ignore_errors=True)
        return self.ok("migrate", "--to", "14", *argv)

    def test_the_step_archives_both_kinds_and_doctor_lists_none(self) -> None:
        self.seed()
        warned = [d for s, d in self.checks("empty files") if s == "WARN"]
        self.assertEqual(len(warned), 3, warned)
        out = self.migrate("--dry-run")
        self.assertIn(f"{KNOW} has no content line: would archive it", out)
        self.assertTrue(self.there(KNOW) and self.there(TYPED))
        self.migrate()
        gone = (KNOW, "knowledge/app-hid.md", TYPED)
        kept = ("knowledge/app-full.md", "knowledge/app-text.md", OTHER)
        self.assertEqual([r for r in (*gone, *kept) if self.there(r)], list(kept))
        self.assertIn(f"from {KNOW} · knowledge frontmatter: title: app batch", self.get(FORGOTTEN))
        self.assertIn(f"removed file {TYPED} · triggers: alpha-x", self.get(HISTORY))
        self.assertEqual({s for s, _ in self.checks("empty files")}, {"PASS"})
        before = self.get(FORGOTTEN), self.get(HISTORY)
        self.migrate()
        self.assertEqual((self.get(FORGOTTEN), self.get(HISTORY)), before)

    def test_the_flag_does_the_same_later(self) -> None:
        self.seed()
        self.assertIn(f"empty: would archive {TYPED}", self.ok("migrate", "--empty", "--dry-run"))
        self.assertTrue(self.there(TYPED))
        self.ok("migrate", "--empty")
        self.assertFalse(self.there(TYPED) or self.there(KNOW))
        self.assertIn("no empty knowledge", self.ok("migrate", "--empty"))

    def test_a_private_empty_file_is_counted_not_named(self) -> None:
        self.put(KNOW, HEAD.replace("triggers: [batch-run]", "visibility: private"))
        [(status, detail)] = self.checks("empty files")
        self.assertEqual(status, "WARN")
        self.assertNotIn("app-batch", detail)


class Links(Base):
    def links(self) -> list[tuple[str, str]]:
        return [(s, d) for s, d in self.checks("links") if "broken" in d or "ghost" in d]

    def seed(self) -> None:
        self.put(KNOW, HEAD + FACT + "\n")
        self.put(
            "notes/2026-01-01-a.md",
            "---\nsource: abcd1234\n---\n\nSee [[knowledge/app-batch]], [[app-batch|the file]], "
            "[md](../knowledge/app-batch.md) and [[rules/topics/typed]].\n",
        )
        self.put(TYPED, topic("typed", "alpha-x"))

    def test_a_link_to_an_archived_file_is_not_broken(self) -> None:
        self.seed()
        self.forget()
        self.ok("migrate", "--empty")
        said = "4 links point to files archived with their last line (not broken)"
        self.assertEqual(self.links(), [("INFO", said)])

    def test_a_link_to_a_file_that_went_another_way_still_is(self) -> None:
        self.seed()
        os.unlink(self.vp(KNOW))
        self.assertIn("WARN", {s for s, _ in self.links()})


class Callers(StaleCase):
    def test_the_stale_fixer_archives_the_last_fact_with_the_file(self) -> None:
        text = self.get(REL)
        head = text[: text.index("- ")]
        self.put(REL, f"{head}{OLD_LINE}\n\nLinks: [[projects/app]] (see `src/retry.py`)\n")
        entries = [
            self.world.gone_entry(line=8),
            self.world.ok_entry(10, "Links: [[projects/app]] (see `src/retry.py`)"),
        ]
        out, _ = self.run_job(entries)
        # Every line is settled, but there is no file left to stamp `verified` on.
        self.assertEqual((out.row["archived"], out.row["verified"]), (1, 0), out.row)
        self.assertEqual((out.row["status"], out.row["rejected"]), ("ok", []))
        self.assertFalse(os.path.exists(self.vp(REL)))
        self.assertIn(OLD_LINE, self.get(FORGOTTEN))


class Definition(Base):
    def test_what_counts_as_content(self) -> None:
        for body, empty in (
            ("", True),
            ("# T\n\n## Sub\n", True),
            ("Links: [[a]] (why it matters)\n", True),
            ("<!-- a\ncomment -->\n", True),
            ("- fact\n", False),
            ("A paragraph\n", False),
            ("```\n# code\n```\n", False),
        ):
            self.assertEqual(emptyfile.empty(KNOW, HEAD + body), empty, body)
        self.assertTrue(emptyfile.empty(TYPED, topic("typed", "a")))
        self.assertFalse(emptyfile.empty("rules/global.md", "# Rules: global\n"))
        self.assertFalse(emptyfile.empty("projects/app.md", "# app\n"))

    def test_the_log_keeps_the_exact_text_only_when_lines_cannot(self) -> None:
        self.put(KNOW, HEAD + FACT + "\n" + SECOND + "\n")
        self.forget()
        self.assertFalse([r for r in writelog.read(self.cfg) if "before" in r])
        self.assertEqual(gate.exact_before(self.vp("knowledge/none.md"), ""), {})
        self.assertEqual(DiskVault(self.cfg).read(KNOW).count("- "), 1)
