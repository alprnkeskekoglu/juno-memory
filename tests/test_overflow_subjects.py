"""Issue #117: moved Gotchas lines about one subject share one file with a readable name, repeats
are not copied, a common word files nothing, and a match shows the lines it matched."""

import contextlib
import io
import os
import random
import re
import time
from typing import Any

from juno import cli, config
from juno.adapters import overflowio, queues, shadowio, writelog
from juno.adapters.vaultview import DiskVault
from juno.core import candidates, fold, overflowkeys, shadow, topics, triggerprop
from juno.core.extract_place import KNOWLEDGE_FILE_CHARS
from tests.support.hooks import SID, HookCase
from tests.support.write import WriteCase

REL = "projects/demo.md"
SCRIPT = "knowledge/demo-script-py.md"
SYLLABLES = "ka to mi re su lo vi pa ne du xo ba gi ze".split()


def words(seed: str, count: int) -> str:
    rng = random.Random(seed)
    return " ".join("".join(rng.choices(SYLLABLES, k=rng.randint(3, 6))) for _ in range(count))


def fact(text: str, seed: str = "", count: int = 32) -> str:
    return f"- {text} {words(seed or text, count)} · 2026-01-02"


def about_script(count: int = 12) -> list[str]:
    return [fact(f"The tool `script.py` has quirk {words(str(n), 1)}:") for n in range(count)]


def profile(*old: str, head: str = "") -> str:
    """`old` lines are the first the pack cuts; plain newer lines fill the room."""
    newer = [fact(words(f"new{n}", 2), count=45) for n in range(14)]
    return f"{head}# demo\n\n## Gotchas\n" + "\n".join([*old, *newer]) + "\n"


def knowledge(*lines: str, extra: str = "", repos: str = "demo", triggers: str = "zapper") -> str:
    return (
        f"---\ntitle: Mine\nrepos: [{repos}]\n{extra}triggers: [{triggers}]\n---\n\n# mine\n\n"
        + "\n".join(lines)
        + "\n"
    )


MADE = "origin: overflow\n"


class Keys(WriteCase):
    def keys(self, text: str) -> list[str]:
        return overflowkeys.line_triggers(f"- {text} · 2026-01-02", "none", triggerprop.Vocab())

    def test_files_paths_flags_commands_and_identifiers_are_specific(self) -> None:
        self.assertEqual(self.keys("Run tools/script.py first"), ["tools/script.py"])
        self.assertEqual(self.keys("Never pass --no-verify here"), ["--no-verify"])
        self.assertEqual(self.keys("the MAX_ROWS value"), ["max_rows"])
        self.assertIn("pnpm run build", self.keys("start `pnpm run build` alone"))
        self.assertEqual(self.keys("clean with `disk-cleanup` monthly"), ["disk-cleanup"])

    def test_prose_sizes_dates_and_products_are_not(self) -> None:
        for text in (
            "the number is public and the limit of an object",
            "a read-only client/server setup and/or a proxy",
            "at most 500mb or 3.5x in 10s for v2.1 of Node.js",
            "written on 2026-01-02 with --help",
        ):
            self.assertEqual(self.keys(text), [], text)

    def test_the_text_of_a_line_loses_only_the_fields_at_its_end(self) -> None:
        said = overflowkeys.text_of("- use `--one` · `--two` · 2026-01-02 · src: user abcd")
        self.assertEqual(said, "use `--one` · `--two`")


class Base(WriteCase):
    def plan(self) -> dict[str, Any]:
        self.assertEqual(overflowio.propose(self.cfg, "weekly"), 1)
        return self.pending()

    def pending(self) -> dict[str, Any]:
        [item] = [i for i in queues.pending(self.cfg, queues.RULES) if candidates.is_overflow(i)]
        return item

    def accept(self, item: dict[str, Any]) -> tuple[int, str]:
        self.prompt(f"yes, move them: {item['id']}", "pid00009")
        return self.juno("rule", "accept", str(item["id"]))

    def moved(self) -> str:
        code, out = self.accept(self.plan())
        self.assertEqual(code, 0, out)
        return out

    def ok(self, *argv: str) -> str:
        code, out = self.juno(*argv)
        self.assertEqual(code, 0, out)
        return out

    def snapshot(self) -> dict[str, bytes]:
        found: dict[str, bytes] = {}
        for folder, _, names in os.walk(self.vp("")):
            for name in names if ".git" not in folder else []:
                path = os.path.join(folder, name)
                with open(path, "rb") as handle:
                    found[os.path.relpath(path, self.vp(""))] = handle.read()
        return found


