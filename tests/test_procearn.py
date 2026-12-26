"""#72: a skill that worked stays while nothing speaks against it: noise in the run window and an
edit that leaves the commands alone keep it, one changed step makes it provisional."""

import json
import os
import time
import unittest
from unittest import mock

from juno import config
from juno.adapters import fs, ledgerio, procrunio, skillsync, topicsio
from juno.adapters.vaultview import DiskVault
from juno.core import procearn, procfmt, procrun, skillfmt, topics
from tests.support.hooks import HookCase
from tests.support.procflows import track
from tests.test_writegate_cli import Base

STEPS = ["Run `make lint`", "Run `make deploy-staging`", "Run `./scripts/smoke.sh` on staging"]
CLEAN = ("make lint", "make deploy-staging", "./scripts/smoke.sh")
MAY = "disable-model-invocation: false"


def proc(steps: list[str] = STEPS, verified: str = "none", **extra: object) -> str:
    return procfmt.procedure_text(
        "Deploy staging", "2026-12-09", "abcd1234", steps, ["deploy-staging"], [], "session",
        verified, **extra,  # type: ignore[arg-type]
    )  # fmt: skip


def swapped(number: int, step: str, steps: list[str] = STEPS) -> list[str]:
    return [step if n == number else s for n, s in enumerate(steps, 1)]


def ran(*commands: str, failed: bool = False) -> list[procrun.Run]:
    return [(c, c, failed) for c in commands]


