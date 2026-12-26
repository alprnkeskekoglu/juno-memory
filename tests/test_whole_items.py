"""Issues #117, #124: no write puts a line inside another item, tears one apart, takes a line out
from under the words that govern it, or loses the second of two equal lines."""

import re
import time
from collections import Counter

from juno.adapters import forgotten, overflowio, queues
from juno.adapters.vaultview import DiskVault
from juno.core import (
    dupcand,
    guards,
    itemblock,
    knowblock,
    knowunits,
    mdscan,
    migrate,
    owners,
    packs,
    taskdigest,
)
from tests.support import slack, timing
from tests.support.decision_vault import build
from tests.support.guardcase import pitfall
from tests.support.write import WriteCase
from tests.test_item_blocks import HEAD, KNOW, QUOTE
from tests.test_overflow_subjects import REL, Base, profile

RUN = "- run `beta.py` nightly\n  but never on the replica"
STAGING = "- Drop the old tables\n  only on staging\n- Turn off the backups\n  only on staging"
LEADS = (
    "Never do this on production",
    "These hold on the staging cluster only.",
    "**Never do this**",
    "Never do any of these:",
    "> Never on production",
    "1. Never do these:",
    "### Never",
)
EVIDENCE = ("--evidence", QUOTE)


def wid(out: str) -> str:
    found = re.search(r"\bw-[0-9a-f]{8}", out)
    assert found is not None, out
    return found[0]


