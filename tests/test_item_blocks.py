"""Issues #117, #124: a write that takes a bullet takes all that belongs to it, so no "but never on
the replica" is left hanging on the bullet above, and undo gives every byte back."""

import random

from juno.adapters import forgotten, overflowio
from juno.core import itemblock, knowunits, overflow
from tests.test_overflow_subjects import REL, Base, fact, profile, words

QUOTE = "this is the first typed prompt"
KNOW = "knowledge/exports.md"
HEAD = "---\ntitle: Exports\ntriggers: [exporter]\n---\n\n# exports\n\n"
RUN = "- Run `migrate_all.py` before every release\n  but never on the replica"
PURGE = (
    "- Use `purge_all.py` like this:\n```yaml\n- name: purge_all.py\n# all of it\n- dry: true\n```"
)


def taken(text: str, first: str) -> str:
    lines = text.split("\n")
    start, end = itemblock.span(lines, lines.index(first))
    return "\n".join(lines[start:end])


class Span(Base):
    def test_a_bullet_goes_with_what_belongs_to_it(self) -> None:
        for block in (
            "- a",
            "- a\n  but not b",
            "- a\nbut not b",
            "- a\n  - b\n    c\n  - d",
            "- a\n\n  still a\n\n  ```sh\n  - x\n  ```",
            "- a:\n```\n# x\n\n- y\n```",
            "- a:\n\n```\n- y\n```",
            "* a\n  1. b",
        ):
            for after in ("- z", "\n- z", "\n## H", "## H", "\nz", "**H**", "\nLinks: [[x]] (y)",
                          "Links: [[x]] (y)", "Never:\n- z", "---", "\nH\n---\n- z"):  # fmt: skip
                with self.subTest(block=block, after=after):
                    text = f"- first\n{block}\n{after}"
                    self.assertEqual(taken(text, block.split("\n")[0]), block)

    def test_a_wrapped_sentence_goes_whole_and_other_lines_alone(self) -> None:
        self.assertEqual(taken("Never run it unless\nthe lock is off\n\nz", "Never run it unless"),
                         "Never run it unless\nthe lock is off")  # fmt: skip
        self.assertEqual(taken("Safe.\nBad ones:\n- z", "Safe."), "Safe.")
        for text, line in (
            ("| a |\n|---|\n| b |\n| c |", "| b |"),
            ("---\ntitle: a\nrepos: [b]\n---\n\nx", "title: a"),
            ("- a\n  not b\n  nor c", "  not b"),
            ("one\ntwo\nthree", "two"),
            ("Owner: a\nStatus: b\nPort: c", "Owner: a"),
            ("Only on Monday\nport: 90", "Only on Monday"),
            ("All is well.\nelse not", "All is well."),
            ("Links: [[x]] (y)\nz", "Links: [[x]] (y)"),
            ("```\na\nb\n```", "a"),
        ):
            self.assertEqual(taken(text, line), line)

    def test_random_files_keep_the_meaning_of_what_stays(self) -> None:
        rnd = random.Random(124)
        for _ in range(1500):
            lines: list[str] = []
            for n in range(rnd.randint(2, 14)):
                pad = "  " * rnd.randint(0, 2)
                kind = rnd.random()
                if kind < 0.5:
                    lines.append(f"{pad}- n{n}{rnd.choice(['', '', ':'])}")
                elif kind < 0.65:
                    lines.append(f"{pad}n{n} goes on")
                elif kind < 0.75:
                    lines += [f"{pad}```", f"- n{n}", f"{pad}```"]
                elif kind < 0.85:
                    lines += ["", rnd.choice([f"## n{n}", f"**n{n}**", f"n{n}:"])]
                else:
                    lines.append("")
            mask = knowunits.fences(lines)
            at = rnd.choice(range(len(lines)))
            if mask[at] or not lines[at].lstrip().startswith("- "):
                continue
            start, end = itemblock.span(lines, at)
            self.assertEqual(start, at)
            gone, left = lines[start:end], lines[:start] + lines[end:]
            self.assertEqual(sum("```" in x for x in gone) % 2, 0, lines)
            old, new = knowunits.read(lines, "x"), knowunits.read(left, "x")
            rows = {row: i for i, row in enumerate(i for i in range(len(lines))
                                                   if not start <= i < end)}  # fmt: skip
            for unit in old:
                if start <= unit.rows[0] < end or unit.kind != "bullet":
                    continue
                [same] = [u for u in new if u.rows[0] == rows[unit.rows[0]]]
                self.assertEqual(same.lines, unit.lines, lines)