class Compare(unittest.TestCase):
    def change(self, old: list[str], new: list[str]) -> procearn.Change | None:
        last = json.loads(json.dumps(procearn.entry({"t": 1.0, "sha": "a"}, old)))
        return procearn.compare(last, new)

    def test_wording_arguments_and_placeholders_change_no_step(self) -> None:
        new = ["Lint first: `make lint`", "Then `make deploy-staging FORCE=1`", STEPS[2]]
        self.assertEqual(self.change(STEPS, new), (0, 0))

    def test_one_command_changed_is_one_step(self) -> None:
        self.assertEqual(self.change(STEPS, swapped(2, "Run `make deploy-canary`")), (1, 2))

    def test_a_command_is_told_by_every_plain_word_of_it(self) -> None:
        """The shape of a command names one word after the program; `npm run` says nothing."""
        for old, new in (
            ("npm run build", "npm run clean"),
            ("docker compose up", "docker compose down"),
            ("aws s3 cp a.txt s3://bucket", "aws s3 rm s3://bucket --recursive"),
            ("kubectl --context x.yml apply -f a.yml", "kubectl --context x.yml delete -f a.yml"),
            ("git push origin staging", "git push origin main"),
            ("make e2e", "make deploy-k8s"),
            ("npm run build.prod", "npm run clean.prod"),
            ("uv run scripts/build.py", "uv run scripts/wipe.py"),
        ):
            before, after = swapped(2, f"Run `{old}`"), swapped(2, f"Run `{new}`")
            self.assertEqual(self.change(before, after), (1, 2), new)
            self.assertEqual(self.change(before, before), (0, 0))
        same = ("npm run build -- --out dist/<my name>", "npm run build -- --out other/<x> A=1 7")
        self.assertEqual(self.change([f"Run `{same[0]}`"], [f"Then `{same[1]}`"]), (0, 0))

    def test_prose_after_a_command_is_no_part_of_it(self) -> None:
        old = ["Run make lint until it is clean", "Run npm run build with care"]
        new = ["Run make lint, fix what it finds", "Run npm run build again"]
        self.assertEqual(self.change(old, new), (0, 0))
        self.assertEqual(self.change(old, [old[0], "Run npm run clean with care"]), (1, 2))

    def test_the_hash_does_not_depend_on_how_much_a_shape_names(self) -> None:
        tokens = ["npm", "run", "build", "--out", "dist/x"]
        for shape in ("npm run", "npm run build", "npm"):
            self.assertEqual(procearn.words_of(tokens, shape), "npm run build")

    def test_a_skeleton_hashed_another_way_compares_to_nothing(self) -> None:
        last = procearn.entry({"t": 1.0, "sha": "a"}, STEPS)
        new = ["Lint first: `make lint`", *STEPS[1:]]
        self.assertEqual(procearn.compare(last, new), (0, 0))
        del last["v"]
        self.assertIsNone(procearn.compare(last, new))
        self.assertEqual(procearn.compare(last, STEPS), (0, 0))  # the very same steps

    def test_one_step_added_or_removed_is_one_step(self) -> None:
        self.assertEqual(self.change(STEPS, ["Run `make build`", *STEPS]), (1, 1))
        self.assertEqual(self.change(STEPS, STEPS[:2]), (1, 0))

    def test_two_steps_changed_or_swapped_are_two(self) -> None:
        two = swapped(1, "Run `make check`", swapped(2, "Run `make deploy-canary`"))
        self.assertEqual(self.change(STEPS, two), (2, 0))
        self.assertEqual(self.change(STEPS, [STEPS[1], STEPS[0], STEPS[2]]).size, 2)  # type: ignore[union-attr]

    def test_two_commands_of_one_step_are_one_step(self) -> None:
        old = ["Run `make lint && make types`", STEPS[1]]
        self.assertEqual(self.change(old, ["Run `ruff check . && mypy .`", STEPS[1]]), (1, 1))

    def test_a_step_split_in_two_runs_the_same_commands(self) -> None:
        old = ["Run `make lint && make types`", STEPS[1]]
        self.assertEqual(self.change(old, ["`make lint`", "`make types`", STEPS[1]]), (0, 0))

    def test_a_script_in_another_folder_is_another_command(self) -> None:
        self.assertEqual(self.change(STEPS, swapped(3, "Run `./tools/smoke.sh`")), (1, 3))
        self.assertEqual(self.change(STEPS, swapped(3, "Run `smoke.sh`")), (0, 0))

    def test_a_prose_step_counts_only_by_the_files_it_names(self) -> None:
        old = [*STEPS, "Wait for the channel to go quiet"]
        self.assertEqual(self.change(old, [*STEPS, "Wait until nobody deploys"]), (0, 0))
        self.assertEqual(self.change(old, STEPS), (0, 0))
        named = [*STEPS, "Set the flag in config/app.toml"]
        self.assertEqual(self.change(named, [*STEPS, "In config/app.toml, set the flag"]), (0, 0))
        self.assertEqual(self.change(named, [*STEPS, "Set the flag in config/web.toml"]), (1, 4))

    def test_the_number_is_the_step_s_own_past_a_prose_step(self) -> None:
        new = ["Tell the team", STEPS[0], "Run `make deploy-canary`", STEPS[2]]
        self.assertEqual(self.change(STEPS, new), (1, 3))

    def test_all_prose_text_compares_only_when_its_steps_are_the_same(self) -> None:
        prose = ["Ask for the go", "Tell the team"]
        self.assertEqual(self.change(prose, prose), (0, 0))
        self.assertIsNone(self.change(prose, ["Ask for the go", "Tell nobody"]))

    def test_a_broken_entry_compares_to_nothing(self) -> None:
        for skeleton in (None, 3, [3], [[3]], [["a"]], {"a": 1}):
            self.assertIsNone(procearn.compare({"skeleton": skeleton}, STEPS))


class Window(unittest.TestCase):
    def rows(self, outcome: str, count: int, start: int = 0) -> list[dict[str, object]]:
        return [{"sid": f"{outcome}{n}", "outcome": outcome, "sha": "1"}
                for n in range(start, start + count)]  # fmt: skip

    def test_a_new_unused_row_pushes_out_no_judged_one(self) -> None:
        judged = [*self.rows("ok", 1), *self.rows("failed", 9)]
        self.assertEqual(procrun.merge(judged, self.rows("unused", 1)[0]), judged)

    def test_irrelevant_goes_first_then_unused_then_the_oldest(self) -> None:
        rows = [*self.rows("ok", 2), *self.rows("unused", 2), *self.rows("failed", 5),
                *self.rows("irrelevant", 1)]  # fmt: skip
        seen = []
        for n in range(4):
            before = {str(r["sid"]) for r in rows}
            rows = procrun.merge(rows, {"sid": f"new{n}", "outcome": "ok", "sha": "1"})
            seen.append((before - {str(r["sid"]) for r in rows}).pop())
        self.assertEqual(seen, ["irrelevant0", "unused0", "unused1", "ok0"])