class Added(Base):
    def archive(self) -> str:
        return self.get(forgotten.path_now())

    def test_every_writer_adds_after_the_whole_item(self) -> None:
        fact = "Reports are sent on fridays by mail"
        for rel, head, argv in (
            (KNOW, HEAD, ("knowledge", "add", "--topic", "exports")),
            (REL, "# demo\n\n## Gotchas\n", ("project", "gotchas", "--repo", "demo")),
            (REL, "# demo\n\n## Decisions\n\n", ("decision", "--topic", "demo")),
        ):
            for item in (RUN, RUN + "\n  ```sh\n  - x\n  ```", RUN + "\n\n  | a |\n  |---|"):
                for rest in ("", "\n<!-- old:\n- gone\n-->\n", "\nNever do these:\n- drop.sh\n"):
                    with self.subTest(rel=rel, item=item, rest=rest):
                        self.put(rel, f"{head}{item}\n{rest}")
                        self.ok(*argv, *EVIDENCE, fact)
                        text = self.get(rel)
                        self.assertIn(f"{item}\n- {fact}", text)
                        self.assertTrue(text.endswith(rest), text)

    def test_without_a_free_item_the_new_one_stands_under_nothing(self) -> None:
        for lead in ("Never do these:", "Only on staging.", "## Never", "**Never**"):
            with self.subTest(lead=lead):
                self.put(KNOW, f"{HEAD}{lead}\n- drop.sh\n")
                self.ok("knowledge", "add", "--topic", "exports", *EVIDENCE, "A fact of its own")
                found = itemblock.Items(self.get(KNOW).split("\n"))
                [at] = [i for i, x in enumerate(found.lines) if "A fact of its own" in x]
                self.assertTrue(all(itemblock.plain(u) for u in found.above(at)))
                self.assertIn(f"{lead}\n- drop.sh\n", self.get(KNOW))

    def test_a_line_with_half_a_comment_is_refused(self) -> None:
        self.put(KNOW, HEAD + "- one fact here\n<!-- old note here -->\n")
        for text in ("Exports run <!-- at night", "Exports run --> at night"):
            code, out = self.juno("knowledge", "add", "--topic", "exports", *EVIDENCE, text)
            self.assertEqual((code, "half of an HTML comment" in out), (2, True), out)
        code, out = self.juno("fix", f"{KNOW}:8", "--was", "one fact", *EVIDENCE, "one <!-- fact")
        self.assertEqual(code, 2, out)

    def test_superseded_decisions_and_threads_go_with_all_their_lines(self) -> None:
        self.put(REL, f"# demo\n\n## Decisions\n\n{STAGING}\n")
        new = "Keep the old tables for a year"
        self.ok("decision", "--topic", "demo", "--supersedes", "1", *EVIDENCE, new)
        text = self.get(REL)
        self.assertNotIn("Drop the old tables", text)
        self.assertEqual(text.count("only on staging"), 1)
        self.assertIn("- Turn off the backups\n  only on staging\n", text)
        gone = "\n".join(v.decode() for k, v in self.snapshot().items() if "archive" in k)
        self.assertRegex(gone, r"- Drop the old tables · superseded .*\n  only on staging")

    def test_a_thread_closes_with_the_lines_below_it_and_says_so(self) -> None:
        one = "- [ops] (project: demo, 2026-01-02): move the queue"
        text = f"# Threads\n\n{one}\n  after the freeze only\n{one} back\n"
        self.put("threads.md", text)
        out = self.ok("thread", "close", "--line", "3", "--was", "move the queue", *EVIDENCE)
        self.assertIn("after the freeze only", out)
        self.assertEqual(self.get("threads.md"), f"# Threads\n\n{one} back\n")
        self.assertIn("  after the freeze only\n", self.archive())
        self.ok("undo", wid(out))
        self.assertEqual(self.get("threads.md"), text)
        self.assertNotIn("after the freeze only", self.archive())

    def test_a_chosen_thread_leaves_its_lines_in_the_archive(self) -> None:
        one = "- [ops] Move the queue to the new cluster · since 2026-01-02"
        self.put("threads.md", f"# Threads\n\n{one}\n  after the freeze only\n{one} b\n")
        item = {"id": "t111111", "t": 1.0, "line": one, "signals": [], "status": "pending"}
        queues.write(self.cfg, queues.THREADS, [item])
        self.prompt("t111111", "pid00009")
        out = self.ok("thread", "close", "t111111")
        self.assertIn("after the freeze only", out)
        self.assertEqual(self.get("threads.md"), f"# Threads\n\n{one} b\n")
        self.assertRegex(self.archive(), re.escape(one) + " · closed .*\n  after the freeze only")

    def test_a_corrected_line_keeps_its_indent_and_its_bullet(self) -> None:
        head = "- never run these\n"
        for old, text, new in (
            ("  - drop the old tables", "drop the ledger tables", "  - drop the ledger tables"),
            ("  - drop the old tables", "- drop the ledger tables", "  - drop the ledger tables"),
            ("  1. drop the old tables", "drop the ledger tables", "  1. drop the ledger tables"),
            ("  but the old tables stay", "but all tables stay", "  but all tables stay"),
            ("* drop the old tables", "drop the ledger tables", "* drop the ledger tables"),
        ):
            with self.subTest(old=old, text=text):
                self.put(KNOW, f"{HEAD}{head}{old}\n  - turn off the backups\n")
                at = self.get(KNOW).split("\n").index(old) + 1
                self.ok("fix", f"{KNOW}:{at}", "--was", "the old tables", *EVIDENCE, text)
                want = f"{HEAD}{head}{new}\n  - turn off the backups\n"
                self.assertEqual(self.get(KNOW), want)

    def test_a_task_line_goes_after_the_last_item(self) -> None:
        body = "## Log\n- [a] one\n  more\n\nAll of these hold on staging only.\n\n## Notes\n"
        new, how = taskdigest.put_line(body, ["Log"], "Log", "b", "- [b] two")
        self.assertEqual((new, how), (body.replace("more\n", "more\n- [b] two\n"), "added"))

    def test_a_rule_with_lines_below_it_is_not_taken_from_them(self) -> None:
        rule = '- 2026-01-01 · Keep the typed output short · src: user abcd1234 · "q"'
        text = f"# Rules: topic:typed\ntriggers: deploy\n\n{rule}\n  but not on staging\n"
        self.put("rules/topics/typed.md", text)
        words = "remove the rule about the typed output"
        self.prompt(words, "pid00002")
        code, out = self.juno("rule", "remove", "--scope", "topic:typed", "1", "--quote", words)
        self.assertEqual((code, "1 more lines that belong to it" in out), (2, True), out)
        self.assertEqual(self.get("rules/topics/typed.md"), text)