class Grouping(Base):
    def test_twelve_lines_about_one_script_make_one_file(self) -> None:
        lines = about_script()
        self.put(REL, profile(*lines))
        item = self.plan()
        self.assertEqual([g["file"] for g in item["groups"]], [SCRIPT])
        self.assertEqual(item["groups"][0]["lines"], lines)
        self.assertEqual(item["groups"][0]["triggers"][0], "script.py")
        self.accept(item)
        text = self.get(SCRIPT)
        for line in lines:
            self.assertEqual(text.count(line), 1)
            self.assertNotIn(line, self.get(REL))

    def test_no_file_name_ends_in_a_number(self) -> None:
        self.put(f"knowledge/{'demo'}-script-py.md", knowledge(repos="other"))
        self.put(REL, profile(*about_script(3), fact("Set `python3` as"), fact("the PORT_8080 is")))
        names = [g["file"] for g in self.plan()["groups"]]
        self.assertEqual(len(names), 2)
        for name in names:
            self.assertIsNone(re.search(r"\d\.md$", name), name)
        self.assertEqual(names, ["knowledge/demo-script-py-notes.md", "knowledge/demo-gotchas.md"])

    def test_a_line_with_only_common_words_stays_with_the_reason(self) -> None:
        plain = fact("The number is public")
        self.put(REL, profile(*about_script(3), plain))
        item = self.plan()
        self.assertNotIn(plain, [x for g in item["groups"] for x in g["lines"]])
        [reason] = [k["reason"] for k in item["kept"] if k["line"] == plain]
        self.assertIn("no specific trigger", reason)
        for group in item["groups"]:
            self.assertFalse({"number", "public"} & set(group["triggers"]))
        self.accept(item)
        self.assertIn(plain, self.get(REL))

    def test_a_line_that_names_two_scripts_goes_to_the_first(self) -> None:
        both = fact("Run `first.py` before `second.py` since")
        second = fact("`second.py` needs"), fact("`second.py` writes")
        self.put(REL, profile(*second, both, fact("`first.py` needs")))
        groups = {g["file"]: g["lines"] for g in self.plan()["groups"]}
        self.assertIn(both, groups["knowledge/demo-first-py.md"])
        self.assertNotIn(both, groups["knowledge/demo-second-py.md"])

    def test_a_subject_over_the_file_size_leaves_the_rest_with_the_reason(self) -> None:
        self.put(REL, profile(*about_script(40)))
        item = self.plan()
        self.assertEqual([g["file"] for g in item["groups"]], [SCRIPT])
        full = [k["line"] for k in item["kept"] if k["reason"].startswith(f"{SCRIPT} is full")]
        moved = item["groups"][0]["lines"]
        self.assertTrue(full)
        self.assertEqual([*moved, *full], about_script(40)[: len(moved) + len(full)])
        self.accept(item)
        self.assertLessEqual(len(self.get(SCRIPT)), KNOWLEDGE_FILE_CHARS)

    def test_subjects_with_one_line_share_a_file(self) -> None:
        single = [fact(f"The `{words(str(n), 1)}.sh` job") for n in range(12)]
        self.put(REL, profile(*single, *about_script(2)))
        groups = {g["file"]: g for g in self.plan()["groups"]}
        self.assertEqual(set(groups), {"knowledge/demo-gotchas.md", SCRIPT})
        self.assertEqual(groups["knowledge/demo-gotchas.md"]["lines"], single)
        self.assertEqual(self.accept(self.pending())[0], 0)
        # The next move adds a single line there, and a subject with two has its own file.
        names = [words(str(n), 1) for n in range(2)]
        more = [fact(f"A `{n}.sh` side") for n in names for _ in range(1)] + [
            fact(f"The `{names[0]}.sh` twin")
        ]
        self.put(REL, profile(*more))
        got = {g["file"]: (g["into"], g["lines"]) for g in self.plan()["groups"]}
        self.assertEqual(got["knowledge/demo-gotchas.md"], ("grow", [more[1]]))
        self.assertEqual(got[f"knowledge/demo-{names[0]}-sh.md"], ("new", [more[0], more[2]]))

    def test_more_single_lines_than_one_file_takes_go_to_the_next(self) -> None:
        self.put("knowledge/demo-gotchas.md", knowledge(triggers="mine.sh"))  # made by hand
        single = [fact(f"The `{words(str(n), 1)}.sh` job", count=8) for n in range(45)]
        self.put(REL, profile(*single))
        item = self.plan()
        self.assertEqual(
            [g["file"] for g in item["groups"]],
            ["knowledge/demo-notes.md", "knowledge/demo-facts.md"],
        )
        for group in item["groups"]:
            self.assertEqual(len(group["lines"]), topics.MAX_TRIGGERS)
            self.assertEqual(len(group["triggers"]), topics.MAX_TRIGGERS)
        moved = [x for g in item["groups"] for x in g["lines"]]
        kept = {k["line"]: k["reason"] for k in item["kept"]}
        for line in single:
            self.assertTrue(line in moved or "are full" in kept[line])

    def test_every_moved_line_has_a_trigger_in_its_file(self) -> None:
        chain = [fact(f"`shared_key` with `item_{n:02d}_{words(str(n), 1)}` is") for n in range(12)]
        self.put(REL, profile(*chain))
        for group in self.plan()["groups"]:
            self.assertLessEqual(len(group["triggers"]), topics.MAX_TRIGGERS)
            for line in group["lines"]:
                self.assertTrue([t for t in group["triggers"] if t in fold.fold(line)])


