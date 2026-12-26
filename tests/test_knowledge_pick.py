"""#117: what a matched knowledge file shows of itself never says the opposite of the file."""

import itertools
import random
import re
import time
import unittest

from juno import config
from juno.adapters.vaultview import DiskVault
from juno.core import knowblock, knowunits, linekey, topics
from tests.support import slack, timing
from tests.support.hooks import HookCase
from tests.test_overflow_subjects import fact, knowledge

REL = "knowledge/x.md"
NAMES = "deploy.sh, --force-push"
HEAD = "---\ntitle: Deploy notes\nsources: [x]\ntriggers: [" + NAMES + "]\n---\n\n# deploy\n\n"
FILLER = "".join(f"- Filler fact number {n} about something else\n" for n in range(6))


class Picks(HookCase):
    def block(self, body: str, *found: str, **over: object) -> str:
        self.write(REL, HEAD + body)
        view = DiskVault(config.load(dict(self.env)))
        budget = over.pop("budget", knowblock.KNOWLEDGE_CHARS)
        assert isinstance(budget, int)
        marks = over.pop("marks", None)
        assert marks is None or isinstance(marks, dict)
        return topics.knowledge_block(view, REL, found or ("deploy.sh",), marks, budget=budget)

    def shows(self, body: str, want: list[str], *found: str) -> None:
        lines = self.block(body, *found).splitlines()[1:]
        self.assertEqual([x for x in lines if not x.startswith("(")], want)

    def test_a_wrapped_sentence_is_shown_whole(self) -> None:
        said = "- Never run it by hand unless the\n  `--force-push` flag is on, because\n  it deletes tags."
        self.shows(FILLER + said + "\n", said.splitlines(), "--force-push")

    def test_a_paragraph_comes_with_the_code_it_introduces(self) -> None:
        for gap in ("", "\n"):
            body = f"{FILLER}\nWrong way, never do this:\n{gap}```sh\ndeploy.sh --now\n```\n\nRight way: ask.\n"
            self.shows(body, ["Wrong way, never do this:", "    deploy.sh --now"])

    def test_what_follows_the_code_belongs_to_it(self) -> None:
        body = FILLER + "\n```\ndeploy.sh --now\n```\nis what broke production.\n"
        self.assertIn("is what broke production.", self.block(body))

    def test_a_nested_bullet_comes_with_its_parents_and_without_its_siblings(self) -> None:
        body = FILLER + (
            "- Forbidden:\n  - on Fridays:\n    - `deploy.sh` bare\n    - other\n- Allowed: ask\n"
        )
        self.shows(body, ["- Forbidden:", "  - on Fridays:", "    - `deploy.sh` bare"])

    def test_a_bullet_brings_what_is_nested_in_it(self) -> None:
        body = (
            FILLER
            + "- `deploy.sh` is safe only when\n  - the queue is empty\n\n  and nobody works\n"
        )
        want = [
            "- `deploy.sh` is safe only when",
            "  - the queue is empty",
            "  and nobody works",
        ]
        self.shows(body, want)

    def test_a_list_item_comes_with_the_sentence_and_the_heading_above_it(self) -> None:
        for gap in ("", "\n"):
            body = f"{FILLER}\n## Outages\n\nNone of these work\n{gap}- `deploy.sh`\n- by hand\n"
            self.shows(body, ["## Outages", "None of these work", "- `deploy.sh`"])

    def test_a_heading_speaks_for_the_lines_below_it(self) -> None:
        body = FILLER + "\n## deploy.sh\n- takes 5 minutes\n- needs a tunnel\n\n## Other\n- no\n"
        self.shows(body, ["## deploy.sh", "- takes 5 minutes", "- needs a tunnel"])

    def test_the_warning_or_intro_at_the_top_is_always_shown(self) -> None:
        hit = "- The deploy.sh log is in /tmp\n"
        for top in (
            "- STOP: production needs the owner's approval first",
            "- **Asla** cuma günü deploy etme",
            "- UYARI: önce sor",
            "- Don't trust this file for staging",
            "Only for the old cluster.",
        ):
            with self.subTest(top=top):
                gap = "" if top.startswith("-") else "\n"
                self.shows(f"{top}\n{gap}{FILLER}{hit}", [top, knowblock.GAP, hit.strip()])
        self.shows("- Plain first fact\n" + FILLER + hit, [hit.strip()])

    def test_a_long_top_line_is_cut_at_its_end_and_leaves_room(self) -> None:
        top = "- Never " + "word " * 200
        text = self.block(f"{top}\n{FILLER}- The deploy.sh log is in /tmp\n")
        self.assertIn("\n- Never word", text)
        self.assertIn(knowblock.CUT, text)
        self.assertIn("The deploy.sh log is in /tmp", text)

    def test_a_label_stands_over_what_follows_it_as_a_heading_does(self) -> None:
        for one, two in (
            ("**Allowed regions**", "**Forbidden regions**"),
            ("__Allowed regions__", "__Forbidden regions__:"),
            ("Allowed regions", "Forbidden regions"),
            ("Serbest bölgeler", "Yasak bölgeler"),
            ("###### Allowed regions", "###### Forbidden regions"),
            ("# Allowed regions", "# Forbidden regions"),
            ("Allowed regions\n---", "Forbidden regions\n---"),
        ):
            for old, new in (
                ("| place |\n|---|\n| us-east |", "| place |\n|---|\n| deploy.sh |"),
                ("- us-east", "- deploy.sh"),
                ("The us-east one, for all jobs.", "The deploy.sh one, for all jobs."),
                ("Text.\n\n- us-east", "Text.\n\n- one\n- deploy.sh"),
            ):
                with self.subTest(two=two, new=new):
                    body = f"{FILLER}\n{one}\n\n{old}\n\n{two}\n\n{new}\n"
                    said = self.block(body).splitlines()[1:]
                    self.assertEqual(said[0], two.partition("\n")[0])
                    self.assertNotIn("us-east", "\n".join(said))

    def test_a_title_that_says_more_than_the_file_name_is_a_heading(self) -> None:
        said = self.block("- deploy.sh\n")
        self.assertNotIn("\n# ", said)
        self.write(REL, HEAD.replace("# deploy", "# Never deploy") + "- deploy.sh\n")
        view = DiskVault(config.load(dict(self.env)))
        self.assertIn("\n# Never deploy\n- deploy.sh", topics.knowledge_block(view, REL, ["x"]))

    def test_a_bold_sentence_is_a_paragraph(self) -> None:
        top = "**Never deploy on Friday.**"
        self.shows(f"{top}\n\n{FILLER}- deploy.sh\n", [top, knowblock.GAP, "- deploy.sh"])
        self.shows(FILLER + "\n**deploy.sh is gone.**\n", ["**deploy.sh is gone.**"])
        self.shows(FILLER + "- one\n  **deploy.sh**\n", ["- one", "  **deploy.sh**"])

    def test_a_gap_between_shown_lines_is_marked(self) -> None:
        body = f"{FILLER}- deploy.sh a\n- deploy.sh b\n{FILLER}## Head\n{FILLER}- deploy.sh c\n"
        gap = knowblock.GAP
        want = ["- deploy.sh a", "- deploy.sh b", gap, "## Head", gap, "- deploy.sh c"]
        self.shows(body, want)

    def test_a_parent_is_shown_to_its_end_or_the_line_is_left_out(self) -> None:
        said = "The commands below look harmless " + "word " * 80 + "and must never be used"
        for body in (f"- {said}:\n  - `deploy.sh`\n", f"{said}.\n\n- `deploy.sh`\n"):
            body = f"{FILLER}\n## Commands\n\n{body}"
            text = self.block(body)
            self.assertRegex(text, r"must never be used[.:]\n *- `deploy.sh`")
            for budget in (240, 400):
                small = self.block(body, budget=budget)
                self.assertNotIn("`deploy.sh`", small)
                self.assertIn(REL, small)
                self.assertLessEqual(len(small), budget)

    def test_nothing_is_shown_under_a_line_that_is_cut(self) -> None:
        said = "- The deploy.sh commands " + "word " * 140 + "must never be used:"
        body = f"{FILLER}{said}\n  - first child\n  - second child\n"
        for budget in (400, 700, 900, 2400):
            text = self.block(body, budget=budget)
            self.assertIn("- The deploy.sh commands", text)
            if "child" in text:
                self.assertIn("must never be used:\n  - first child", text)
            else:
                self.assertIn(knowblock.CUT, text)
        self.assertIn("second child", text)

    def test_a_bold_line_or_a_warning_heading_at_the_top_speaks_for_the_file(self) -> None:
        for top in (
            "**Do not trust this file for staging**",
            "**Only for the old cluster**",
            "## STOP: ask the owner first",
        ):
            for rest in ("## A\n", ""):
                body = f"{top}\n\n{rest}{FILLER}\n## B\n- deploy.sh\n"
                self.shows(body, [top, knowblock.GAP, "## B", "- deploy.sh"])

    def test_a_long_table_shows_its_head_and_the_row_that_matches(self) -> None:
        rows = [f"| svc-{n:02d} | {'x' * 20} | office |" for n in range(60)]
        rows[41] = "| deploy.sh | 9000 | office |"
        head = ["| service | port | NOT allowed from |", "|---|---|---|"]
        self.shows(
            "\n".join([FILLER, "Ports", "", *head, *rows]),
            ["Ports", *head, knowblock.GAP, rows[41]],
        )

    def test_a_block_with_no_room_is_cut_at_its_end_with_a_mark(self) -> None:
        body = "- Never call deploy.sh " + "word " * 300 + "\n"
        text = self.block(body, budget=300)
        self.assertLessEqual(len(text), 300)
        self.assertIn("- Never call deploy.sh word", text)
        self.assertIn(knowblock.CUT, text)
        self.assertIn(REL, text.splitlines()[-1])
        many = "- deploy.sh needs all of\n" + "".join(
            f"  - step {n:03d} done\n" for n in range(200)
        )
        text = self.block(many)
        self.assertLessEqual(len(text), knowblock.KNOWLEDGE_CHARS)
        self.assertIn("- deploy.sh needs all of\n  - step 000", text)
        self.assertTrue(text.splitlines()[-2].endswith(knowblock.CUT), text[-200:])

    def test_a_comment_is_neither_matched_nor_shown_and_code_with_one_is(self) -> None:
        text = self.block("- a fact\n<!-- deploy.sh: a private\nremark -->\n- b fact\n- c fact\n")
        self.assertNotIn("remark", text)
        self.assertIn("- a fact\n- b fact\n", text)
        self.assertIn("<!-- x -->", self.block("```\ndeploy.sh <!-- x -->\n```\n"))

    def test_a_fence_never_closed_hides_nothing(self) -> None:
        self.shows("- one\n```\n- two\n- The deploy.sh log\n", ["- The deploy.sh log"])

    def test_a_cut_line_keeps_its_doubtful_mark(self) -> None:
        line = "- deploy.sh " + "word " * 300
        mark = linekey.suffix("w-1234abcd")
        text = self.block(line + "\n", marks={linekey.key(line.strip()): mark}, budget=400)
        self.assertRegex(text, linekey.SHOWN_RE)
        self.assertLessEqual(len(text), 400)

    def test_the_block_names_the_vault_lines_it_shows(self) -> None:
        body = FILLER + "- Never run the\n  deploy.sh tool\n\n```\ndeploy.sh --now\n```\n"
        self.block(body)
        view = DiskVault(config.load(dict(self.env)))
        want = ["- Never run the", "deploy.sh tool", "deploy.sh --now"]
        self.assertEqual(
            knowblock.block(view, REL, ["deploy.sh"]).lines, [linekey.key(x) for x in want]
        )

    def test_every_shown_line_stands_under_what_it_hangs_on(self) -> None:
        rnd, checked, gaps = random.Random(117), 0, 0
        name = re.compile(r"n\d{3}")
        for _ in range(300):
            body = []
            for n in range(rnd.randint(1, 25)):
                kind, pad = rnd.random(), "  " * rnd.randint(0, 3)
                if rnd.random() < 0.3:
                    body.append("")
                said = f"n{n:03d} " + rnd.choice(["deploy.sh", "x", "y" * rnd.randint(1, 300)])
                if kind < 0.6:
                    body.append(f"{pad}- {said}")
                elif kind < 0.7:
                    body.append(rnd.choice(["## {}", "# {}", "**{}**", "### {}"]).format(said))
                elif kind < 0.75:
                    body.append(f"| {said} |")
                elif kind < 0.9:
                    body.append(pad + said + rnd.choice(["", ":"]))
                else:
                    body.append("")
            budget = rnd.choice([240, 500, 2400])
            shown = "\n".join(knowblock.picked(body, ["deploy.sh"], REL, budget, None)[0])
            self.assertLessEqual(len(shown), budget, body)
            seen, units = name.findall(shown), knowunits.read(body)
            self.assertEqual(seen, sorted(seen))
            here = [i for i, u in enumerate(units) if name.findall(u.lines[0])[0] in seen]
            for i in here:
                if units[i].parent >= 0:
                    checked += 1
                    whole = "\n".join(x.strip() for x in units[units[i].parent].lines)
                    self.assertIn(whole, "\n".join(map(str.strip, shown.splitlines())), body)
            for one, two in itertools.pairwise(here):
                one_name, two_name = (name.findall(units[i].lines[0])[0] for i in (one, two))
                between = shown.partition(one_name)[2].partition(two_name)[0]
                gap = f"\n{knowblock.GAP}\n" in between
                self.assertEqual(gap, two > one + 1, (shown, body))
                gaps += gap
        self.assertGreater(checked, 300)
        self.assertGreater(gaps, 100)