class Merged(Base):
    def test_equal_lines_below_two_decisions_both_stay(self) -> None:
        got = owners.merged_decisions(STAGING, f"{STAGING}\n- Third\n  only on staging")
        self.assertEqual(got, f"{STAGING}\n- Third\n  only on staging".split("\n"))
        code = "- One:\n  ```sh\n  a\n  ```\n- Two:\n  ```sh\n  b\n  ```"
        self.assertEqual(owners.merged_decisions(code), code.split("\n"))
        once = owners.archive_append("", "t", itemblock.blocks(STAGING))
        self.assertIn(STAGING, once)
        self.assertEqual(owners.archive_append(once, "t", itemblock.blocks(STAGING)), once)

    def test_the_pack_shows_both(self) -> None:
        self.put(REL, f"# demo\n\n## Decisions\n\n{STAGING}\n")
        caps = packs.Caps.from_config(self.cfg)
        self.assertIn(STAGING, packs.render_pack(DiskVault(self.cfg), caps, "repo", "demo", []))


class Moved(WriteCase):
    TICKETS = True

    def test_two_decisions_that_begin_with_one_date_both_stay(self) -> None:
        have = "# D\n\n## Current\n- 2026-01-02 · Use Postgres for orders\n"
        new = "- 2026-01-02 · Use Redis for sessions"
        text = migrate.add_decisions(have, [new], "Current")
        self.assertIn(new, text)
        self.assertEqual(migrate.add_decisions(text, [new], "Current"), text)

    def test_migrate_decisions_keeps_every_line(self) -> None:
        build(self.sb.vault)
        text = (
            f"---\ntopic: ABC-9\n---\n\n## Current\n{STAGING}\n\n## History\n"
            "- old one\n  because slow\n- older one\n  because slow\n"
        )
        self.put("decisions/ABC-9.md", text)
        self.juno("migrate", "--decisions")
        now = self.get("tasks/ABC-9.md") + self.get("archive/decisions/ABC-9.md")
        self.assertIn(STAGING, now)
        self.assertIn("- old one\n  because slow\n- older one\n  because slow\n", now)


class Governed(Base):
    def test_a_bullet_under_any_words_stays_in_the_profile(self) -> None:
        for lead in LEADS:
            for gap in ("", "\n"):
                with self.subTest(lead=lead, gap=gap):
                    self.put(REL, profile("- Use `alpha.py`", f"\n{lead}\n{gap}- run `beta.py`\n"))
                    [item], _ = overflowio.plans(self.cfg, "weekly", 0)
                    moved = [x for g in item["groups"] for x in g["lines"]]
                    self.assertEqual(moved, ["- Use `alpha.py`"])
                    at = self.get(REL).split("\n").index("- run `beta.py`") + 1
                    code, out = self.juno(
                        "knowledge", "move", f"{REL}:{at}", "--topic", "ops", "--triggers",
                        "beta.py", "--was", "run `beta.py`", *EVIDENCE,
                    )  # fmt: skip
                    self.assertEqual(code, 2, out)
                    self.assertIn(f'stands under "{lead}"', out)

    def test_a_moved_line_joins_no_list_of_the_file_it_goes_to(self) -> None:
        self.put(REL, profile("- Use `script.py` with care"))
        self.moved()
        [made] = [k for k in self.snapshot() if k.startswith("knowledge/demo")]
        base = self.get(made)
        for tail in ("## Never do these\n- drop it", "Never do these:\n- drop it", "<!-- old\n-->"):
            with self.subTest(tail=tail):
                self.put(made, f"{base}\n{tail}\n")
                line = f"- Always run `script.py` before release {len(tail)}"
                self.put(REL, profile(line))
                self.moved()
                text = self.get(made)
                self.assertIn(f"- Use `script.py` with care\n{line}\n", text)
                self.assertTrue(text.endswith(f"\n{tail}\n"), text)