class Repeats(Base):
    def test_a_repeated_line_is_archived_and_not_copied(self) -> None:
        lines = about_script(4)
        have = lines[1].replace("2026-01-02", "2025-11-11")
        self.put("knowledge/demo-mine.md", knowledge(have, triggers="quirk"))
        self.put(REL, profile(*lines))
        before = self.snapshot()
        item = self.plan()
        self.assertEqual(item["drops"], [{"line": lines[1], "in": "knowledge/demo-mine.md"}])
        self.assertIn("to the archive: " + lines[1], self.ok("rule", "pending"))
        out = self.accept(item)[1]
        self.assertNotIn(lines[1], self.get(SCRIPT))
        self.assertNotIn(lines[1], self.get(REL))
        archive = self.get(f"archive/decayed/forgotten-{time.strftime('%Y-%m')}.md")
        self.assertIn(f"{lines[1]} · repeated in knowledge/demo-mine.md", archive)
        self.ok("undo", out.split("(write ")[1].split(";")[0])
        self.assertEqual(self.snapshot(), before)

    def test_a_copy_no_call_can_show_is_no_repeat(self) -> None:
        lines = about_script(4)
        hidden = {
            "summary": knowledge(lines[0], extra="summary: short\n", triggers="quirk"),
            "untold": knowledge(lines[1], triggers="zapper"),
            "bare": knowledge(lines[2]).replace("triggers: [zapper]\n", ""),
            "comment": knowledge(f"<!--\n{lines[3]}\n-->", triggers="quirk"),
        }
        for name, text in hidden.items():
            self.put(f"knowledge/demo-{name}.md", text)
        self.put(REL, profile(*lines))
        item = self.plan()
        self.assertEqual(item["drops"], [])
        self.assertEqual([g["lines"] for g in item["groups"]], [lines])

    def test_a_repeat_whose_file_lost_its_trigger_is_not_taken_out(self) -> None:
        lines = about_script(4)
        self.put("knowledge/demo-mine.md", knowledge(lines[0], triggers="quirk"))
        self.put(REL, profile(*lines))
        item = self.plan()
        self.assertEqual(len(item["drops"]), 1)
        self.put("knowledge/demo-mine.md", knowledge(lines[0], triggers="zapper"))
        before = self.snapshot()
        self.assertFalse(overflowio.applicable(self.cfg, item))
        self.assertEqual(self.accept(item)[0], 2)
        self.assertEqual(self.snapshot(), before)

    def test_the_sentence_inside_another_line_is_for_the_user_to_compare(self) -> None:
        lines = about_script(3)
        said = lines[0][2:].partition(" · ")[0]
        self.put(
            "knowledge/demo-mine.md",
            knowledge(
                f"- Until 2.0 this was believed, it is wrong. {said}. Not so today",
                triggers="quirk",
            ),
        )
        self.put(REL, profile(*lines))
        item = self.plan()
        self.assertEqual(item["drops"], [])
        [reason] = [k["reason"] for k in item["kept"] if k["line"] == lines[0]]
        self.assertIn("knowledge/demo-mine.md has nearly the same line", reason)

    def test_a_nearly_equal_line_stays_for_the_user_to_compare(self) -> None:
        line = fact("The tool `script.py` retries 3 times when")
        self.put("knowledge/demo-mine.md", knowledge(line.replace("3 times", "5 times")))
        self.put(REL, profile(line, *about_script(3)))
        item = self.plan()
        [reason] = [k["reason"] for k in item["kept"] if k["line"] == line]
        self.assertIn("knowledge/demo-mine.md has nearly the same line", reason)

    def test_a_line_of_another_repo_or_a_private_file_is_no_repeat(self) -> None:
        lines = about_script(3)
        self.put("knowledge/other-x.md", knowledge(lines[0], repos="other"))
        self.put("knowledge/demo-p.md", knowledge(lines[1], extra="visibility: private\n"))
        self.put(REL, profile(*lines))
        item = self.plan()
        self.assertEqual(item["drops"], [])
        self.assertEqual([g["lines"] for g in item["groups"]], [lines])

    def test_a_repeat_whose_copy_is_gone_is_not_taken_out(self) -> None:
        lines = about_script(3)
        self.put("knowledge/demo-mine.md", knowledge(lines[0], triggers="quirk"))
        self.put(REL, profile(*lines))
        item = self.plan()
        self.put("knowledge/demo-mine.md", knowledge(fact("something else")))
        before = self.get(REL)
        code, out = self.accept(item)
        self.assertEqual(code, 2, out)
        self.assertEqual(self.get(REL), before)
        self.assertEqual(writelog.read(self.cfg), [])
        self.assertEqual(self.plan()["drops"], [])


