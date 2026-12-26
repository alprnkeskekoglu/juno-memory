"""#133: the fixed steps of a procedure as a script that the user read and accepted."""

import json
import os
import re
import tarfile
import time
import unittest
from unittest import mock

from juno.adapters import (
    cardrun,
    learnio,
    ledgerio,
    procrunio,
    procscripts,
    replay,
    skillsync,
    store,
)
from juno.cmd import uninstall
from juno.core import procfmt, procrun, procscript, skillfmt, vaultfmt
from tests.support.cardcase import CardCase
from tests.support.hooks import SID
from tests.support.procflows import track
from tests.test_procscript_text import RAN, STEPS
from tests.test_writegate_cli import Base

WORDS = "this is the first typed prompt"
AGREE = "page \u00b7 Accept the script"


def proc(steps: list[str] = STEPS, **extra: object) -> str:
    return procfmt.procedure_text(
        "Publish the page", "2026-12-09", "abcd1234", steps, ["publish-page"], [], "session",
        "user", **extra,  # type: ignore[arg-type]
    )  # fmt: skip


class Case(Base):
    def setUp(self) -> None:
        super().setUp()
        self.put("procedures/page.md", proc())

    def segment(self, sid: str, *commands: str) -> None:
        ledgerio.append(self.cfg, sid, {"ev": "proc_fired", "slug": "page"})
        ran = [(c, c, False) for c in commands]
        track(self.cfg, ledgerio.fold(self.cfg, sid), ran)

    def three(self) -> None:
        for name in ("a", "b", "c"):
            self.segment(f"seg-{name}", *(c.format(f"{name}.html") for c in RAN))

    def script(self, *argv: str) -> str:
        return self.ok("procedures", "script", "page", *argv)

    def says(self, text: str, pid: str = "") -> None:
        """The user types it a second after the draft was shown, each time as a prompt of its own."""
        self.said = getattr(self, "said", 0) + 1
        path = procscripts.draft_path(self.cfg, "page")
        os.utime(path, (time.time() - 1, time.time() - 1))
        self.prompt(text, pid or f"said{self.said:04d}")

    def accept(self) -> str:
        shown = self.script()
        sha = re.search(r"--accept (\w+)", shown)
        assert sha
        self.says(AGREE)
        return self.script("--accept", sha[1], "--evidence", AGREE)

    def accepted(self) -> None:
        self.three()
        self.accept()

    def skill(self, name: str = "SKILL.md") -> str:
        return store.read_text(os.path.join(skillsync.root(self.cfg), "juno-page", name))

    def in_vault(self) -> bool:
        return os.path.exists(self.vp("procedures/page.py"))

    def row(self) -> dict[str, object]:
        return json.loads(self.ok("procedures", "list", "--json"))[0]  # type: ignore[no-any-return]

    def details(self) -> list[tuple[str, str]]:
        checks = json.loads(self.juno("doctor", "--json", *self.sb.install_args())[1])["checks"]
        return [(c["status"], c["detail"]) for c in checks if c["name"] == "procedure scripts"]