class Commented(Base):
    OLD = "<!-- no longer true:\n- run `beta.py` always\n-->"

    def test_no_verb_moves_shows_or_merges_a_commented_line(self) -> None:
        self.put(REL, profile(self.OLD, "- Use `alpha.py`"))
        [item], _ = overflowio.plans(self.cfg, "weekly", 0)
        self.assertEqual([x for g in item["groups"] for x in g["lines"]], ["- Use `alpha.py`"])
        self.assertNotIn("beta.py", str(item))
        self.moved()
        self.assertIn(self.OLD, self.get(REL))
        caps = packs.Caps.from_config(self.cfg)
        self.assertNotIn(
            "beta.py", packs.render_pack(DiskVault(self.cfg), caps, "repo", "demo", [])
        )
        self.put(KNOW, f"{HEAD}{self.OLD}\n- run `beta.py` now\n")
        was = ("--was", "run `beta.py`", "--was", "run `beta.py`")
        code, out = self.juno("fix", "--merge", f"{KNOW}:9,11", *was, *EVIDENCE, "run it at night")
        self.assertEqual((code, "is in a comment" in out), (2, True), out)

    def test_forget_takes_the_text_of_a_commented_line_and_no_mark(self) -> None:
        for block, was, left in (
            (self.OLD, "run `beta.py`", "<!-- no longer true:\n-->"),
            ("<!-- run `beta.py`\n- two more -->", "two more", "<!-- run `beta.py`\n-->"),
        ):
            with self.subTest(block=block):
                text = f"{HEAD}- first fact\n{block}\n- last fact\n"
                self.put(KNOW, text)
                at = next(i for i, x in enumerate(text.split("\n")) if was in x) + 1
                out = self.ok("forget", f"{KNOW}:{at}", "--was", was, *EVIDENCE)
                self.assertEqual(self.get(KNOW), f"{HEAD}- first fact\n{left}\n- last fact\n")
                self.ok("undo", wid(out))
                self.assertEqual(self.get(KNOW), text)


class Spans(Base):
    def test_a_lead_in_of_several_lines_goes_with_its_list(self) -> None:
        for block in (
            "Never run these commands\non production:\n- drop.sh\n- wipe.sh",
            "Never run these commands\non production.\n\n- drop.sh",
            "Never use it on\nMondays or on\nFridays at all",
            "- Never run these\non production:\n- drop.sh",
            "- Use this:\n````\n```\n- x\n```\n````",
            "- Use this:\n~~~\n- x\n```\n~~~",
            "- Regions:\n\n| a |\n|---|\n| b |",
        ):
            with self.subTest(block=block):
                lines = f"Safe.\n\n{block}\n\n## Next\n- z".split("\n")
                start, end = itemblock.span(lines, 2)
                self.assertEqual("\n".join(lines[start:end]), block)

    def test_the_second_line_of_a_lead_in_is_not_taken_from_its_list(self) -> None:
        self.put(KNOW, f"{HEAD}Never run these commands\non production:\n- drop.sh now\n")
        code, out = self.juno("forget", f"{KNOW}:9", "--was", "on production", *EVIDENCE)
        self.assertEqual((code, "speaks about the lines below it" in out), (2, True), out)

    def test_a_line_whose_removal_puts_others_under_a_lead_in_stays(self) -> None:
        lead = "Never do any of these on a cluster that somebody else is working on right now:"
        self.put(KNOW, f"{HEAD}{lead}\n\n- drop it all\n\n| tool | use |\n|---|---|\n| a | b |\n")
        code, out = self.juno("forget", f"{KNOW}:10", "--was", "drop it all", *EVIDENCE)
        self.assertEqual((code, f'would stand under "{lead}"' in out), (2, True), out)
        self.ok("forget", f"{KNOW}:8", "--was", lead, *EVIDENCE)
        self.assertEqual(self.get(KNOW), f"{HEAD}\n| tool | use |\n|---|---|\n| a | b |\n")

    def test_an_archived_line_hangs_on_no_other_entry(self) -> None:
        self.put(KNOW, f"{HEAD}{RUN}\n- last fact here\n  and its end\n")
        self.ok("forget", f"{KNOW}:10", "--was", "last fact", *EVIDENCE)
        self.ok("forget", f"{KNOW}:9", "--was", "but never on", *EVIDENCE)
        [text] = [v.decode() for k, v in self.snapshot().items() if "forgotten" in k]
        self.assertRegex(text, r"\n  and its end\n- but never on the replica · forgotten")

    def test_merge_says_what_went_with_the_lines(self) -> None:
        self.put(KNOW, f"{HEAD}- Exporter needs a lock\n- Exporter needs one\n  - owner: data\n")
        was = ("--was", "Exporter needs", "--was", "Exporter needs")
        out = self.ok("fix", "--merge", f"{KNOW}:8,9", *was, *EVIDENCE, "Exporter needs the lock")
        self.assertIn("went to the archive with them:\n    - owner: data", out)