class Existing(Base):
    def shadow(self, prompt: str) -> None:
        shadowio.append(self.cfg.state, shadow.build_entry(int(time.time()), SID, prompt, []))

    def test_a_file_an_earlier_move_made_takes_more_lines(self) -> None:
        old = fact("The tool `script.py` starts")
        self.put(
            SCRIPT,
            knowledge(old, extra=MADE + "verified: 2026-03-01\n", triggers="script.py")
            + "\nLinks: [[projects/demo]] (repo profile)\n",
        )
        lines = about_script(3)
        self.put(REL, profile(*lines))
        before = self.snapshot()
        item = self.plan()
        self.assertEqual([(g["file"], g["into"]) for g in item["groups"]], [(SCRIPT, "grow")])
        out = self.accept(item)[1]
        text = self.get(SCRIPT)
        self.assertIn("\n".join([old, *lines]) + "\n\nLinks: [[projects/demo]]", text)
        self.assertIn("verified: 2026-03-01\n", text)
        self.ok("undo", out.split("(write ")[1].split(";")[0])
        self.assertEqual(self.snapshot(), before)

    def test_undo_gives_back_other_line_ends(self) -> None:
        text = knowledge(fact("The `script.py` tool"), extra=MADE, triggers="script.py")
        self.put(SCRIPT, "")
        with open(self.vp(SCRIPT), "wb") as handle:
            handle.write(text.replace("\n", "\r\n").encode())
        self.put(REL, profile(*about_script(3)))
        before = self.snapshot()
        out = self.moved()
        self.assertNotEqual(self.snapshot(), before)
        self.ok("undo", out.split("(write ")[1].split(";")[0])
        self.assertEqual(self.snapshot(), before)

    def test_a_newer_line_takes_the_verified_date_away(self) -> None:
        self.put(
            SCRIPT,
            knowledge(
                fact("The tool `script.py` starts"),
                extra=MADE + "verified: 2025-06-01\n",
                triggers="script.py",
            ),
        )
        self.put(REL, profile(*about_script(3)))
        self.moved()
        text = self.get(SCRIPT)
        self.assertNotIn("verified:", text)
        self.assertIn("updated: 2025-06-01\n", text)

    def test_a_file_made_by_hand_is_only_proposed(self) -> None:
        mine = knowledge(fact("Mine"), triggers="script.py")
        self.put("knowledge/demo-mine.md", mine)
        self.put(REL, profile(*about_script(3)))
        item = self.plan()
        self.assertEqual(
            [(g["file"], g["into"]) for g in item["groups"]], [("knowledge/demo-mine.md", "hand")]
        )
        self.assertIn("to the file you made, knowledge/demo-mine.md", self.ok("rule", "pending"))
        self.assertEqual(self.get("knowledge/demo-mine.md"), mine)
        self.assertEqual(self.accept(item)[0], 0)
        self.assertIn(about_script(3)[0], self.get("knowledge/demo-mine.md"))

    def test_a_moved_file_the_user_renamed_is_theirs(self) -> None:
        self.put("knowledge/renamed.md", knowledge(extra=MADE, triggers="script.py"))
        self.put(REL, profile(*about_script(3)))
        item = self.plan()
        self.assertEqual([g["into"] for g in item["groups"]], ["hand"])
        self.assertEqual(self.accept(item)[0], 0)

    def test_a_shared_trigger_in_another_repos_file_merges_nothing(self) -> None:
        theirs = knowledge(repos="other", extra=MADE, triggers="script.py")
        self.put("knowledge/other-script-py.md", theirs)
        self.put("knowledge/both.md", knowledge(repos="demo, other", triggers="script.py"))
        self.put(REL, profile(*about_script(3)))
        self.assertEqual([g["file"] for g in self.plan()["groups"]], [SCRIPT])

    def test_a_trigger_the_file_already_had_never_refuses_the_move(self) -> None:
        self.set_config('[triggers]\nstoplist = ["zapword"]\nmin_prompts = 1\n')
        for n in range(4):
            self.shadow(f"look at loudthing number {n}")
        self.put(SCRIPT, knowledge(extra=MADE, triggers="script.py, loudthing, zapword"))
        self.put("knowledge/demo-mine.md", knowledge(triggers="mine.sh, loudthing, zapword"))
        self.put(REL, profile(*about_script(3), fact("The `mine.sh` job")))
        item = self.plan()
        self.assertEqual({g["into"] for g in item["groups"]}, {"grow", "hand"})
        self.assertTrue(overflowio.applicable(self.cfg, item))
        code, out = self.accept(item)
        self.assertEqual(code, 0, out)
        self.assertIn("triggers: [script.py, loudthing, zapword", self.get(SCRIPT))
        self.assertIn("triggers: [mine.sh, loudthing, zapword", self.get("knowledge/demo-mine.md"))

    def test_a_plan_whose_trigger_became_loud_is_replaced(self) -> None:
        self.set_config("[triggers]\nmin_prompts = 1\n")
        self.put(REL, profile(*about_script(3), fact("Set `LOUD_KEY` as")))
        old = self.plan()
        for n in range(4):
            self.shadow(f"look at loud_key number {n}")
        new = self.plan()
        self.assertNotEqual(new["id"], old["id"])
        [reason] = [k["reason"] for k in new["kept"] if "LOUD_KEY" in k["line"]]
        self.assertIn("trigger check", reason)
        self.assertEqual(self.accept(new)[0], 0)

    def test_a_file_with_a_summary_takes_no_line(self) -> None:
        self.put(SCRIPT, knowledge(extra=MADE + "summary: short\n", triggers="script.py"))
        self.put(REL, profile(*about_script(3)))
        [group] = self.plan()["groups"]
        self.assertEqual(group["file"], "knowledge/demo-script-py-notes.md")