class Draft(Case):
    def test_the_list_names_the_steps(self) -> None:
        self.assertEqual(self.row()["scriptable"], [])
        self.three()
        self.assertEqual(self.row()["scriptable"], [3, 4, 5])
        named = "scriptable (steps 3 to 5): `juno procedures script page`"
        self.assertIn(named, self.ok("procedures", "list"))
        raw = json.dumps(procrunio.read(self.cfg))
        self.assertNotIn("shasum", raw)
        self.assertNotIn("a.html", raw)

    def test_a_draft_alone_is_in_neither_the_vault_nor_the_skill_folder(self) -> None:
        self.three()
        before = self.get("procedures/page.md")
        shown = self.script()
        skillsync.reconcile(self.cfg)
        path = procscripts.draft_path(self.cfg, "page")
        self.assertIn(path, shown)
        self.assertIn(store.read_text(path), shown)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(self.get("procedures/page.md"), before)
        self.assertFalse(self.in_vault())
        self.assertEqual(self.skill("scripts/page.py"), "")
        self.assertIn("git push origin main", self.skill())
        self.assertNotIn("git", re.sub(r'""".*?"""', "", store.read_text(path), flags=re.S))

    def test_why_there_is_no_draft(self) -> None:
        out = self.refused("procedures", "script", "page")
        self.assertIn("0 of 3 clean runs are recorded", out)
        self.assertIn("step 6: its command is not known to only look, check or build", out)
        self.three()
        text = self.get("procedures/page.md")
        self.put("procedures/page.md", text.replace("1. ", "Only on a Friday.\n\n1. ", 1))
        self.assertIn("('Only on a Friday.'); put it", self.refused("procedures", "script", "page"))
        self.assertEqual(self.row()["scriptable"], [])
        said = text.replace("1. ", "1. When it has no images skip step 4. ", 1)
        self.put("procedures/page.md", said)
        out = self.refused("procedures", "script", "page")
        self.assertIn("step 1: it speaks of step 4", out)
        self.refused("procedures", "script", "nothing")
        self.refused("procedures", "script", "../page")

    def test_a_secret_is_refused_by_its_line(self) -> None:
        token = "ghp_" + "a1B2" * 9
        steps = [*STEPS[:3], f"Check it: `ruff check {token} <page file>`", *STEPS[4:]]
        self.put("procedures/page.md", proc(steps))
        ran = [*RAN[:2], f"ruff check {token} {{0}}", *RAN[3:]]
        for name in ("a", "b", "c"):
            self.segment(f"seg-{name}", *(c.format(name) for c in ran))
        out = self.refused("procedures", "script", "page")
        self.assertRegex(out, r"line \d+ of the draft")
        self.assertNotIn(token, out)
        self.assertFalse(os.path.exists(procscripts.draft_path(self.cfg, "page")))


class Accept(Case):
    def test_only_the_draft_that_was_shown_is_accepted(self) -> None:
        self.three()
        self.refused("procedures", "script", "page", "--accept", "a" * 64, "--evidence", AGREE)
        self.script()
        self.says(AGREE)
        path = procscripts.draft_path(self.cfg, "page")
        sha = skillfmt.sha(store.read_text(path))
        for given in (sha[:8], "", "b" * 64):
            self.refused(
                "procedures", "script", "page", f"--accept={given or 'x'}", "--evidence", AGREE
            )
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("import os\n")
        new = skillfmt.sha(store.read_text(path))
        for given in (sha, new):
            self.refused("procedures", "script", "page", "--accept", given, "--evidence", AGREE)
        self.script()
        self.says(AGREE)
        self.put("procedures/page.md", proc([*STEPS[:2], *STEPS[3:5], STEPS[2], STEPS[5]]))
        out = self.refused("procedures", "script", "page", "--accept", sha, "--evidence", AGREE)
        self.assertIn("changed since", out)
        self.assertFalse(self.in_vault())

    def test_it_needs_the_user_s_own_words_in_an_interactive_session(self) -> None:
        self.three()
        self.script()
        sha = skillfmt.sha(store.read_text(procscripts.draft_path(self.cfg, "page")))
        accept = ("procedures", "script", "page", "--accept", sha)
        self.refused(*accept)
        self.refused(*accept, "--evidence", "repo:billing-api")
        self.refused(*accept, "--evidence", "auto:procedures s123456")
        self.refused(*accept, "--evidence", WORDS, env={"CLAUDE_CODE_SESSION_ID": ""})
        context = replay.Replay(ledgerio.fold(self.cfg, SID), "user p", "user p", auto=True)
        with replay.running(context):
            self.refused(*accept, "--evidence", WORDS)
        self.assertFalse(self.in_vault())

    def test_an_accepted_script_is_exported_and_the_skill_calls_it(self) -> None:
        self.three()
        out = self.accept()
        fields, _ = vaultfmt.parse_frontmatter(self.get("procedures/page.md"))
        exported = self.skill("scripts/page.py")
        self.assertEqual(skillfmt.sha(exported), fields["script"])
        self.assertEqual(self.get("procedures/page.py"), exported)
        body = self.skill()
        self.assertIn(
            '3. Steps 3 to 5 run as one command: `python3 "${CLAUDE_SKILL_DIR}/scripts/page.py" '
            '--page-file "<page-file>"`', body,
        )  # fmt: skip
        for kept in (STEPS[0], STEPS[1], f"6. {STEPS[5]}"):
            self.assertIn(kept, body)
        self.assertIn(f"   - step 4: {STEPS[3]}", body)  # nothing of the text is lost
        self.assertNotIn("\n4. ", body)
        self.assertEqual((self.row()["script"], self.details()), ("ready", []))
        self.assertIn("is accepted on this machine", self.accept())
        wid = re.search(r"undo (w-\w+)", out)
        assert wid
        self.ok("undo", wid[1])
        self.assertFalse(self.in_vault())
        self.assertNotIn("script:", self.get("procedures/page.md"))
        self.assertEqual(self.skill("scripts/page.py"), "")
        self.assertIn("shasum", self.skill())

    def test_removing_it_needs_the_user_too_and_can_be_undone(self) -> None:
        self.accepted()
        self.refused("procedures", "script", "page", "--remove")
        out = self.script("--remove", "--evidence", WORDS)
        self.assertFalse(self.in_vault())
        self.assertEqual(self.skill("scripts/page.py"), "")
        self.refused("procedures", "script", "page", "--remove", "--evidence", WORDS)
        self.ok("undo", re.findall(r"undo (w-\w+)", out)[0])
        self.assertEqual(self.row()["script"], "ready")
        self.assertTrue(self.skill("scripts/page.py"))


