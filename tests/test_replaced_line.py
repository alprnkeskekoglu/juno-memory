"""Each writer that decides alone (#8): another word is another line, and a line that is replaced
is named, stands in the archive and comes back with `juno undo`, byte for byte."""

import os
import time
import unittest
from typing import Any

from juno.adapters import forgotten, guardio, queues, writelog
from juno.cmd import job
from juno.core import migrate, userglossary
from tests.support.cardcase import card, with_extract
from tests.support.guardcase import activate, pitfall
from tests.test_empty_files import QUOTE, Base
from tests.test_extract import ExtractCase
from tests.test_import_memory import Base as ImportBase
from tests.test_import_memory import note as memory_note
from tests.test_job_iris import IrisCase

READS = "The export job reads the ledger table every night"
WRITES = "The export job writes the ledger table every night"
AGAIN = "Export jobs read the ledger table every night"  # the words of READS
WHY = f"{READS} because the invoice needs it"
MONTH = f"archive/decayed/forgotten-{time.strftime('%Y-%m')}.md"
FILES = {
    "knowledge": ("knowledge/app-export.md", ("knowledge", "add", "--topic", "app-export", "--evidence", QUOTE)),
    "decision": ("decisions/app-export.md", ("decision", "--topic", "app-export", "--evidence", QUOTE)),
    "gotchas": ("projects/app.md", ("project", "gotchas", "--repo", "app", "--evidence", QUOTE)),
    "pitfall": ("pitfalls.md", ("pitfall", "--triggers", "ledger-export", "--evidence", QUOTE)),
    "thread": ("threads.md", ("thread", "add", "--tag", "app")),
    "capture": ("inbox.md", ("capture",)),
}  # fmt: skip


def bullets(text: str) -> list[str]:
    return [x for x in text.splitlines() if x.startswith("- ")]


