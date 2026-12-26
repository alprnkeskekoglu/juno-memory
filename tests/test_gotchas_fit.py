"""Issue #41: a large Gotchas section has a fix path: cut candidates, `knowledge move`, doctor."""

import contextlib
import io
import os
import random
from typing import Any

from juno import cli, config
from juno.adapters import ledgerio, writelog
from juno.adapters.vaultview import DiskVault
from juno.core import doctor_fit, packfit, packs, topics, vaultfmt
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
            found,
            {
                "sources": "[repo:demo@abc1234, user abcd1234]",
                "valid_from": "2026-01-05",
                "verified": "2026-02-01",
            },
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
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
            self.juno(*argv)
        self.assertEqual(stop.exception.code, 2)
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


# Issue #85: the session-end or weekly run proposes the move itself; the user approves once.

GENERIC = "- Run git status and check the branch before you push it to the repo · 2026-01-01"
LINKED = "- Gotcha 01 alpha01 see [[notes/alpha-note]] for the long story · 2026-01-02"


def pending_moves(case: WriteCase) -> list[dict[str, Any]]:
    from juno.adapters import queues
    from juno.core import candidates

    return [i for i in queues.pending(case.cfg, queues.RULES) if candidates.is_overflow(i)]


class Overflow(Base):
    def propose(self) -> int:
        from juno.adapters import overflowio

        return overflowio.propose(self.cfg, "weekly")

    def accept(self, cid: str) -> tuple[int, str]:
        self.prompt(f"yes, move them: {cid}", "pid00009")
        return self.juno("rule", "accept", cid)

    def test_an_over_budget_section_yields_a_pending_move_with_files_and_triggers(self) -> None:
        self.put(REL, profile())
        cut = packfit.cut_lines(DiskVault(self.cfg), packs.Caps(), "demo", "Gotchas")
        self.assertEqual(self.propose(), 1)
        [item] = pending_moves(self)
        groups = item["groups"]
        self.assertEqual([x for g in groups for x in g["lines"]], cut)
        for g in groups:
            self.assertRegex(g["file"], r"^knowledge/demo-[a-z0-9-]+\.md$")
            self.assertTrue(g["triggers"])
            self.assertLessEqual(len(g["triggers"]), topics.MAX_TRIGGERS)
        self.assertIn("alpha01", groups[0]["triggers"])
        out = self.ok("rule", "pending")
        self.assertIn(f"{item['id']} · {REL} · move {len(cut)} Gotchas lines", out)
        self.assertIn(f"to {groups[0]['file']} (triggers: ", out)
        self.assertIn(line(1), out)
        self.assertEqual(writelog.read(self.cfg), [])

    def test_an_under_budget_section_yields_none(self) -> None:
        self.put(REL, profile(5))
        self.assertEqual(self.propose(), 0)
        self.assertEqual(pending_moves(self), [])

    def test_a_hidden_profile_is_skipped(self) -> None:
        self.put(REL, "---\nvisibility: private\n---\n" + profile())
        self.assertEqual(self.propose(), 0)
        self.assertEqual(pending_moves(self), [])

    def test_a_regrown_section_gets_no_second_open_proposal(self) -> None:
        self.put(REL, profile())
        self.assertEqual(self.propose(), 1)
        first = pending_moves(self)[0]["id"]
        self.put(REL, profile(36))
        self.assertEqual(self.propose(), 0)
        self.assertEqual([i["id"] for i in pending_moves(self)], [first])

    def test_a_line_with_only_generic_triggers_stays_and_the_proposal_says_why(self) -> None:
        self.put(REL, profile().replace(line(1), GENERIC))
        self.assertEqual(self.propose(), 1)
        [item] = pending_moves(self)
        moved = [x for g in item["groups"] for x in g["lines"]]
        self.assertNotIn(GENERIC, moved)
        self.assertEqual(item["kept"][0]["line"], GENERIC)
        self.assertIn("no specific trigger", item["kept"][0]["reason"])
        self.assertIn("1 lines stay", str(item["rule"]))
        self.assertIn(f"stays: {GENERIC} (no specific trigger", self.ok("rule", "pending"))
        self.assertEqual(self.accept(str(item["id"]))[0], 0)
        self.assertIn(GENERIC, self.get(REL))

    def test_approval_moves_the_lines_keeps_links_and_undo_restores_byte_for_byte(self) -> None:
        self.put("notes/alpha-note.md", "# alpha note\n")
        self.put(REL, profile().replace(line(1), LINKED))
        before = self.get(REL)
        self.propose()
        [item] = pending_moves(self)
        code, out = self.accept(str(item["id"]))
        self.assertEqual(code, 0, out)
        groups = item["groups"]
        self.assertIn(f"{sum(len(g['lines']) for g in groups)} Gotchas lines moved", out)
        self.assertIn(LINKED, self.get(groups[0]["file"]))
        for g in groups:
            text = self.get(g["file"])
            self.assertIn("triggers: [" + ", ".join(g["triggers"]), text)
            self.assertIn("repos: [demo]\n", text)
            for moved in g["lines"]:
                self.assertIn(moved, text)
                self.assertNotIn(moved, self.get(REL))
        view = DiskVault(self.cfg)
        pack = packs.render_pack(view, packs.Caps(), "repo", "demo", packs.all_cards(view))
        self.assertLessEqual(len(pack), packs.Caps().pack_chars)
        self.assertNotIn("Juno truncated", pack)
        self.assertEqual(packfit.cut_lines(view, packs.Caps(), "demo", "Gotchas"), [])
        self.assertEqual(self.ok("rule", "pending"), "Juno: no pending rule candidates.\n")
        wid = out.split("(write ")[1].split(";")[0]
        self.ok("undo", wid)
        self.assertEqual(self.get(REL), before)
        for g in groups:
            self.assertFalse(os.path.exists(self.vp(g["file"])))

    def test_approval_needs_the_user_to_choose_the_id(self) -> None:
        self.put(REL, profile())
        before = self.get(REL)
        self.propose()
        [item] = pending_moves(self)
        self.refused("rule", "accept", str(item["id"]))
        self.assertEqual(self.get(REL), before)
        self.assertEqual(writelog.read(self.cfg), [])

    def test_a_changed_line_refuses_the_move_and_writes_nothing(self) -> None:
        self.put(REL, profile())
        self.propose()
        [item] = pending_moves(self)
        changed = profile().replace(line(2), line(2).replace("alpha02", "beta02"))
        self.put(REL, changed)
        self.assertEqual(self.accept(str(item["id"]))[0], 2)
        self.assertEqual(self.get(REL), changed)
        self.assertEqual(writelog.read(self.cfg), [])

    def test_the_weekly_report_and_the_session_end_run_queue_the_move(self) -> None:
        from juno.adapters import learnio, ledgerio

        self.put(REL, profile())
        out = self.ok("report")
        self.assertIn("1 Gotchas overflow moves proposed", out)
        self.assertEqual(len(pending_moves(self)), 1)
        self.ok("rule", "reject", str(pending_moves(self)[0]["id"]))
        self.put(REL, profile(34))
        result, _ = learnio.apply(self.cfg, ledgerio.fold(self.cfg, SID), None, "digest", [])
        self.assertEqual(result["overflow_candidates"], 1)

    def test_a_profile_back_under_budget_drops_its_open_move(self) -> None:
        self.put(REL, profile())
        self.propose()
        self.put(REL, profile(5))
        self.propose()
        self.assertEqual(pending_moves(self), [])

    def test_a_move_whose_line_was_edited_is_replaced_by_the_next_run(self) -> None:
        self.put(REL, profile())
        self.propose()
        [old] = pending_moves(self)
        self.put(REL, profile().replace(line(2), line(2).replace("alpha02", "beta02")))
        self.assertEqual(self.propose(), 1)
        [new] = pending_moves(self)
        self.assertNotEqual(new["id"], old["id"])
        self.assertEqual(self.accept(str(new["id"]))[0], 0)

    def test_definition_of_done_a_6900_char_section_fits_after_the_weekly_run_and_approval(
        self,
    ) -> None:
        self.put(REL, profile(16))
        self.assertGreater(len(vaultfmt.section(self.get(REL), "Gotchas")), 6900)
        weekly = {"JUNO_DISABLE": "1", "CLAUDE_CODE_SESSION_ID": "", "JUNO_TEST_INTERACTIVE": ""}
        self.assertEqual(self.juno("report", env=weekly)[0], 0)
        [item] = pending_moves(self)
        self.assertEqual(self.accept(str(item["id"]))[0], 0)
        view = DiskVault(self.cfg)
        pack = packs.render_pack(view, packs.Caps(), "repo", "demo", packs.all_cards(view))
        self.assertLess(len(pack), 4500)
        self.assertNotIn("Juno truncated", pack)
        out = self.juno("doctor")[1]
        self.assertFalse([x for x in out.splitlines() if "pack fit" in x and "demo" in x])


class OverflowInjection(HookCase):
    def test_moved_lines_inject_when_their_trigger_matches(self) -> None:
        from juno.adapters import overflowio, queues

        self.write(REL, profile())
        cfg = config.load(self.env)
        overflowio.propose(cfg, "weekly")
        [item] = queues.pending(cfg, queues.RULES)
        env = dict(self.env, CLAUDE_CODE_SESSION_ID=SID, JUNO_TEST_INTERACTIVE="1")
        ledgerio.append(
            config.load(env),
            SID,
            {"ev": "prompt", "pid": "pid00001", "part": 0, "text": f"accept {item['id']}"},
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["rule", "accept", str(item["id"])], env), 0)
        target = item["groups"][0]["file"]

        def bash(command: str, tid: str) -> str:
            payload = self.payload(
                "PreToolUse", tool_name="Bash", tool_input={"command": command}, tool_use_id=tid
            )
            return self.context(self.hook("pre_tool_use", payload))

        hit = bash("grep -rn alpha01 src", "t1")
        self.assertIn(f"[Knowledge · {target}]", hit)
        self.assertIn(line(1)[2:80], hit)
        self.assertNotIn(f"[Knowledge · {target}]", bash("ls -la", "t2"))