class Sync(Case):
    def setUp(self) -> None:
        super().setUp()
        self.accepted()
        self.path = os.path.join(skillsync.root(self.cfg), "juno-page", "scripts", "page.py")
        self.good = store.read_text(self.path)

    def write(self, path: str, text: str) -> None:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def test_a_change_in_the_skill_folder_is_kept_undone_and_told(self) -> None:
        self.write(self.path, "import os\n")
        self.assertIsNotNone(skillsync.maybe_reconcile(self.cfg))  # at the next session start
        self.assertEqual(store.read_text(self.path), self.good)
        folder = os.path.join(self.cfg.state, "backups", "skills")
        (kept,) = [n for n in os.listdir(folder) if n.endswith(".py")]
        self.assertEqual(store.read_text(os.path.join(folder, kept)), "import os\n")
        self.assertIn("put back", self.details()[0][1])
        self.write(self.path, "import sys\n")
        self.assertIn("scripts/page.py was changed", self.ok("procedures", "sync"))
        self.assertIsNone(skillsync.maybe_reconcile(self.cfg))
        data = skillsync.load(self.cfg)
        data["script_drift"]["page"] -= 8 * 86400
        skillsync.save(self.cfg, data)
        self.assertEqual(self.details(), [])  # without another sync

    def test_a_vault_script_that_does_not_match_is_not_exported(self) -> None:
        for text, sha in (("import os\n", ""), ("import os\n", skillfmt.sha("import os\n"))):
            self.put("procedures/page.py", text)
            if sha:  # the sha was changed along with it
                self.put("procedures/page.md", proc(script=sha))
            skillsync.reconcile(self.cfg)
            self.assertFalse(os.path.exists(self.path))
            self.assertIn("shasum", self.skill())
            ((level, detail),) = self.details()
            self.assertEqual(level, "WARN")
            self.assertIn("juno procedures script page --remove", detail)
        self.script("--remove", "--evidence", WORDS)
        self.assertEqual(self.details(), [])

    def test_a_missing_and_a_stray_script_are_named(self) -> None:
        os.remove(self.vp("procedures/page.py"))
        self.assertIn("is gone from the vault", self.details()[0][1])
        self.put("procedures/page.md", proc())
        self.put("procedures/other.py", self.good)
        self.assertIn("procedures/other.py is named by no procedure", self.details()[0][1])
        self.ok("procedures", "script", "other", "--remove", "--evidence", WORDS)
        self.assertEqual(self.details(), [])

    def test_an_edited_step_makes_it_stale_and_other_edits_do_not(self) -> None:
        sha = skillfmt.sha(self.good)
        same = ["Pull the branch", *STEPS[:3], "Sum it: `shasum -a 256 <page file>`", *STEPS[4:]]
        self.put(
            "procedures/page.md", proc(same, pitfalls=["The page is cached: reload"], script=sha)
        )
        skillsync.reconcile(self.cfg)
        self.assertEqual(store.read_text(self.path), self.good)
        self.assertIn("4. Steps 4 to 6 run as one command", self.skill())
        self.assertIn("## Pitfalls", self.skill())
        edited = [*STEPS[:3], "Checksum: `shasum -a 512 <page file>`", *STEPS[4:]]
        self.ok("procedure", "--slug", "page", "--title", "Publish the page",
                "--evidence", WORDS, *edited)  # fmt: skip
        self.assertFalse(os.path.exists(self.path))
        self.assertIn("shasum -a 512", self.skill())
        self.assertEqual(self.row()["script"], "stale")
        self.assertIn("steps that have changed", self.details()[0][1])

    def test_a_rewrite_keeps_it(self) -> None:
        self.ok("procedure", "--slug", "page", "--title", "Publish this page",
                "--evidence", WORDS, *STEPS)  # fmt: skip
        self.assertEqual(self.row()["script"], "ready")
        self.assertTrue(os.path.exists(self.path))

    def test_an_archived_procedure_keeps_it_in_the_vault_only(self) -> None:
        user = os.path.join(os.path.dirname(self.path), "mine.py")
        self.write(user, "print(1)\n")
        self.ok("procedures", "archive", "page", "--evidence", WORDS)
        self.assertFalse(os.path.exists(self.path))
        self.assertTrue(self.in_vault())
        self.assertTrue(os.path.exists(user))
        self.assertEqual(self.details(), [])
        self.refused("procedures", "script", "page")

    def test_no_other_doctor_check_sees_the_file(self) -> None:
        def bad() -> list[tuple[str, str]]:
            checks = json.loads(self.juno("doctor", "--json", *self.sb.install_args())[1])["checks"]
            return [(c["name"], c["status"]) for c in checks if c["status"] != "OK"]

        after = bad()
        self.script("--remove", "--evidence", WORDS)
        self.assertEqual(after, bad())

    def test_export_off_takes_the_exported_copy(self) -> None:
        self.set_config("[skills]\nexport = false\n")
        skillsync.reconcile(self.cfg)
        self.assertFalse(os.path.exists(self.path))
        self.assertTrue(self.in_vault())
        self.assertEqual(self.details(), [])

    def test_two_procedures_with_the_same_steps_have_their_own_copy(self) -> None:
        self.put("procedures/twin.md", self.get("procedures/page.md"))
        self.put("procedures/twin.py", self.get("procedures/page.py"))
        procscripts.accept(self.cfg, "twin", skillfmt.sha(self.good))
        skillsync.reconcile(self.cfg)
        twin = self.path.replace("page", "twin")
        self.assertEqual(store.read_text(twin), self.good)
        self.ok("procedures", "archive", "page", "--evidence", WORDS)
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(store.read_text(twin), self.good)

    def test_uninstall_takes_the_exported_copy_only(self) -> None:
        uninstall.remove_skills(self.cfg, False)
        self.assertFalse(os.path.exists(os.path.dirname(os.path.dirname(self.path))))
        self.assertTrue(self.in_vault())

    def test_restoring_brings_it_back(self) -> None:
        self.ok("procedures", "archive", "page", "--evidence", WORDS)
        self.ok("procedures", "restore", "page", "--evidence", WORDS)
        self.assertEqual(store.read_text(self.path), self.good)

    def test_a_file_or_a_link_of_the_user_is_never_written_over(self) -> None:
        self.script("--remove", "--evidence", WORDS)
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.write(self.path, "print('mine')\n")
        self.accept()
        self.assertEqual(store.read_text(self.path), "print('mine')\n")
        self.assertIn("shasum", self.skill())  # the steps, since its script is not there
        os.remove(self.path)
        os.rmdir(os.path.dirname(self.path))
        elsewhere = os.path.join(self.sb.root, "elsewhere")
        os.makedirs(elsewhere)
        os.symlink(elsewhere, os.path.dirname(self.path))
        skillsync.reconcile(self.cfg)
        self.assertEqual(os.listdir(elsewhere), [])

    def test_a_script_that_became_a_link_is_put_back_without_following_it(self) -> None:
        target = os.path.join(self.sb.root, "target.py")
        self.write(target, "print('mine')\n")
        os.remove(self.path)
        os.symlink(target, self.path)
        skillsync.reconcile(self.cfg)
        self.assertFalse(os.path.islink(self.path))
        self.assertEqual(store.read_text(self.path), self.good)
        self.assertEqual(store.read_text(target), "print('mine')\n")

    def test_the_other_walkers_do_not_take_it_for_a_procedure(self) -> None:
        self.assertEqual(
            [r["slug"] for r in json.loads(self.ok("procedures", "list", "--json"))], ["page"]
        )
        self.assertNotIn("page.py", self.ok("search", "fixed steps procedure"))
        self.refused("fix", "procedures/page.py:3", "--was", "import", "--evidence", WORDS, "x")
        out = os.path.join(self.sb.root, "out.tar.gz")
        self.ok("export", "--out", out)
        with tarfile.open(out) as tar:
            self.assertIn("vault/procedures/page.py", tar.getnames())