class Verbs(Base):
    def test_another_word_is_another_line(self) -> None:
        for name, (rel, argv) in FILES.items():
            with self.subTest(name):
                self.ok(*argv, READS)
                before = bullets(self.get(rel))
                out = self.ok(*argv, WRITES)
                self.assertNotIn("replaced", out)
                rows = bullets(self.get(rel))
                self.assertEqual(rows[: len(before)], before)
                self.assertEqual(len(rows), len(before) + 1)
                self.assertIn(WRITES, rows[-1])
        self.assertFalse(self.there(MONTH))

    def test_a_replaced_line_is_named_archived_and_undone_to_the_same_bytes(self) -> None:
        for name, (rel, argv) in FILES.items():
            with self.subTest(name):
                self.ok(*argv, READS)
                before = self.raw(rel)
                (old,) = [x for x in bullets(self.get(rel)) if READS in x]
                archived = self.get(MONTH)
                out = self.ok(*argv, WHY)
                self.assertIn(f"now in the archive:\n  {old}", out)
                rows = [x for x in bullets(self.get(rel)) if "export job" in x]
                self.assertEqual(len(rows), 1)
                self.assertIn(WHY, rows[0])
                self.assertIn(f"{old} · replaced ", self.get(MONTH))
                last = [r for r in writelog.read(self.cfg) if r.get("file") == rel][-1]
                self.ok("undo", str(last["id"]))
                self.assertEqual(self.raw(rel), before)
                self.assertNotIn(f"{old} · replaced ", self.get(MONTH))
                self.assertEqual(bullets(self.get(MONTH)), bullets(archived))

    def test_the_lines_below_a_replaced_line_stay_and_are_in_its_archive_entry(self) -> None:
        for name, (rel, argv) in FILES.items():
            with self.subTest(name):
                self.ok(*argv, READS)
                (old,) = [x for x in bullets(self.get(rel)) if READS in x]
                item = f"{old}\n  only on the staging cluster\n  - and never by hand"
                self.put(rel, self.get(rel).replace(old, item))
                before, archived = self.raw(rel), self.get(MONTH)
                out = self.ok(*argv, WHY)
                text = self.get(rel)
                self.assertIn("\n  only on the staging cluster\n  - and never by hand\n", text)
                self.assertEqual(old in text, name not in ("pitfall", "thread"))
                if old in text:  # the new line stands beside the item
                    self.assertIn(item, text)
                    self.assertEqual(self.get(MONTH), archived)
                else:
                    entry = self.get(MONTH).partition(f"{old} · replaced ")[2].split("\n")
                    self.assertEqual(entry[1:3], item.split("\n")[1:])
                self.assertIn(WHY, text)
                last = [r for r in writelog.read(self.cfg) if r.get("file") == rel][-1]
                self.ok("undo", str(last["id"]))
                self.assertEqual((self.raw(rel), self.get(MONTH)), (before, archived), out)

    def test_a_line_that_says_less_is_not_written(self) -> None:
        for name in ("knowledge", "decision", "gotchas", "thread", "capture"):
            rel, argv = FILES[name]
            with self.subTest(name):
                self.ok(*argv, WHY)
                before = self.raw(rel)
                self.assertRegex(self.ok(*argv, AGAIN), "nothing written|already open")
                self.assertEqual(self.raw(rel), before)

    def test_the_words_in_brackets_count(self) -> None:
        rel, argv = FILES["knowledge"]
        for tail in ("(on staging)", "(on production)"):
            self.ok(*argv, f"{READS} {tail}")
        self.assertEqual(len(bullets(self.get(rel))), 2)

    def test_the_line_of_a_private_file_goes_to_the_private_archive(self) -> None:
        rel, argv = FILES["knowledge"]
        self.put(rel, f"---\ntopic: x\nvisibility: private\n---\n\n# x\n\n- {READS} · 2026-01-01\n")
        self.ok(*argv, WHY)
        self.assertFalse(self.there(MONTH))
        text = self.get(forgotten.path_now(True))
        self.assertIn("visibility: private", text)
        self.assertIn(f"- {READS} · 2026-01-01 · replaced ", text)

    def test_a_note(self) -> None:
        for slug, text in (("one", READS), ("two", WRITES), ("three", AGAIN), ("four", WHY)):
            self.ok("note", "--slug", slug, text)
        names = sorted(n[11:-3] for n in os.listdir(self.vp("notes")) if n[:2] == "20")
        self.assertEqual(names, ["four", "one", "two"])

    def test_an_idea_note(self) -> None:
        self.ok("idea", "--slug", "export", "A faster export")
        for text in (READS, WRITES, WHY):
            out = self.ok("idea", "--slug", "export", "--note", text)
        self.assertIn(READS, out)
        text = self.get("ideas/export.md")
        self.assertEqual([READS in text, WRITES in text, WHY in text], [True, True, True])
        self.assertEqual(text.count(READS), 1)

    def test_a_self_line(self) -> None:
        rel = "self/values.md"
        quotes = [f"number {n}: I want the reports short and plain" for n in range(3)]
        texts = (
            "Prefers short reports", "Prefers long reports", "Prefers short reports because time is scarce",
        )  # fmt: skip
        for n, (quote, text) in enumerate(zip(quotes, texts, strict=True), 2):
            self.prompt(quote, f"pid0000{n}")
            before = self.raw(rel) if self.there(rel) else b""
            out = self.ok("self", "--file", "values", "--evidence", quote, text)
        rows = bullets(self.get(rel))
        self.assertEqual([r.split(" · ")[0][2:] for r in rows], [texts[2], texts[1]])
        self.assertIn(f"- {texts[0]} · ", out)
        self.assertIn(f"- {texts[0]} · ", self.get(MONTH))
        self.ok("undo", self.wid(out))
        self.assertEqual(self.raw(rel), before)

    def test_a_guarded_pitfall_is_never_replaced(self) -> None:
        row = (
            f"- {READS} · triggers: ledger-export · guard: ledger.*csv · e; segment a · 2026-01-01"
        )
        self.put("pitfalls.md", f"# Pitfalls\n\n{row}\n")
        self.ok(*FILES["pitfall"][1], WHY)
        rows = bullets(self.get("pitfalls.md"))
        self.assertEqual((len(rows), rows[0]), (2, row))

    def test_an_accepted_guard_ends_with_its_text_and_the_old_lines_are_archived(self) -> None:
        self.put("pitfalls.md", f"# Pitfalls\n\n{pitfall(READS)}\n")
        name = activate(self.cfg, READS)
        out = self.ok(*FILES["pitfall"][1], WHY)  # a line of its own: the acceptance stands
        self.assertNotIn("no longer active", out)
        self.assertEqual(guardio.load(self.cfg)[name]["status"], "active")
        self.assertFalse(self.there(MONTH))
        before, old = self.raw("pitfalls.md"), bullets(self.get("pitfalls.md"))
        was = ("--was", READS, "--was", WHY)
        out = self.ok("fix", "--merge", "pitfalls.md:3,4", *was, "--evidence", QUOTE, pitfall(WHY))
        self.assertIn(f"the guard of {name} is no longer active", out)
        for row in old:
            self.assertIn(row, self.get(MONTH))
        out = self.ok("undo", self.wid(out))
        self.assertIn("is active again", out)
        self.assertEqual(self.raw("pitfalls.md"), before)
        self.assertEqual(guardio.load(self.cfg)[name]["status"], "active")
        self.assertEqual(bullets(self.get(MONTH)), [])

    def test_consolidate_and_doctor_offer_no_command_that_loses_a_word(self) -> None:
        shape = "- {} · triggers: ledger-export · {}e; segment abcd1234 · 2026-01-01"
        guarded = shape.format(READS, "guard: ledger.*csv · ")
        self.put("pitfalls.md", f"{guarded}\n{shape.format(WRITES, '')}\n")
        self.put(
            "knowledge/app-export.md", f"# x\n\n- {READS} · 2026-01-01\n- {WRITES} · 2026-01-01\n"
        )
        for rel in ("pitfalls.md", "knowledge/app-export.md"):
            out = self.ok("consolidate", rel)
            self.assertIn("no near-duplicate lines", out)
            self.assertIn("Possible duplicates", out)
            (merge,) = [x for x in out.splitlines() if "juno fix --merge" in x]
            self.assertIn('"<', merge)
            self.assertNotIn(READS, merge)
        self.assertNotIn("juno forget", " ".join(t for _, t in self.checks("pitfalls")))
        self.put("pitfalls.md", f"{guarded}\n{shape.format(AGAIN, '')}\n")
        self.assertIn(READS, self.ok("consolidate", "pitfalls.md").split("juno fix --merge")[1])
        self.assertIn("juno forget pitfalls.md:2", " ".join(t for _, t in self.checks("pitfalls")))