class OldPlans(Base):
    def queue_old(self, lines: list[str]) -> dict[str, Any]:
        item = {
            "id": candidates.overflow_id(REL, lines),
            "kind": "overflow",
            "scope": "global",
            "file": REL,
            "rule": "move 2 lines",
            "groups": [
                {
                    "file": "knowledge/demo-script-2.md",
                    "topic": "script-2",
                    "triggers": ["script.py"],
                    "lines": lines,
                }
            ],
            "kept": [],
            "quote": "",
            "source": "weekly",
            "t": time.time(),
            "status": "pending",
        }
        queues.update(self.cfg, queues.RULES, lambda q: q.append(item))
        return item

    def test_the_user_may_still_accept_one(self) -> None:
        lines = about_script(2)
        self.put(REL, profile(*lines))
        code, out = self.accept(self.queue_old(lines))
        self.assertEqual(code, 0, out)
        self.assertIn(lines[0], self.get("knowledge/demo-script-2.md"))

    def test_the_next_run_replaces_it(self) -> None:
        lines = about_script(2)
        self.put(REL, profile(*lines))
        old = self.queue_old(lines)
        new = self.plan()
        self.assertNotEqual(new["id"], old["id"])
        self.assertEqual([g["file"] for g in new["groups"]], [SCRIPT])