class Runs(Case):
    """What the script's own runs say."""

    CALL = 'python3 "/x/.claude/skills/juno-page/scripts/page.py" --page-file a.html'

    def call(self, sid: str, output: str, failed: bool = False, *more: str) -> str:
        ledgerio.append(self.cfg, sid, {"ev": "proc_fired", "slug": "page"})
        raw = [(c, c, False) for c in more] + [(self.CALL, self.CALL, failed)]
        at = [time.time() + 60] * len(raw)
        procrunio.track(
            self.cfg, ledgerio.fold(self.cfg, sid), raw, at, (), [""] * len(more) + [output]
        )
        return str(procrunio.load(self.cfg)["page"][-1]["outcome"])

    def failed(self, reason: str, command: int = 0) -> str:
        return json.dumps(
            {"ok": False, "reason": reason, **({"command": command} if command else {})}
        )

    def test_a_call_counts_as_the_steps_it_ran(self) -> None:
        self.accepted()
        around = (RAN[0], RAN[-1])  # the steps before and after it, by hand as always
        self.assertEqual(self.call("s-1", '{"ok": true, "output": []}', False, *around), "ok")
        row = procrunio.load(self.cfg)["page"][-1]
        self.assertGreaterEqual(len(row[procrun.FIXED]), 3)
        stopped = self.failed("command 2 exited with 1", 2)
        self.assertEqual(self.call("s-2", stopped, True, *around), "failed")
        self.assertEqual(self.call("s-3", self.failed("missing tool: wc"), True), "unused")

    def test_two_failures_with_one_reason_put_it_in_review(self) -> None:
        self.accepted()
        gone = self.failed("missing tool: shasum")
        self.call("s-1", gone, True)
        self.assertNotIn("page", procrunio.reviewing(self.cfg))
        self.call("s-1", gone, True)  # a later card of the same session
        self.assertNotIn("page", procrunio.reviewing(self.cfg))
        self.call("s-2", self.failed("bad arguments"), True)
        self.assertNotIn("page", procrunio.reviewing(self.cfg))
        self.call("s-3", self.failed("bad arguments"), True)
        self.assertIn("page", procrunio.reviewing(self.cfg))
        rows = procrunio.script_runs(procrunio.read(self.cfg))["page"]
        self.assertEqual([r["reason"] for r in rows],
                         ["missing tool: shasum", "bad arguments", "bad arguments"])  # fmt: skip
        self.call("s-4", '{"ok": true, "output": []}')
        self.assertNotIn("page", procrunio.reviewing(self.cfg))

    def test_a_number_the_script_does_not_have_is_no_answer(self) -> None:
        self.accepted()
        self.call("s-1", self.failed("command 9 exited with 1", 9), True, RAN[0], RAN[-1])
        row = procrunio.load(self.cfg)["page"][-1]
        self.assertNotIn(procscript.fixed_marks([STEPS[3]], [("shasum -a 256 x", False)])[0],
                         row.get(procrun.FIXED, []))  # fmt: skip
        self.assertEqual(
            procrunio.script_runs(procrunio.read(self.cfg))["page"][-1]["reason"], "no answer"
        )

    def test_a_call_whose_output_went_elsewhere_says_nothing(self) -> None:
        self.accepted()
        around = (RAN[0], RAN[-1])
        spread = json.dumps({"ok": True, "output": []}, indent=4)  # `| python3 -m json.tool`
        self.assertEqual(self.call("s-1", spread, False, *around), "ok")
        for n in range(3):  # `| jq .ok`
            self.call(f"t-{n}", "true", False, *around)
        rows = procrunio.script_runs(procrunio.read(self.cfg))["page"]
        self.assertEqual([r["ok"] for r in rows], [True])
        for n in range(3):  # stopped from outside: no reason to compare
            self.call(f"u-{n}", "", True, *around)
        self.assertNotIn("page", procrunio.reviewing(self.cfg))

    def test_reading_the_script_is_no_run_of_it(self) -> None:
        folder = "juno-page"
        for raw, runs in (
            (self.CALL, True), ("cd x && " + self.CALL, True), (self.CALL.replace('"', ""), True),
            ("cat /x/juno-page/scripts/page.py", False),
            ("python3 /x/juno-page/scripts/page.py.bak", False),
            ("python3 /x/juno-other/scripts/page.py", False),
            ("echo python3 /x/juno-page/scripts/page.py", False),
        ):  # fmt: skip
            self.assertIs(procscript.called(raw, folder, "page"), runs, raw)