class Together(HookCase):
    def bash(self, tid: str) -> str:
        payload = self.payload(
            "PreToolUse", tool_name="Bash", tool_input={"command": "deploy.sh now"}, tool_use_id=tid
        )
        return self.context(self.hook("pre_tool_use", payload))

    def files(self, count: int, lines: int) -> None:
        for n in range(count):
            body = "".join(f"- Fact {n}-{i} on deploy.sh {'word ' * 30}\n" for i in range(lines))
            self.write(f"knowledge/f{n}.md", HEAD + body)

    def test_the_files_of_one_call_share_the_room(self) -> None:
        self.files(3, 20)
        text = self.bash("t1")
        self.assertLessEqual(len(self.blocks(text)), knowblock.KNOWLEDGE_CHARS)
        for n in range(3):
            self.assertIn(f"- Fact {n}-0 on", text)
        self.assertEqual(self.bash("t2").count("[Knowledge"), 0)

    def test_a_short_file_leaves_its_share_to_the_next(self) -> None:
        self.files(2, 20)
        alone = self.bash("t1")
        self.write("knowledge/a0.md", HEAD + "- deploy.sh is short\n")
        self.write(
            "knowledge/a1.md", HEAD + "".join(f"- N{i} deploy.sh {'w ' * 80}\n" for i in range(30))
        )
        text = self.bash("t2")  # f0 and f1 were shown: they take no share
        self.assertIn("deploy.sh is short", text)
        self.assertGreater(len(text), len(alone) * 0.8)

    def blocks(self, text: str) -> str:
        return text[text.index("[Knowledge") :]

    def test_the_files_without_room_are_named_and_come_with_the_next_call(self) -> None:
        self.files(40, 3)
        self.write("knowledge/f7.md", HEAD.replace("---\n\n", "visibility: private\n---\n\n", 1))
        left = {f"f{n}.md" for n in range(40)} - {"f7.md"}
        for turn in range(3):
            text = self.blocks(self.bash(f"t{turn}"))
            self.assertLessEqual(len(text), knowblock.KNOWLEDGE_CHARS)
            shown = set(re.findall(r"^\[Knowledge · knowledge/(f\d+\.md)\]", text, re.M))
            self.assertGreaterEqual(len(shown), 7)
            self.assertLessEqual(shown, left)
            self.assertEqual(text.count("- Fact"), len(shown))
            left -= shown
            [line] = [x for x in text.splitlines() if x.startswith("[Knowledge] ")]
            self.assertIn(f"{len(left)} more matching files not shown: knowledge/f", line)
            self.assertRegex(line, rf"\(and {len(left) - line.count('.md')} more\)$")
            self.assertNotIn("f7.md", text)

    def test_a_few_files_all_show_something(self) -> None:
        self.files(8, 3)
        text = self.bash("t1")
        for n in range(8):
            self.assertIn(f"- Fact {n}-0 on", text)
        self.assertNotIn("not shown", text)