class Print(Base):
    def test_dry_run_prints_the_plan_and_changes_nothing(self) -> None:
        self.put(REL, profile(*about_script(3), fact("The number is public")))
        before = self.snapshot()
        nobody = {"JUNO_DISABLE": "1", "CLAUDE_CODE_SESSION_ID": "", "JUNO_TEST_INTERACTIVE": ""}
        code, out = self.juno("knowledge", "overflow", "--dry-run", "--repo", "demo", env=nobody)
        self.assertEqual(code, 0, out)
        self.assertIn(f"to {SCRIPT} (triggers: script.py", out)
        self.assertIn("(no specific trigger", out)
        self.assertEqual(queues.pending(self.cfg, queues.RULES), [])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(writelog.read(self.cfg), [])

    def test_without_it_the_plan_waits_for_the_user(self) -> None:
        self.put(REL, profile(*about_script(3)))
        out = self.ok("knowledge", "overflow")
        self.assertIn(f"juno rule accept {self.pending()['id']}", out)
        self.assertEqual(writelog.read(self.cfg), [])

    def test_a_profile_that_fits_is_named(self) -> None:
        self.put(REL, "# demo\n\n## Gotchas\n- short · 2026-01-01\n")
        self.assertEqual(self.juno("knowledge", "overflow", "--repo", "demo", "--dry-run")[0], 2)
        self.assertIn("no Gotchas line", self.ok("knowledge", "overflow", "--dry-run"))


class Automatic(HookCase):
    def start(self) -> str:
        return self.context(
            self.hook("session_start", self.payload("SessionStart", source="startup"))
        )

    def item(self) -> dict[str, Any]:
        [item] = [i for i in queues.read(self.cfg(), queues.RULES) if candidates.is_overflow(i)]
        return item

    def cfg(self) -> Any:
        return config.load(dict(self.env))

    def tree(self) -> dict[str, bytes]:
        found: dict[str, bytes] = {}
        for folder in ("projects", "knowledge", "archive"):
            for top, _, names in os.walk(self.vp(folder)):
                for name in names:
                    path = os.path.join(top, name)
                    with open(path, "rb") as handle:
                        found[os.path.relpath(path, self.vp(""))] = handle.read()
        return found

    def test_undo_run_restores_the_profile_and_every_knowledge_file(self) -> None:
        self.set_config("[autonomy]\noverflow_apply = true\n")
        lines = about_script(4)
        grown = [fact("The `other.sh` job")]
        self.write(REL, profile(*lines, *grown))
        self.write("knowledge/demo-mine.md", knowledge(lines[2], triggers="quirk"))
        self.write(
            "knowledge/demo-other-sh.md",
            knowledge(fact("Old `other.sh` line"), extra=MADE, triggers="other.sh"),
        )
        before = self.tree()
        self.assertEqual(overflowio.propose(self.cfg(), "session-end"), 1)
        self.assertEqual({g["into"] for g in self.item()["groups"]}, {"new", "grow"})
        self.assertEqual(len(self.item()["drops"]), 1)
        self.start()
        self.assertEqual(self.item()["status"], "accepted")
        after = self.tree()
        self.assertIn(SCRIPT, after)
        self.assertNotEqual(
            after["knowledge/demo-other-sh.md"], before["knowledge/demo-other-sh.md"]
        )
        run = writelog.read(self.cfg())[0]["run"]
        code, out = self.juno_verb("undo", "--run", run)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.tree(), before)

    def juno_verb(self, *argv: str) -> tuple[int, str]:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.main(list(argv), dict(self.env, CLAUDE_CODE_SESSION_ID=SID))
        return code, buffer.getvalue()

    def test_only_the_lines_for_a_file_made_by_hand_wait(self) -> None:
        self.set_config("[autonomy]\noverflow_apply = true\n")
        mine = knowledge(fact("Mine"), triggers="mine.sh")
        self.write("knowledge/demo-mine.md", mine)
        hand = fact("The `mine.sh` job")
        lines = about_script(3)
        self.write(REL, profile(*lines, hand))
        before = self.tree()
        overflowio.propose(self.cfg(), "session-end")
        text = self.start()
        run = writelog.read(self.cfg())[0]["run"]
        self.assertIn("(overflow 1)", text)
        self.assertIn(f"juno undo --run {run}", text)
        item = self.item()
        self.assertEqual(item["status"], "pending")
        self.assertEqual([g["into"] for g in item["groups"]], ["hand"])
        self.assertEqual(self.read("knowledge/demo-mine.md"), mine)
        self.assertIn(hand, self.read(REL))
        self.assertIn(lines[0], self.read(SCRIPT))
        count = len(writelog.read(self.cfg()))
        self.start()  # nothing left that Juno may do by itself
        self.assertEqual(len(writelog.read(self.cfg())), count)
        self.assertEqual(self.item()["status"], "pending")
        self.assertEqual(self.juno_verb("undo", "--run", run)[0], 0)
        self.assertEqual(self.tree(), before)

    def read(self, rel: str) -> str:
        with open(self.vp(rel), encoding="utf-8") as handle:
            return handle.read()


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