class Import(ImportBase):
    def test_an_import(self) -> None:
        self.put(
            "projects/app.md", f"---\nrepo: app\n---\n\n## Gotchas\n\n- {READS} · 2026-01-01\n"
        )
        slug = self.seed()
        self.memory(slug, "a.md", memory_note("a", "project", WRITES))
        self.memory(slug, "b.md", memory_note("b", "project", WHY))
        code, out = self.sb.cli("import-memory")
        self.assertEqual(code, 0, out)
        text = self.get("projects/app.md")
        self.assertEqual((text.count(READS), WHY in text, WRITES in text), (1, True, True))
        self.assertIn(f"- {READS} · 2026-01-01", out)
        self.assertIn(f"- {READS} · 2026-01-01 · replaced ", self.get(MONTH))


class SessionEnd(ExtractCase):
    def rows(self, rel: str) -> list[str]:
        return bullets(self.read(rel))

    def archived(self) -> str:
        return self.read(MONTH) if os.path.exists(os.path.join(self.sb.vault, MONTH)) else ""

    def run_twice(self, *kinds: dict[str, Any]) -> list[dict[str, Any]]:
        found = []
        for kind in kinds:
            self.start()
            self.redirty()
            found.append(self.run_card(with_extract(card(), kind)))
        return found

    def test_pitfalls(self) -> None:
        def item(text: str) -> dict[str, Any]:
            return {
                "pitfalls": [
                    {"text": text, "evidence": "src/money.py", "triggers": ["ledger-export"]}
                ]
            }

        self.run_twice(item(READS), item(WRITES))
        self.assertEqual(len(self.rows("pitfalls.md")), 2)
        old = self.rows("pitfalls.md")[0]
        self.assertEqual(self.archived(), "")
        (row,) = self.run_twice(item(WHY))
        self.assertEqual(len(self.rows("pitfalls.md")), 2)
        self.assertIn(WHY, self.rows("pitfalls.md")[0])
        self.assertEqual(row["replaced"], [old])
        self.assertIn(f"{old} · replaced ", self.archived())

    def test_a_named_line_with_another_verb_is_refused(self) -> None:
        from juno.core import dupcand

        item = {"evidence": "src/money.py", "triggers": ["ledger-export"]}
        claim = {"same_as": dupcand.line_id("p", READS)}
        rows = self.run_twice(
            {"pitfalls": [{**item, "text": READS}]},
            {"pitfalls": [{**item, "text": WRITES, **claim}]},
        )
        self.assertEqual(rows[1]["pitfalls"]["written"][0]["same_as"], "unrelated")
        self.assertEqual(len(self.rows("pitfalls.md")), 2)

    def test_install_and_publish_stay_two_with_and_without_a_claim(self) -> None:
        from juno.core import dupcand

        one = "npm install fails behind the proxy unless the registry is set in npmrc"
        two = "npm publish fails behind the proxy unless the token is set in npmrc"
        item = {"evidence": "src/money.py", "triggers": ["npm-proxy"]}
        for claim in ({}, {"same_as": dupcand.line_id("p", one)}):
            self.write("pitfalls.md", "# Pitfalls\n")
            self.run_twice(
                {"pitfalls": [{**item, "text": one}]},
                {"pitfalls": [{**item, "text": two, **claim}]},
            )
            self.assertEqual(len(self.rows("pitfalls.md")), 2)

    def test_threads(self) -> None:
        def item(text: str) -> dict[str, Any]:
            return {"threads": {"open": [{"tag": "billing-api", "text": text}]}}

        self.run_twice(item(READS), item(WRITES))
        self.assertEqual(len(self.rows("threads.md")), 2)
        old = self.rows("threads.md")[0]
        self.run_twice(item(WHY))
        self.assertIn(WHY, self.rows("threads.md")[0])
        self.assertEqual(len(self.rows("threads.md")), 2)
        self.assertIn(f"{old} · replaced ", self.archived())

    def test_knowledge(self) -> None:
        def item(text: str) -> dict[str, Any]:
            return {
                "knowledge": [
                    {"file": "projects/billing-api.md", "text": text, "evidence": "src/money.py"}
                ]
            }

        never = "Never run the batch by hand"
        self.run_twice(item(never), item("Run the batch by hand"), item(AGAIN), item(WRITES))
        self.assertEqual(len(self.rows("projects/billing-api.md")), 4)
        self.run_twice(item(READS), item("Do not run the batch by hand"))
        self.assertEqual(len(self.rows("projects/billing-api.md")), 4)

    def test_self_lines(self) -> None:
        def item(text: str) -> dict[str, Any]:
            quote = "always run make lint before you commit"
            return {"self": [{"file": "values", "text": text, "quote": quote}]}

        self.run_twice(item("Prefers short reports"), item("Prefers long reports"))
        self.assertEqual(len(self.rows("self/values.md")), 2)

    def test_rule_candidates(self) -> None:
        self.start("always run make lint before you commit")
        self.write(
            "rules/global.md",
            '- 2026-01-01 · Run make test before committing · src: user abcd1234 · "x"\n',
        )
        rule = {"rule": "Run make lint before committing", "scope": "global"}
        row = self.ext(rules=[{**rule, "quote": "always run make lint before you commit"}])
        self.assertEqual((row["rules"]["duplicate"], row["rules"]["queued"]), (0, 1))
        self.assertEqual(len(queues.pending(self.cfg(), queues.RULES)), 1)