class Comments(unittest.TestCase):
    def said(self, body: str) -> list[str]:
        return [x for x in knowunits.without_comments(body.splitlines()) if x]

    def test_comments_go_and_fenced_ones_stay(self) -> None:
        body = "a <!-- x\ny --> b\n```\n<!-- code -->\n<!-- open\n```\nc <!-- z --> d <!-- never closed\ne"
        want = [
            "a ",
            " b",
            "```",
            "<!-- code -->",
            "<!-- open",
            "```",
            "c  d <!-- never closed",
            "e",
        ]
        self.assertEqual(self.said(body), want)
        self.assertEqual(len(knowunits.without_comments(body.splitlines())), body.count("\n") + 1)

    @timing
    def test_a_file_full_of_comments_is_read_in_time(self) -> None:
        for name, line in {
            "closed": "- {0} <!--{0}-->",
            "open": "<!-- run-big {0}",
            "fenced": "```\n<!-- run-big {0}\n```",
        }.items():
            lines = "\n".join(line.format(n) for n in range(12000)).splitlines()
            start = time.process_time()
            knowunits.without_comments(lines)
            self.assertLess(time.process_time() - start, slack(0.5), name)


class Injection(HookCase):
    REL = "knowledge/demo-script-py.md"

    def file(self, *lines: str, extra: str = "") -> None:
        names = ", ".join(["script.py", *(f"--flag-{n:02d}" for n in range(1, 13))])
        self.write(self.REL, knowledge(*lines, extra=extra, repos="", triggers=names))

    def lines(self, count: int = 5) -> list[str]:
        return [
            fact(f"Fact {n} of `script.py` on --flag-{n:02d}", count=count) for n in range(1, 13)
        ]

    def bash(self, command: str, tid: str = "t1") -> str:
        payload = self.payload(
            "PreToolUse", tool_name="Bash", tool_input={"command": command}, tool_use_id=tid
        )
        return self.context(self.hook("pre_tool_use", payload))

    def test_the_line_that_matches_is_shown(self) -> None:
        lines = self.lines()
        self.file(*lines)
        text = self.bash("run-it --flag-09 now")
        self.assertIn(lines[8], text)
        self.assertNotIn(lines[0], text)

    def test_the_rarer_trigger_wins_the_room_and_the_rest_is_counted(self) -> None:
        lines = self.lines(count=40)
        self.file(*lines)
        text = self.bash("python tools/script.py --flag-11")
        self.assertIn("Fact 11 of", text)
        self.assertRegex(text, r"\(\d+ more lines in knowledge/demo-script-py\.md\)")

    def test_a_small_room_takes_fewer_lines_instead_of_no_block(self) -> None:
        self.file(*self.lines(count=40))
        view = DiskVault(config.load(dict(self.env)))
        whole = topics.knowledge_block(view, self.REL, ["script.py", "--flag-11"])
        small = topics.knowledge_block(view, self.REL, ["script.py", "--flag-11"], budget=900)
        self.assertIn("Fact 11 of", small)
        self.assertLessEqual(len(small), 900)
        self.assertLess(len(small), len(whole))

    def test_without_a_line_that_holds_the_trigger_the_first_lines_are_shown(self) -> None:
        self.file("- one line · 2026-01-01", "- two line · 2026-01-01", "- three line · 2026-01-01")
        text = self.bash("python script.py")
        self.assertIn("- one line", text)
        self.assertIn("- two line", text)
        self.assertNotIn("- three line", text)

    def test_a_summary_stands_for_the_lines(self) -> None:
        self.file(*self.lines(), extra="summary: Read the file\n")
        text = self.bash("run-it --flag-09 now")
        self.assertIn("Read the file", text)
        self.assertNotIn("Fact 9", text)


if __name__ == "__main__":
    unittest.main()