class Case(Base):
    def segment(self, sid: str, *commands: str, failed: bool = False) -> None:
        ledgerio.append(self.cfg, sid, {"ev": "proc_fired", "slug": "deploy"})
        track(self.cfg, ledgerio.fold(self.cfg, sid), ran(*commands, failed=failed))

    def skill(self, slug: str = "deploy") -> str:
        try:
            with open(skillsync.skill_file(self.cfg, slug), encoding="utf-8") as handle:
                return handle.read()
        except FileNotFoundError:
            return ""

    def edited(self, text: str, slug: str = "deploy") -> str:
        """The skill after the procedure's text changed and the next sync."""
        self.put(f"procedures/{slug}.md", text)
        skillsync.reconcile(self.cfg)
        return self.skill(slug)

    def earn(self, text: str = "") -> None:
        self.put("procedures/deploy.md", text or proc())
        self.segment("seg-clean", *CLEAN)
        skillsync.reconcile(self.cfg)
        self.assertIn(MAY, self.skill())


class Edits(Case):
    def test_a_new_pitfall_keeps_the_skill(self) -> None:
        self.earn()
        skill = self.edited(proc(pitfalls=["Run the migration first: the code reads the column"]))
        self.assertIn(MAY, skill)
        self.assertIn("Run the migration first", skill)
        self.assertNotIn("Provisional", skill)

    def test_when_triggers_and_wording_keep_the_skill(self) -> None:
        self.earn()
        text = proc(["Lint: `make lint`", *STEPS[1:]], when="Deploying a service to staging")
        self.assertIn(MAY, self.edited(text.replace("[deploy-staging]", "[ship-it]")))

    def test_one_changed_step_is_provisional_and_named(self) -> None:
        self.earn()
        skill = self.edited(proc(swapped(2, "Run `make deploy-canary`")))
        self.assertIn(MAY, skill)
        self.assertIn("Provisional: step 2 is new or changed since the last clean run", skill)
        self.assertIn("· provisional", self.ok("procedures", "list"))

    def test_a_removed_step_is_provisional(self) -> None:
        self.earn()
        self.assertIn("Provisional: a step was removed", self.edited(proc(STEPS[1:])))

    def test_two_changed_steps_must_be_earned_again(self) -> None:
        self.earn(proc(verified="user"))
        two = swapped(1, "Run `make check`", swapped(2, "Run `make deploy-canary`"))
        skill = self.edited(proc(two, "user"))
        self.assertIn("disable-model-invocation: true", skill)
        self.assertNotIn("Provisional", skill)
        self.segment("seg-again", "make check", "make deploy-canary", "./scripts/smoke.sh")
        skillsync.reconcile(self.cfg)
        self.assertIn(MAY, self.skill())

    def test_two_edits_of_one_step_each_are_two_changes(self) -> None:
        self.earn()
        one = swapped(1, "Run `make check`")
        self.assertIn("Provisional", self.edited(proc(one)))
        self.assertEqual(self.edited(proc(swapped(2, "Run `make deploy-canary`", one))), "")

    def test_a_failed_run_of_the_provisional_text_removes_it_at_once(self) -> None:
        for verified, left in (("none", ""), ("user", "disable-model-invocation: true"),
                               ("test", "disable-model-invocation: true")):  # fmt: skip
            with self.subTest(verified):
                self.earn(proc(verified=verified))
                changed = swapped(2, "Run `make deploy-canary`")
                self.edited(proc(changed, verified))
                self.segment("seg-bad", "make deploy-canary", failed=True)
                skillsync.reconcile(self.cfg)
                self.assertIn(left, self.skill())
                self.assertNotIn(MAY, self.skill())
                # another pitfall around the same steps does not bring it back
                again = self.edited(proc(changed, verified, pitfalls=["The canary may be full"]))
                self.assertNotIn(MAY, again)
                self.segment("seg-good", "make lint", "make deploy-canary", "./scripts/smoke.sh")
                skillsync.reconcile(self.cfg)
                self.assertIn(MAY, self.skill())
                self.assertNotIn("Provisional", self.skill())
                os.remove(procrunio.path(self.cfg))

    def test_one_failed_run_of_a_reworded_text_does_not_remove_it(self) -> None:
        self.earn()
        self.edited(proc(pitfalls=["Run the migration first: the code reads the column"]))
        self.segment("seg-bad", "make deploy-staging", failed=True)
        skillsync.reconcile(self.cfg)
        self.assertIn(MAY, self.skill())

    def test_an_undone_edit_is_earned_as_before(self) -> None:
        self.earn()
        self.assertIn("Provisional", self.edited(proc(swapped(2, "Run `make deploy-canary`"))))
        skill = self.edited(proc())
        self.assertIn(MAY, skill)
        self.assertNotIn("Provisional", skill)

    def test_review_wins_over_a_clean_run(self) -> None:
        self.earn()
        for sid in ("seg-bad-1", "seg-bad-2"):
            self.segment(sid, "make deploy-staging", failed=True)
        self.assertIn("deploy", procrunio.last_ok(self.cfg))
        skillsync.reconcile(self.cfg)
        self.assertIn("disable-model-invocation: true", self.skill())
        self.assertIn(skillfmt.REVIEW, self.skill())

    def test_thirty_unused_runs_keep_it_earned(self) -> None:
        self.earn()
        for n in range(30):
            self.segment(f"seg-idle-{n:02d}", "ls")
        self.assertTrue(procrunio.earned(self.cfg, "deploy", proc()))
        skillsync.reconcile(self.cfg)
        self.assertIn(MAY, self.skill())

    def test_repaired_runs_that_fill_the_window_keep_it_earned(self) -> None:
        self.earn()
        fixed = [*ran("make deploy-staging", failed=True), *ran("make deploy-staging FORCE=1")]
        for n in range(12):
            sid = f"seg-fix-{n:02d}"
            ledgerio.append(self.cfg, sid, {"ev": "proc_fired", "slug": "deploy"})
            track(self.cfg, ledgerio.fold(self.cfg, sid), fixed)
        rows = procrunio.load(self.cfg)["deploy"]
        self.assertEqual({r["outcome"] for r in rows}, {"repaired"})
        self.assertTrue(procrunio.earned(self.cfg, "deploy", proc()))

    def test_a_later_card_that_turns_the_run_to_failed_takes_the_clean_run_back(self) -> None:
        self.put("procedures/deploy.md", proc())
        self.segment("seg-one", *CLEAN)
        self.segment("seg-one", "make deploy-staging", failed=True)
        self.assertFalse(procrunio.earned(self.cfg, "deploy", proc()))
        self.segment("seg-two", *CLEAN)
        self.segment("seg-three", *CLEAN)
        self.segment("seg-three", "make deploy-staging", failed=True)
        self.assertEqual(procrunio.last_ok(self.cfg)["deploy"]["sid"], "seg-two")

    def test_the_pointer_works_for_a_provisional_skill(self) -> None:
        self.earn()
        self.edited(proc(swapped(2, "Run `make deploy-canary`")))
        hit: topics.Entry = [topics.PROCEDURE_PREFIX + "deploy", "procedures/deploy.md"]
        found = topicsio.invocable_skills(self.cfg, DiskVault(self.cfg), [hit], None)
        self.assertEqual(found, {"deploy": "juno-deploy"})