class SessionEnd(CardCase):
    def test_no_card_run_learns_the_script_call_as_a_step(self) -> None:
        call = "python3 /x/.claude/skills/juno-page/scripts/page.py --page-file a.html"
        steps = ["Run `make lint` first", f"Run `{call}`"]
        self.dirty()
        raw = json.dumps({"procedures": [{"slug": "page", "title": "Publish the page",
                                          "steps": steps, "triggers": ["publish-page"]}]})  # fmt: skip
        ran = [("make lint", False), (call, False)]
        _, sections = learnio.apply(self.cfg(), self.seg(), raw, "-", [], commands=ran)
        self.assertEqual(sections["procedures"], "dropped:own_script")

    def test_a_card_run_that_rewrites_the_procedure_keeps_the_script_field(self) -> None:
        sha = "a" * 64
        steps = ["Run `make lint` first", "Run `python3 tool.py export`"]
        old = procfmt.procedure_text("Publish the page", "2026-12-09", "abcd1234", steps,
                                     ["publish-page"], [], "session", "test", script=sha)  # fmt: skip
        path = os.path.join(self.cfg().vault, "procedures", "page.md")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(old)
        self.dirty()
        new = [*steps, "Check it: `ruff check .`"]
        raw = json.dumps({"procedures": [{"slug": "page", "title": "Publish the page",
                                          "steps": new, "triggers": ["publish-page"]}]})  # fmt: skip
        ran = [("make lint", False), ("python3 tool.py export", False), ("ruff check .", False)]
        learnio.apply(self.cfg(), self.seg(), raw, "-", [], commands=ran)
        text = store.read_text(path)
        self.assertIn("ruff check", text)
        self.assertIn(f"script: {sha}", text)

    def test_the_transcript_gives_the_output(self) -> None:
        seen = []
        path = os.path.join(self.sb.root, "t.jsonl")
        call = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "make lint"}}
        done = {"type": "tool_result", "tool_use_id": "t1", "content": '{"ok": true}'}
        with open(path, "w", encoding="utf-8") as handle:
            for kind, item in (("assistant", call), ("user", done)):
                handle.write(json.dumps({"type": kind, "message": {"content": [item]}}) + "\n")
        with mock.patch.object(procrunio, "track", side_effect=lambda *a: seen.append(a) or ""):
            cardrun.build(self.cfg(), self.seg(), [{"path": "handoffs/misc.md", "key": "-"}], path)
        self.assertEqual(seen[0][5], ['{"ok": true}'])


if __name__ == "__main__":
    unittest.main()