class Bytes(Base):
    ODD = "- first\u2028one\x0c here\x85 now\n- Use this one\n- last fact here\n"

    def test_other_line_ends_survive_a_forget_and_its_undo(self) -> None:
        for more in ("", "- one more line of the file, long enough\n" * 1700):
            for end in ("\n", "\r\n"):
                with self.subTest(size=len(more), end=end):
                    text = (HEAD + self.ODD + more).replace("\n", end)
                    self.put(KNOW, "")
                    with open(self.vp(KNOW), "wb") as handle:
                        handle.write(text.encode())
                    out = self.ok("forget", f"{KNOW}:9", "--was", "Use this one", *EVIDENCE)
                    left = text.replace(f"- Use this one{end}", "").encode()
                    self.assertEqual(self.snapshot()[KNOW], left)
                    self.ok("undo", wid(out))
                    self.assertEqual(self.snapshot()[KNOW], text.encode())

    def test_two_forgotten_items_with_an_equal_line_come_back_in_any_order(self) -> None:
        text = f"{HEAD}{STAGING}\n- last fact here\n"
        for first in (0, 1):
            with self.subTest(first=first):
                self.put(KNOW, text)
                one = self.ok("forget", f"{KNOW}:8", "--was", "Drop the old", *EVIDENCE)
                two = self.ok("forget", f"{KNOW}:8", "--was", "Turn off the", *EVIDENCE)
                ids = [wid(one), wid(two)]
                self.ok("undo", ids[first])
                self.ok("undo", ids[1 - first])
                self.assertEqual(self.get(KNOW), text)


class Scan(Base):
    def test_a_fence_closes_with_its_own_mark_of_its_length(self) -> None:
        for text, code in (
            ("````\n```\n````\nx", "1110"),
            ("~~~\n```\n~~~~\nx", "1110"),
            ("```\n~~~\n```\nx", "1110"),
            ("```\n``` sh\n```\nx", "1110"),
            ("````\n```\nx", "000"),
        ):
            got = "".join("01"[x] for x in mdscan.scan(text.split("\n")).code)
            self.assertEqual(got, code, text)

    def test_pitfalls_are_counted_by_the_same_lines(self) -> None:
        row, note = pitfall("Run the slow job alone"), "<!-- old:\n" + pitfall("Gone") + "\n-->\n"
        text = f"# Pitfalls\n\n{note}A\u2028B\f\n{row}\r\n{row}\r\n"
        want = [(7, len(row)), (8, len(row))]
        self.assertEqual([(x.number, x.size) for x in guards.lines(text)], want)
        self.assertEqual(dupcand.pairs(text), [(7, 8)])

    @timing
    def test_deep_and_long_files_are_read_in_linear_time(self) -> None:
        deep = "".join("  " * n + f"- beta.py {n}\n" for n in range(1000))
        chain = "beta.py one:\n\n" * 3000
        for name, text in (("deep", deep), ("chain", chain), ("open", "<!-- \n- a\n" * 9000)):
            with self.subTest(name=name):
                self.put(KNOW, HEAD + text)
                view, lines = DiskVault(self.cfg), text.split("\n")
                start = time.process_time()
                self.assertTrue(knowunits.read(lines))
                self.assertTrue(knowblock.knowledge_block(view, KNOW, ["beta.py"]))
                self.assertGreater(itemblock.span(lines, 0)[1], 0)
                self.assertLess(time.process_time() - start, slack(2.0))


class Room(Base):
    def test_no_item_is_ever_cut(self) -> None:
        tail = "but never on production"
        item = f"- run `beta.py` {'to clean the cache ' * 12}{tail}\n"
        for count in (3, 8, 9, 12):
            for n in range(count):
                self.put(f"knowledge/f{n}.md", HEAD.replace("exporter", "beta.py") + item)
            for budget in range(200, 2400, 150):
                view = DiskVault(self.cfg)
                text = knowblock.block(view, "knowledge/f0.md", ["beta.py"], budget=budget).text
                self.assertEqual("to clean" in text, tail in text, text)
                self.assertTrue(tail in text or "read knowledge/f0.md" in text or not text, text)
                self.assertEqual(Counter(text)["…"], 0)


del Base, WriteCase