class Moves(Case):
    WORDS = "hello there, this is the first typed prompt"

    def test_a_renamed_file_keeps_its_clean_run_and_its_rows(self) -> None:
        self.earn()
        os.rename(self.vp("procedures/deploy.md"), self.vp("procedures/ship.md"))
        skillsync.reconcile(self.cfg)
        self.assertIn(MAY, self.skill("ship"))
        self.assertEqual(self.skill("deploy"), "")
        self.assertEqual(set(procrunio.last_ok(self.cfg)), {"ship"})
        self.assertEqual(set(procrunio.load(self.cfg)), {"ship"})

    def test_a_rename_through_the_verbs_keeps_it_too(self) -> None:
        self.earn()
        args = ("--title", "Ship staging", "--new", "--evidence", self.WORDS, *STEPS)
        self.ok("procedure", "--slug", "ship", *args)
        self.assertEqual(self.skill("ship"), "")  # a copy next to the live one earns by itself
        self.ok("procedures", "archive", "deploy", "--evidence", self.WORDS)
        self.assertIn(MAY, self.skill("ship"))
        self.assertIn("deploy", procrunio.last_ok(self.cfg))

    def test_a_trigger_nobody_followed_does_not_stop_the_hand_over(self) -> None:
        self.earn()
        os.rename(self.vp("procedures/deploy.md"), self.vp("procedures/ship.md"))
        ledgerio.append(self.cfg, "idle", {"ev": "proc_fired", "slug": "ship"})
        track(self.cfg, ledgerio.fold(self.cfg, "idle"), [])
        skillsync.reconcile(self.cfg)
        self.assertIn(MAY, self.skill("ship"))
        self.assertEqual(len(procrunio.load(self.cfg)["ship"]), 2)

    def test_a_copy_with_runs_of_its_own_takes_no_clean_run_back(self) -> None:
        """Each led run ends the credit of unknown source; the archived original still has it."""
        self.earn()
        last = procrunio.last_ok(self.cfg)["deploy"]
        old = {k: v for k, v in last.items() if k != "src"}
        self.put("procedures/deploy.md", proc().replace("---\n\n", "status: archived\n---\n\n", 1))
        self.put("procedures/ship.md", proc().replace("Deploy staging", "Ship staging"))
        procrunio.save(self.cfg, runs={}, last={"deploy": old})
        skillsync.reconcile(self.cfg)
        self.assertIn(MAY, self.skill("ship"))
        ledgerio.append(self.cfg, "led", {"ev": "skill", "name": "other:ship", "t": 1.0})
        ledgerio.append(self.cfg, "led", {"ev": "proc_fired", "slug": "ship", "t": 2.0})
        track(self.cfg, ledgerio.fold(self.cfg, "led"), ran(*CLEAN))
        for _ in range(2):
            skillsync.reconcile(self.cfg)
            self.assertEqual(self.skill("ship"), "")

    def test_what_is_kept_of_a_deleted_file_goes_after_a_month(self) -> None:
        self.earn()
        text = self.get("procedures/deploy.md")
        os.remove(self.vp("procedures/deploy.md"))
        skillsync.reconcile(self.cfg)
        now = time.time()
        with mock.patch("time.time", return_value=now + 29 * procrunio.DAY):
            procrunio.keep_last_ok(self.cfg)
            self.put("procedures/deploy.md", text)
            procrunio.keep_last_ok(self.cfg)
        self.assertNotIn("gone", procrunio.read(self.cfg))  # an undo finds everything
        self.assertIn("deploy", procrunio.last_ok(self.cfg))
        os.remove(self.vp("procedures/deploy.md"))
        procrunio.keep_last_ok(self.cfg)
        with mock.patch("time.time", return_value=now + 31 * procrunio.DAY):
            procrunio.keep_last_ok(self.cfg)
        self.assertEqual((procrunio.last_ok(self.cfg), procrunio.load(self.cfg)), ({}, {}))

    def test_a_vault_that_is_not_there_forgets_nothing(self) -> None:
        self.earn()
        os.rename(self.vp("procedures"), self.vp("away"))
        with mock.patch("time.time", return_value=time.time() + 90 * procrunio.DAY):
            procrunio.keep_last_ok(self.cfg)
            procrunio.keep_last_ok(self.cfg)
        self.assertIn("deploy", procrunio.last_ok(self.cfg))

    def test_another_procedure_takes_nothing_from_a_deleted_one(self) -> None:
        self.earn()
        os.remove(self.vp("procedures/deploy.md"))
        self.put("procedures/other.md", proc(["Run `make docs`", "Run `make publish-docs`"]))
        skillsync.reconcile(self.cfg)
        self.assertEqual(self.skill("other"), "")
        self.assertEqual(set(procrunio.last_ok(self.cfg)), {"deploy"})

    def test_archive_and_restore_bring_the_skill_back_only_when_the_text_matches(self) -> None:
        self.earn()
        self.ok("procedures", "archive", "deploy", "--evidence", self.WORDS)
        self.assertEqual(self.skill(), "")
        self.ok("procedures", "restore", "deploy", "--evidence", self.WORDS)
        self.assertIn(MAY, self.skill())
        self.ok("procedures", "archive", "deploy", "--evidence", self.WORDS)
        two = swapped(1, "Run `make check`", swapped(2, "Run `make deploy-canary`"))
        self.put("procedures/deploy.md", proc(two).replace("---\n\n", "status: archived\n---\n\n"))
        self.ok("procedures", "restore", "deploy", "--evidence", self.WORDS)
        self.assertEqual(self.skill(), "")