class Forget(Base):
    def forget(self, text: str, line: int, was: str) -> str:
        self.put(KNOW, HEAD + text)
        return self.ok("forget", f"{KNOW}:{line + 7}", "--was", was, "--evidence", QUOTE)

    def test_forget_takes_the_item_prints_it_and_undo_restores_it(self) -> None:
        text = "- Backups run at night\n- The old exporter is safe\n  unless it is held\n- last\n"
        out = self.forget(text, 2, "The old exporter")
        self.assertIn("  - The old exporter is safe\n    unless it is held\n", out)
        self.assertEqual(self.get(KNOW), HEAD + "- Backups run at night\n- last\n")
        kept = self.get(forgotten.path_now())
        self.assertRegex(kept, r"- The old exporter is safe · forgotten .*\n  unless it is held\n")
        self.ok("undo", self.wid(out))
        self.assertEqual(self.get(KNOW), HEAD + text)
        self.assertNotIn("exporter", self.get(forgotten.path_now()))

    def test_the_last_item_takes_the_file_and_undo_brings_all_back(self) -> None:
        out = self.forget(
            "- The old exporter is safe\n  unless it is held\n", 1, "The old exporter"
        )
        self.assertFalse(self.get(KNOW))
        self.assertIn("  unless it is held", self.get(forgotten.path_now()))
        self.ok("undo", self.wid(out))
        self.assertEqual(self.get(KNOW), HEAD + "- The old exporter is safe\n  unless it is held\n")

    def test_merge_takes_the_lines_of_what_it_merges(self) -> None:
        text = "- The exporter one\n- between\n- The exporter two\n  except on Monday\n- last\n"
        self.put(KNOW, HEAD + text)
        out = self.ok("fix", "--merge", f"{KNOW}:8,10", "--was", "The exporter one", "--was",
                      "The exporter two", "--evidence", QUOTE, "The exporter, not Monday")  # fmt: skip
        self.assertEqual(self.get(KNOW), HEAD + "- The exporter, not Monday\n- between\n- last\n")
        self.assertIn("\n  except on Monday\n", self.get(forgotten.path_now()))
        self.ok("undo", self.wid(out))
        self.assertEqual(self.get(KNOW), HEAD + text)

    def wid(self, out: str) -> str:
        return out.split("(write ")[1].split(";")[0].split(")")[0]


