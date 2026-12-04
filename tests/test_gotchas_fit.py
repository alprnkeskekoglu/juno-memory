"""Issue #41: a large Gotchas section has a fix path: cut candidates, `knowledge move`, doctor."""

import contextlib
import io
import os
import random

from juno import cli, config
from juno.adapters import ledgerio, writelog
from juno.core import doctor_fit, packfit, packs, vaultfmt
from tests.support.hooks import SID, HookCase
from tests.support.write import WriteCase
from tests.test_packs import FakeVault, vault

QUOTE = "this is the first typed prompt"
REL = "projects/demo.md"
KNOW = "knowledge/demo-flags.md"


def line(n: int) -> str:
    rng = random.Random(n)
    syl = ["ka", "to", "mi", "re", "su", "lo", "vi", "pa", "ne", "du", "xo", "ba", "gi", "ze"]
    words = ["".join(rng.choice(syl) for _ in range(rng.randint(3, 6))) for _ in range(40)]
    return f"- Gotcha {n:02d} alpha{n:02d} " + " ".join(words) + " · 2026-01-02"


def profile(count: int = 30) -> str:
    body = "\n".join(line(n) for n in range(1, count + 1))
    return f"# demo\n\n## Gotchas\n{body}\n\n## How to run\n- run it\n"


class Base(WriteCase):
    def ok(self, *argv: str) -> str:
        code, out = self.juno(*argv)
        self.assertEqual(code, 0, out)
        return out

    def refused(self, *argv: str) -> str:
        code, out = self.juno(*argv)
        self.assertEqual(code, 2, out)
        return out

    def move(self, ref: str, *was: str, triggers: str = "flag-one, flag-two") -> tuple[int, str]:
        argv = ["knowledge", "move", ref, "--topic", "flags", "--triggers", triggers]
        for w in was:
            argv += ["--was", w]
        return self.juno(*argv, "--evidence", QUOTE)


class Candidates(Base):
    def test_unique_oversized_gotchas_list_the_cut_lines(self) -> None:
        self.put(REL, profile())
        before = self.get(REL)
        out = self.ok("consolidate", REL, "--section", "Gotchas")
        self.assertIn("no near-duplicate lines", out)
        self.assertIn("lines do not reach the session", out)
        self.assertIn("no injection log exists", out)
        self.assertIn("juno knowledge move " + REL + ":", out)
        self.assertIn(f"4: {line(1)}", out)
        self.assertNotIn(f"33: {line(30)}", out)
        self.assertEqual(self.get(REL), before)
        self.assertEqual(writelog.read(self.cfg), [])

    def test_a_spaced_file_name_is_quoted_in_the_printed_commands(self) -> None:
        spaced = "projects/my app.md"
        self.put(spaced, profile())
        out = self.ok("consolidate", spaced, "--section", "Gotchas")
        self.assertIn("juno knowledge move 'projects/my app.md:", out)
        self.assertIn("juno forget 'projects/my app.md':<line>", out)
        self.assertNotIn("move projects/my app.md", out)

    def test_ranked_trim_is_called_an_estimate(self) -> None:
        self.set_config("[packs]\nranked_trim = true\n")
        self.put(REL, profile())
        self.assertIn("positional estimate", self.ok("consolidate", REL, "--section", "Gotchas"))

    def test_within_budget_lists_no_cut(self) -> None:
        self.put(REL, profile(5))
        self.assertNotIn("do not reach", self.ok("consolidate", REL, "--section", "Gotchas"))


