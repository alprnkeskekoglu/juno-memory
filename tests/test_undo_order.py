"""Issue #124: writes that take a file's lines, and then the file, are undone in any order."""

import itertools
import os

from juno.core import undoplan
from tests.test_empty_files import (
    HEAD,
    KNOW,
    QUOTE,
    RULE,
    TYPED,
    Base,
    topic,
)

NOTE = "notes/2026-01-01-batch.md"
NOTE_HEAD = "---\nsource: abcd1234\nrepos: [app]\n---\n\n"
WORDS = ("stops at a refused item", "logs each item", "sorts the rows")
FACTS = [f"- The batch command {w} · 2026-01-0{n}" for n, w in enumerate(WORDS, 1)]
RULES = [RULE.replace("short", w) for w in ("short", "plain", "polite")]


class Order(Base):
    def forget_all(self, rel: str, texts: list[str]) -> list[str]:
        ids = []
        for text in texts:
            at = self.get(rel).splitlines().index(text) + 1
            ids.append(self.wid(self.forget(rel, at, text[2:30])))
        return ids

    def remove_all(self, texts: list[str]) -> list[str]:
        argv = ("rule", "remove", "--scope", "topic:typed", "--quote", QUOTE, "1")
        return [self.wid(self.ok(*argv)) for _ in texts]

    def every_order(self, rel: str, head: str, texts: list[str], reverse: bool = False) -> None:
        for order in itertools.permutations(range(len(texts))):
            with self.subTest(rel=rel, order=order):
                self.put(rel, head + "\n".join(texts) + "\n")
                before = self.raw(rel)
                rules = rel.startswith("rules/")
                away = texts[::-1] if reverse else texts
                ids = self.remove_all(texts) if rules else self.forget_all(rel, away)
                self.assertFalse(self.there(rel))
                back: list[str] = []
                for n in order:
                    self.ok("undo", ids[n])
                    back.append(away[n])
                    now = self.get(rel)
                    self.assertTrue(now.startswith(head.rstrip("\n")), now)
                    for text in texts:
                        self.assertEqual(now.count(text), int(text in back), now)
                self.assertEqual(self.raw(rel), before)

    def test_knowledge(self) -> None:
        self.every_order(KNOW, HEAD, FACTS)
        self.every_order(KNOW, HEAD, FACTS, reverse=True)

    def test_notes(self) -> None:
        self.every_order(NOTE, NOTE_HEAD, FACTS)

    def test_rule_topics(self) -> None:
        self.every_order(TYPED, topic("typed", "alpha-x"), RULES)

    def test_other_line_ends_come_back_with_the_last_undo(self) -> None:
        data = ("\ufeff" + HEAD + "\n".join(FACTS)).replace("\n", "\r\n").encode()
        self.put_raw(KNOW, data)
        first, second, third = self.forget_all(KNOW, FACTS)
        for wid in (second, first, third):
            self.ok("undo", wid)
        self.assertEqual(self.raw(KNOW), data)

    def test_a_line_does_not_come_back_into_a_file_made_anew(self) -> None:
        text = f"{HEAD}{FACTS[0]}\n  but never on the replica\n"
        self.put(KNOW, text)
        was = ("--was", "but never on", "--evidence", QUOTE)
        first = self.wid(self.ok("forget", f"{KNOW}:11", *was))
        second = self.wid(self.forget())
        fact = ("--topic", "app-batch", "--evidence", QUOTE, "A new fact here")
        third = self.wid(self.ok("knowledge", "add", *fact))
        code, out = self.juno("undo", first)
        self.assertEqual((code, f"`juno undo {third}` first" in out), (2, True), out)
        self.assertNotIn("replica", self.get(KNOW))
        for wid in (third, second, first):
            self.ok("undo", wid)
        self.assertEqual(self.get(KNOW), text)

    def test_a_line_comes_back_only_below_what_it_belongs_to(self) -> None:
        for gap in ("", "\n", "\n\n"):
            with self.subTest(gap=gap):
                text = f"{HEAD}{FACTS[1]}\n{FACTS[0]}\n{gap}  but never on the replica\n"
                self.put(KNOW, text)
                was = ("--was", "but never on", "--evidence", QUOTE)
                first = self.wid(self.ok("forget", f"{KNOW}:{12 + len(gap)}", *was))
                item = ("--was", FACTS[0][2:], "--evidence", QUOTE)
                second = self.wid(self.ok("forget", f"{KNOW}:11", *item))
                code, out = self.juno("undo", first)
                self.assertEqual((code, f"`juno undo {second}` first" in out), (2, True), out)
                for wid in (second, first):
                    self.ok("undo", wid)
                self.assertEqual(self.get(KNOW), text)

    def test_a_line_comes_back_above_what_was_added_since(self) -> None:
        text = f"{HEAD}{FACTS[0]}\n  but never on the replica\n"
        self.put(KNOW, text)
        was = ("--was", "but never on", "--evidence", QUOTE)
        wid = self.wid(self.ok("forget", f"{KNOW}:11", *was))
        fact = ("--topic", "app-batch", "--evidence", QUOTE, "A new fact here")
        self.ok("knowledge", "add", *fact)
        self.ok("undo", wid)
        self.assertTrue(self.get(KNOW).startswith(text), self.get(KNOW))
        self.assertIn("A new fact here", self.get(KNOW))

    def test_a_paragraph_does_not_come_back_below_a_new_item(self) -> None:
        text = f"{HEAD}{FACTS[0]}\n\n  But never on the replica.\n\n## Later\n- x\n"
        self.put(KNOW, text)
        was = ("--was", "But never on", "--evidence", QUOTE)
        first = self.wid(self.ok("forget", f"{KNOW}:12", *was))
        fact = ("--topic", "app-batch", "--evidence", QUOTE, "A new fact here")
        second = self.wid(self.ok("knowledge", "add", *fact))
        code, out = self.juno("undo", first)
        self.assertEqual((code, f"`juno undo {second}` first" in out), (2, True), out)
        for wid in (second, first):
            self.ok("undo", wid)
        self.assertEqual(self.get(KNOW), text)

    def test_a_line_of_a_merged_item_waits_for_the_undo_of_the_merge(self) -> None:
        text = f"{HEAD}{FACTS[0]}\n  but never on the replica\n{FACTS[1]}\n"
        self.put(KNOW, text)
        was = ("--was", "but never on", "--evidence", QUOTE)
        first = self.wid(self.ok("forget", f"{KNOW}:11", *was))
        was = ("--was", FACTS[0][2:], "--was", FACTS[1][2:], "--evidence", QUOTE)
        new = "The batch command stops and logs"
        second = self.wid(self.ok("fix", "--merge", f"{KNOW}:10,11", *was, new))
        code, out = self.juno("undo", first)
        self.assertEqual((code, f"`juno undo {second}` first" in out), (2, True), out)
        for wid in (second, first):
            self.ok("undo", wid)
        self.assertEqual(self.get(KNOW), text)

    def add(self, *words: str) -> list[str]:
        """A line for the section or file each, and the ids of the writes."""
        verb = ("project", "gotchas", "--repo", "app", "--evidence", QUOTE)
        if words[0] == "fact":
            verb = ("knowledge", "add", "--topic", "app-batch", "--evidence", QUOTE)
        return [self.wid(self.ok(*verb, x)) for x in words[1:]]

    def test_the_heading_a_write_brought_stays_for_the_lines_below_it(self) -> None:
        new = ("Run make first", "The mock server needs port 8080", "Backups go to a second disk")
        shop = "# app\n\n## Purpose\n- a shop for tea\n- and for cups\n"
        staging = f"{HEAD}Only on staging:\n- drop the tables\n"
        for kind, rel, text, head in (
            ("line", "projects/app.md", shop, "## Gotchas"),
            ("fact", KNOW, staging, "## More"),
        ):
            for order in itertools.permutations(range(3)):
                with self.subTest(rel=rel, order=order):
                    self.put(rel, text)
                    ids = self.add(kind, *new)
                    left = set(range(3))
                    for n in order:
                        self.ok("undo", ids[n])
                        left.discard(n)
                        now = self.get(rel)
                        self.assertEqual([x in now for x in new], [n in left for n in range(3)])
                        if left:
                            self.assertTrue(now.startswith(text), now)
                            below = now[len(text) :].partition(head)[2].strip().split("\n")
                            self.assertEqual(len(below), len(left), now)
                    self.assertEqual(self.get(rel), text)

    def test_a_heading_goes_with_its_last_line_although_another_write_stands(self) -> None:
        text = "# app\n\n## Purpose\n- a shop for tea\n"
        rel = "projects/app.md"
        self.put(rel, text)
        first, second = self.add("line", "Run make first", "The mock server needs port 8080")
        fix = ("fix", f"{rel}:4", "--was", "a shop for tea", "--evidence", QUOTE)
        self.ok(*fix, "a shop for tea and cups")
        for wid in (first, second):
            self.ok("undo", wid)
        self.assertEqual(self.get(rel), text.replace("tea", "tea and cups"))

    def test_the_first_of_several_lines_goes_where_all_items_stand_under_a_heading(self) -> None:
        text = f"{HEAD}## Never\n- drop the tables\n"
        for order in itertools.permutations(range(3)):
            with self.subTest(order=order):
                self.put(KNOW, text)
                ids = self.add("fact", *(f"{x} runs at night" for x in ("One", "Two", "Three")))
                for n in order:
                    self.ok("undo", ids[n])
                self.assertEqual(self.get(KNOW), text)

    def test_a_line_somebody_put_under_the_written_one_keeps_it(self) -> None:
        self.put(KNOW, f"{HEAD}- drop the tables\n")
        (first,) = self.add("fact", "One runs at night")
        self.put(KNOW, self.get(KNOW) + "  - but not on sundays\n")
        before = self.raw(KNOW)
        code, out = self.juno("undo", first)
        self.assertEqual((code, self.raw(KNOW)), (2, before), out)

    def test_code_below_the_written_line_stays_when_it_goes(self) -> None:
        text = "# app\n\n## Gotchas\n~~~sh\n- make all\n~~~\n\n## Links\n"
        rel = "projects/app.md"
        self.put(rel, text)
        (first,) = self.add("line", "Run make first")
        decision = "The app keeps its lists in one file"
        self.ok("decision", "--topic", "app", "--evidence", QUOTE, decision)
        self.ok("undo", first)
        now = self.get(rel)
        self.assertIn(decision, now)
        self.assertIn(text.partition("## Gotchas")[2].strip(), now)
        self.assertNotIn("Run make", now)

    def test_a_line_comes_back_under_its_whole_lead_in_only(self) -> None:
        lead = "Never do any of these on the cluster\non production, day or night:\n"
        self.put(KNOW, f"{HEAD}{FACTS[0]}\n\n{lead}- drop the tables\n")
        rows = self.get(KNOW).split("\n")
        ids = []
        for line, was in (
            ("- drop the tables", "drop the tables"),
            (lead.split("\n")[1], "on production, day"),
        ):
            at = self.get(KNOW).split("\n").index(line) + 1
            ids.append(
                self.wid(self.ok("forget", f"{KNOW}:{at}", "--was", was, "--evidence", QUOTE))
            )
        code, out = self.juno("undo", ids[0])
        self.assertEqual((code, f"`juno undo {ids[1]}` first" in out), (2, True), out)
        for wid in reversed(ids):
            self.ok("undo", wid)
        self.assertEqual(self.get(KNOW).split("\n"), rows)

    def test_other_line_ends_of_other_lines_survive_every_undo(self) -> None:
        odd = "- the export\u2028needs\x85a header"
        self.put(KNOW, f"{HEAD}{odd}\n- drop the tables\n")
        first = self.raw(KNOW)
        ids = self.add("fact", "One runs at night")
        at = self.get(KNOW).split("\n").index(odd) + 1
        ids.append(
            self.wid(self.ok("forget", f"{KNOW}:{at}", "--was", "the export", "--evidence", QUOTE))
        )
        ids += self.add("fact", "Two runs at noon")  # no such character in the file by now
        for n in (1, 0, 2):
            self.ok("undo", ids[n])
            self.assertIn(odd.encode(), self.raw(KNOW))
        self.assertEqual(self.raw(KNOW), first)

    def test_a_row_of_an_older_log_changes_no_other_line_end(self) -> None:
        text = "- a\u2028b\n- one\n- two\n"
        rows = [
            {"id": f"w-{n}", "verb": "x", "hunks": [[at, [], [new]]], "after": ""}
            for n, (at, new) in enumerate(((2, "- one"), (3, "- two")))
        ]
        self.assertEqual(undoplan.plan(rows, 0, text), "- a\u2028b\n- two\n")

    def test_a_file_made_anew_names_the_write_that_made_it(self) -> None:
        self.put(KNOW, f"{HEAD}{FACTS[0]}\n")
        gone = self.wid(self.forget())
        (new,) = self.add("fact", "Two runs at noon")
        code, out = self.juno("undo", gone)
        self.assertEqual((code, f"`juno undo {new}` first" in out), (2, True), out)

    def test_a_fact_added_between_two_undos_stays(self) -> None:
        self.put(KNOW, HEAD + "\n".join(FACTS[:2]) + "\n")
        first, second = self.forget_all(KNOW, FACTS[:2])
        self.ok("undo", first)
        self.ok("knowledge", "add", "--topic", "app-batch", "--evidence", QUOTE, "A new fact here")
        self.ok("undo", second)
        text = self.get(KNOW)
        for part in (*FACTS[:2], "A new fact here", "triggers: [batch-run]"):
            self.assertEqual(text.count(part), 1, text)

    def test_an_earlier_edit_of_the_line_that_went_names_the_write_to_undo_first(self) -> None:
        self.put(KNOW, HEAD + "\n".join(FACTS[:2]) + "\n")
        was = ("--was", "The batch command", "--was", "The batch command")
        merged = "The batch command logs each item and stops at a refused one"
        out = self.ok("fix", "--merge", f"{KNOW}:10,11", *was, "--evidence", QUOTE, merged)
        gone = self.wid(self.forget())
        code, said = self.juno("undo", self.wid(out))
        self.assertEqual(code, 2)
        self.assertIn(f"`juno undo {gone}` first", said)
        self.ok("undo", gone)
        self.ok("undo", self.wid(out))
        self.assertEqual(self.get(KNOW), HEAD + "\n".join(FACTS[:2]) + "\n")

    def test_a_deletion_from_before_the_kept_head_is_undone_first(self) -> None:
        rows = [
            {"id": "w-1", "file": KNOW, "hunks": [[1, ["b"], []]], "after": "x"},
            {"id": "w-2", "file": KNOW, "hunks": [[0, ["a"], []]], "after": undoplan.EMPTY},
        ]
        with self.assertRaises(undoplan.Conflict) as caught:
            undoplan.plan(rows, 0, "")
        self.assertEqual(caught.exception.first, "w-2")

    def test_a_run_is_undone_newest_first(self) -> None:
        from juno.adapters import gate, ledgerio
        from juno.cmd import fix, forget

        self.put(KNOW, HEAD + "\n".join(FACTS) + "\n")
        before = self.raw(KNOW)
        seg = ledgerio.fold(self.cfg, self.sid)
        for text in (FACTS[1], FACTS[0], FACTS[2]):
            at = self.get(KNOW).splitlines().index(text) + 1
            rel, lines, index = fix.locate(self.cfg, f"{KNOW}:{at}", text[:20], forget=True)
            forget.move(self.cfg, seg, rel, lines, index, "repo app", {"run": "stale-1234"})
        self.assertFalse(os.path.exists(gate.vault_file(self.cfg, KNOW)))
        self.assertIn("3 of 3 writes reverted", self.ok("undo", "--run", "stale-1234"))
        self.assertEqual(self.raw(KNOW), before)