class OldFile(Case):
    def old(self, *rows: dict[str, object]) -> bytes:
        os.makedirs(self.cfg.state, exist_ok=True)
        data = {"runs": {"deploy": list(rows)}, "meta": {"curated": "2026-12-25"}}
        with open(procrunio.path(self.cfg), "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        with open(procrunio.path(self.cfg), "rb") as handle:
            return handle.read()

    def row(self, sid: str, outcome: str, text: str, t: float = 1.0) -> dict[str, object]:
        return {"sid": sid, "t": t, "outcome": outcome, "how": "fired", "sha": skillfmt.sha(text)}

    def test_it_is_filled_from_the_newest_clean_row_and_nothing_else_changes(self) -> None:
        self.put("procedures/deploy.md", proc())
        rows = [self.row("a", "ok", "older"), self.row("b", "ok", proc(), 2.0),
                self.row("c", "failed", proc(), 3.0)]  # fmt: skip
        raw = self.old(*rows)
        self.assertEqual(procrunio.last_ok(self.cfg)["deploy"]["sid"], "b")
        with open(procrunio.path(self.cfg), "rb") as handle:
            self.assertEqual(handle.read(), raw)  # reading writes nothing
        skillsync.reconcile(self.cfg)
        data = procrunio.read(self.cfg)
        self.assertEqual(data.pop("last_ok")["deploy"]["t"], 2.0)
        self.assertEqual(data, json.loads(raw))
        self.assertIn(MAY, self.edited(proc(pitfalls=["Run the migration first: column"])))

    def test_an_edit_made_before_the_first_read_is_compared_through_the_backup(self) -> None:
        self.put("procedures/deploy.md", proc())
        self.old(self.row("a", "ok", proc()))
        self.ok("procedure", "--slug", "deploy", "--title", "Deploy staging", "--pitfall",
                "Run the migration first: the code reads the column",
                "--evidence", Moves.WORDS, *STEPS)  # fmt: skip
        self.assertIn(MAY, self.skill())

    def test_without_the_old_text_it_must_be_earned_again(self) -> None:
        self.put("procedures/deploy.md", proc())
        self.old(self.row("a", "ok", "a text nobody has any more"))
        skillsync.reconcile(self.cfg)
        self.assertEqual(self.skill(), "")

    def test_a_failed_provisional_run_breaks_a_tested_one_too(self) -> None:
        """`verified: test` is offered without a clean run, but not after its text failed."""
        for level in ("test", "user", "none"):
            self.put("procedures/deploy.md", proc(verified=level))
            self.old(self.row("a", "ok", proc(verified=level)))
            skillsync.reconcile(self.cfg)
            canary = proc(swapped(2, "Run `make deploy-canary`"), level)
            self.assertIn("Provisional", self.edited(canary), level)
            self.segment("bad", "make deploy-canary", failed=True)
            skillsync.reconcile(self.cfg)
            self.assertNotIn(MAY, self.skill(), level)
            reworded = canary.replace("Run `make lint`", "Lint: `make lint`")
            self.assertNotIn(MAY, self.edited(reworded), level)

    def test_a_broken_file_is_read_as_empty(self) -> None:
        self.put("procedures/deploy.md", proc())
        self.old()
        for raw in ("{", "[]", '{"runs": 3, "last_ok": 4}', '{"last_ok": {"deploy": 3}}'):
            with open(procrunio.path(self.cfg), "w", encoding="utf-8") as handle:
                handle.write(raw)
            self.assertEqual(procrunio.last_ok(self.cfg), {})
            skillsync.reconcile(self.cfg)

    def test_two_session_ends_at_once_keep_both_rows(self) -> None:
        """Each one judges first, then joins what is stored by the time it has the lock."""
        self.put("procedures/deploy.md", proc())
        judge, first = procrunio.proccredit.judge, []

        def slow(*args: object) -> object:
            if not first:
                first.append(1)
                self.segment("seg-b", *CLEAN)  # ends while seg-a is being judged
            return judge(*args)  # type: ignore[arg-type]

        with mock.patch.object(procrunio.proccredit, "judge", slow):
            self.segment("seg-a", *CLEAN)
        rows = procrunio.load(self.cfg)["deploy"]
        self.assertEqual([r["sid"] for r in rows], ["seg-b", "seg-a"])

    def test_a_busy_lock_loses_no_state_and_stops_no_sync(self) -> None:
        self.earn()
        before = procrunio.read(self.cfg)
        os.rename(self.vp("procedures/deploy.md"), self.vp("procedures/ship.md"))
        lock = fs.locked(procrunio.path(self.cfg) + ".lock")
        with lock, mock.patch.object(procrunio, "LOCK_SECONDS", 0.01):
            skillsync.reconcile(self.cfg)
        self.assertEqual(procrunio.read(self.cfg), before)
        skillsync.reconcile(self.cfg)
        self.assertIn(MAY, self.skill("ship"))

    def test_a_broken_part_is_left_out(self) -> None:
        self.put("procedures/deploy.md", proc())
        good = procearn.entry({"t": 1.0, "sid": "a", "sha": "old", "src": "steps"}, STEPS[:2])
        for part in ({"bad": 3}, {"was": 3}, {"t": "x"}, {"sha": None}, {"skeleton": 4}):
            for sid in ("a", "b"):
                data = {"runs": {"deploy": [3]}, "last_ok": {"deploy": good | part},
                        "led": {"deploy": [3, {"t": "x"}], "x": 1}, "asks": 3, "gone": [1]}  # fmt: skip
                with open(procrunio.path(self.cfg), "w", encoding="utf-8") as handle:
                    json.dump(data, handle)
                skillsync.reconcile(self.cfg)
                self.segment(sid, *CLEAN)
                self.assertTrue(procrunio.earned(self.cfg, "deploy", proc()), part)


class Hook(HookCase):
    def test_a_trigger_points_to_a_provisional_skill(self) -> None:
        cfg = config.load(self.env)
        self.write("procedures/deploy.md", proc(swapped(2, "Run `make deploy-canary`")))
        row = {"sid": "a", "t": 1.0, "outcome": "ok", "sha": skillfmt.sha(proc())}
        procrunio.save(cfg, runs={"deploy": [row]}, last={"deploy": procearn.entry(row, STEPS)})
        skillsync.reconcile(cfg)
        call = {"tool_name": "Bash", "tool_input": {"command": "make deploy-staging"}}
        block = self.context(self.hook("pre_tool_use", self.payload("PreToolUse", **call)))
        self.assertIn("juno-deploy", block)
        self.assertNotIn("1. Run", block)


if __name__ == "__main__":
    unittest.main()