class Move(Base):
    def setUp(self) -> None:
        super().setUp()
        self.put(REL, profile(10))

    def test_moves_two_lines_with_one_write_id_and_undo_restores_both(self) -> None:
        before = self.get(REL)
        code, out = self.move(f"{REL}:6,10", "Gotcha 03 alpha03", "Gotcha 07 alpha07")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("write w-"), 1, out)
        wid = out.split("(write ")[1].split(";")[0]
        text = self.get(KNOW)
        self.assertIn("triggers: [flag-one, flag-two]\n", text)
        self.assertIn("repos: [demo]\n", text)
        self.assertIn(line(3), text)
        self.assertIn(line(7), text)
        self.assertNotIn(line(3), self.get(REL))
        self.assertNotIn(line(7), self.get(REL))
        self.assertIn(line(4), self.get(REL))
        self.assertEqual(vaultfmt.parse_frontmatter(text)[0]["topic"], "demo-flags")
        self.assertEqual(vaultfmt.parse_frontmatter(text)[0]["valid_from"], "2026-01-02")
        self.assertEqual(self.ok("undo", wid).count("reverted"), 1)
        self.assertEqual(self.get(REL), before)
        self.assertFalse(os.path.exists(self.vp(KNOW)))

    def test_move_keeps_the_profile_sources_and_verified_date(self) -> None:
        from juno.cmd.knowledge import moved_provenance

        profile = ["---", "verified: 2026-02-01", "sources: [repo:demo@abc1234]", "---", "# demo"]
        moved = ["- Released on 2025-12-24 to staging · 2026-01-05", "- Plain note · 2026-01-09"]
        found = moved_provenance(profile, moved, "user abcd1234", "2026-12-04")
        self.assertEqual(
            found, ("2026-01-05", "2026-02-01", ["repo:demo@abc1234", "user abcd1234"])
        )

    def test_stale_line_numbers_and_bad_arguments_are_refused(self) -> None:
        before = self.get(REL)
        self.assertEqual(self.move(f"{REL}:6", "Gotcha 09 alpha09")[0], 2)
        self.assertEqual(self.move(f"{REL}:6,10", "Gotcha 03 alpha03")[0], 2)
        self.assertEqual(self.move(f"{REL}:6", "Gotcha 03 alpha03", triggers="git")[0], 2)
        self.assertEqual(self.move(f"{REL}:6", "Gotcha 03 alpha03", triggers="a")[0], 2)
        self.assertEqual(self.move(f"{REL}:1", "# demo")[0], 2)
        self.assertEqual(self.move("notes/x.md:3", "abcdef")[0], 2)
        self.assertEqual(self.get(REL), before)
        self.assertFalse(os.path.exists(self.vp(KNOW)))

    def test_evidence_is_required_and_anchored(self) -> None:
        argv = ["knowledge", "move", f"{REL}:6", "--topic", "flags", "--triggers", "flag-one"]
        argv += ["--was", "Gotcha 03 alpha03"]
        with contextlib.redirect_stderr(io.StringIO()), contextlib.suppress(SystemExit):
            self.assertNotEqual(self.juno(*argv)[0], 0)
        self.assertEqual(self.juno(*argv, "--evidence", "nobody said this at all")[0], 2)

    def test_existing_knowledge_file_is_not_overwritten(self) -> None:
        self.put(KNOW, "# mine\n")
        self.assertEqual(self.move(f"{REL}:6", "Gotcha 03 alpha03")[0], 2)
        self.assertEqual(self.get(KNOW), "# mine\n")


class Injection(HookCase):
    def test_moved_lines_inject_on_a_matching_bash_call_only(self) -> None:
        self.write(REL, profile(10))
        env = dict(self.env, CLAUDE_CODE_SESSION_ID=SID, JUNO_TEST_INTERACTIVE="1")
        ledgerio.append(
            config.load(env), SID, {"ev": "prompt", "pid": "pid00001", "part": 0, "text": QUOTE}
        )
        argv = ["knowledge", "move", f"{REL}:6", "--topic", "flags", "--triggers=--zapflag"]
        argv += ["--was", "Gotcha 03 alpha03", "--evidence", QUOTE]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(argv, env), 0)

        def bash(command: str, tid: str) -> str:
            payload = self.payload(
                "PreToolUse", tool_name="Bash", tool_input={"command": command}, tool_use_id=tid
            )
            return self.context(self.hook("pre_tool_use", payload))

        self.assertIn(f"[Knowledge · {KNOW}]", bash("grep --zapflag foo .", "t1"))
        self.assertNotIn(f"[Knowledge · {KNOW}]", bash("ls -la", "t2"))


def big_vault(count: int) -> FakeVault:
    view = vault()
    view.files["projects/a.md"] = profile(count).replace("# demo", "# a")
    return view


class Fit(WriteCase):
    def test_pack_carries_every_line_within_budget(self) -> None:
        view = big_vault(5)
        text = packs.render_pack(view, packs.Caps(), "repo", "a", packs.all_cards(view))
        for n in range(1, 6):
            self.assertIn(line(n), text)
        self.assertEqual(packfit.cut_lines(view, packs.Caps(), "a", "Gotchas"), [])

    def test_cut_lines_are_the_oldest_ones(self) -> None:
        view = big_vault(30)
        cut = packfit.cut_lines(view, packs.Caps(), "a", "Gotchas")
        self.assertTrue(cut)
        self.assertEqual(cut, [line(n) for n in range(1, len(cut) + 1)])

    def test_doctor_names_the_count_and_the_next_command(self) -> None:
        self.put(REL, profile())
        out = self.juno("doctor")[1]
        fit = next(x for x in out.splitlines() if "pack fit" in x and "demo" in x)
        self.assertIn("Gotchas lines do not reach the session", fit)
        self.assertIn("juno knowledge move projects/demo.md:<lines>", fit)

    def test_doctor_points_to_consolidate_when_duplicates_exist(self) -> None:
        said = doctor_fit.pack_fit_checks(
            {"a": "## Gotchas\n" + "- g\n" * 100}, "", 100, 100, {"a": (7, True, False)}
        )[0][2]
        self.assertIn("7 Gotchas lines", said)
        self.assertIn("lists the near-duplicates to merge", said)
        self.assertNotIn("knowledge move", said)

    def test_doctor_is_silent_within_budget(self) -> None:
        self.put(REL, profile(5))
        out = self.juno("doctor")[1]
        self.assertFalse([x for x in out.splitlines() if "pack fit" in x and "demo" in x])