class Move(Base):
    def test_the_overflow_move_takes_each_item_whole(self) -> None:
        self.put(REL, profile("- Sync the bucket weekly", RUN, PURGE))
        before = self.snapshot()
        item = self.plan()
        lines = [x for g in item["groups"] for x in g["lines"]]
        self.assertIn(RUN, lines)
        self.assertIn(PURGE, lines)
        self.assertIn("\n      but never on the replica", "\n".join(overflow.plan_lines(item)))
        code, out = self.accept(item)
        self.assertEqual(code, 0, out)
        left = self.get(REL)
        self.assertIn("## Gotchas\n- Sync the bucket weekly\n- ", left)
        for part in ("replica", "```", "purge_all"):
            self.assertNotIn(part, left)
        made = "".join(self.get(g["file"]) for g in item["groups"])
        self.assertIn(RUN + "\n", made)
        self.assertIn(PURGE + "\n", made)
        self.ok("undo", out.split("(write ")[1].split(";")[0])
        self.assertEqual(self.snapshot(), before)

    def test_an_item_under_a_heading_or_label_of_the_section_stays(self) -> None:
        for head in ("### Never", "**Never do this**", "Never do any of these:"):
            old = profile("- Use `alpha.py` for it", f"\n{head}\n- run `beta.py`\n\n### Others")
            self.put(REL, old)
            [item], _ = overflowio.plans(self.cfg, "weekly", 0)
            self.assertEqual([x for g in item["groups"] for x in g["lines"]], [
                "- Use `alpha.py` for it"])  # fmt: skip
            [why] = [k["reason"] for k in item["kept"] if "beta.py" in k["line"]]
            self.assertIn(f'under "{head}"', why)

    def test_a_repeat_is_one_with_all_its_lines(self) -> None:
        trig = "---\ntitle: Mine\nrepos: [demo]\ntriggers: [migrate_all.py]\n---\n\n# mine\n\n"
        self.put(REL, profile(RUN))
        self.put("knowledge/mine.md", trig + RUN.partition("\n")[0] + "\n")
        [item], _ = overflowio.plans(self.cfg, "weekly", 0)
        self.assertEqual(item["drops"], [])
        self.put("knowledge/mine.md", trig + RUN + "\n")
        [item], _ = overflowio.plans(self.cfg, "weekly", 0)
        self.assertEqual([d["line"] for d in item["drops"]], [RUN])
        self.accept(self.plan())
        self.assertRegex(
            self.get(forgotten.path_now()), r"release · repeated in .*\n  but never on"
        )

    def test_knowledge_move_takes_each_item_whole(self) -> None:
        text = f"# demo\n\n## Gotchas\n- first\n{RUN}\n{PURGE}\n- last\n"
        self.put(REL, text)
        out = self.ok("knowledge", "move", f"{REL}:5,7", "--topic", "ops", "--triggers",
                      "migrate_all.py", "--was", "migrate_all.py", "--was", "purge_all.py",
                      "--evidence", QUOTE)  # fmt: skip
        self.assertEqual(self.get(REL), "# demo\n\n## Gotchas\n- first\n- last\n")
        self.assertTrue(self.get("knowledge/demo-ops.md").endswith(f"\n\n{RUN}\n{PURGE}\n"))
        self.ok("undo", out.split("(write ")[1].split(";")[0].split(")")[0])
        self.assertEqual(self.get(REL), text)
        code, _ = self.juno("knowledge", "move", f"{REL}:9", "--topic", "ops", "--triggers",
                            "purge_all.py", "--was", "name: purge_all.py", "--evidence",
                            QUOTE)  # fmt: skip
        self.assertNotEqual(code, 0)

    def test_random_profiles_lose_nothing_and_undo_restores_them(self) -> None:
        names = ["run.py", "deploy.sh", "--dry-run", "MAX_ROWS", "number", "config.toml"]
        moves = 0
        for seed in range(25):
            rnd = random.Random(seed)
            items = []
            for n in range(rnd.randint(14, 30)):
                item = fact(f"{rnd.choice(names)} item{n}", f"{seed}-{n}", rnd.randint(3, 40))
                more = rnd.random()
                if more < 0.2:
                    item += f"\n  but item{n} not {words(str(n), 3)}"
                elif more < 0.3:
                    item += f"\n  - item{n} nested\n    and on"
                elif more < 0.4:
                    item += f"\n```sh\n- item{n} --force\n\n# item{n}\n```"
                items.append(item)
            self.put(REL, "# demo\n\n## Gotchas\n" + "\n".join(items) + "\n")
            before = self.snapshot()
            planned, _ = overflowio.plans(self.cfg, "weekly", 0)
            if not planned:
                continue
            code, out = self.accept(self.plan())
            self.assertEqual(code, 0, out)
            files = [v.decode() for k, v in self.snapshot().items() if k.endswith(".md")]
            for item in items:
                self.assertEqual(sum(f"{item}\n" in f for f in files), 1, (seed, item))
            self.ok("undo", out.split("(write ")[1].split(";")[0])
            self.assertEqual(self.snapshot(), before)
            moves += 1
        self.assertGreater(moves, 10)