class Job(IrisCase):
    def test_a_job_row(self) -> None:
        rows = [self.add(text) for text in (READS, WRITES, AGAIN)]
        result = job.execute(self.cfg(), "r1", rows)
        self.assertEqual(self.statuses(result), ["written", "written", "refused"])
        text = self.get("knowledge/channel-demo.md")
        self.assertEqual((READS in text, WRITES in text, AGAIN in text), (True, True, False))


class Migration(unittest.TestCase):
    def test_two_decision_files_keep_both_wordings_and_one_of_the_same_text(self) -> None:
        head = "---\ntopic: ABC-6\n---\n## Current\n\n"
        one = f"- {READS} (user abcd1234, 2026-05-04)"
        two = f"- {WHY} (user abcd1234, 2026-05-05)"
        merged = migrate.merge_decision_files(f"{head}{one}\n", f"{head}{one}\n{two}\n")
        self.assertEqual(bullets(merged), [one, two])


class Glossary(unittest.TestCase):
    def test_a_group_only_ever_gains_terms(self) -> None:
        first = userglossary.add("", ["read job", "reader"], "none")[0]
        second = userglossary.add(first, ["write job", "writer"], "none")[0]
        self.assertEqual(len(bullets(second)), 2)
        third = userglossary.add(second, ["reader", "read task"], "none")[0]
        for term in ("read job", "reader", "read task", "write job", "writer"):
            self.assertIn(term, third)


del Base, ImportBase, ExtractCase, IrisCase

if __name__ == "__main__":
    unittest.main()
