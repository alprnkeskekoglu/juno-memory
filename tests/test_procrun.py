"""Phase 5: runs are tracked, a clean run earns model invocation, two failures ask for review."""

import json
import os
import unittest

from juno.adapters import learnio, ledgerio, procrunio, skillsync
from juno.adapters.vaultview import DiskVault
from juno.core import procfmt, procrun, prompts, skillfmt, topics
from juno.handlers import post_tool_use
from tests.support.cardcase import CardCase
from tests.support.hooks import HookCase
from tests.support.procflows import track
from tests.test_writegate_cli import Base

STEPS = ["Run make deploy-staging", "Run ./scripts/smoke.sh against staging"]


def runs(*rows: tuple[str, bool]) -> list[tuple[str, str, bool]]:
    return [(text, " ".join(text.split()), failed) for text, failed in rows]


OK = runs(("make deploy-staging", False), ("./scripts/smoke.sh", False))
BROKE = runs(("make deploy-staging", True), ("./scripts/smoke.sh", True))
FIXED = runs(
    ("make deploy-staging", True),
    ("make deploy-staging FORCE=1", False),
    ("./scripts/smoke.sh", False),
)


def proc(verified: str, **extra: object) -> str:
    return procfmt.procedure_text(
        "Deploy staging", "2026-12-09", "abcd1234", STEPS, ["deploy-staging"], [], "session",
        verified, **extra,  # type: ignore[arg-type]
    )  # fmt: skip


class Judge(unittest.TestCase):
    def test_outcomes(self) -> None:
        self.assertEqual(procrun.outcome(STEPS, [], OK), "ok")
        self.assertEqual(procrun.outcome(STEPS, [], BROKE), "failed")
        self.assertEqual(procrun.outcome(STEPS, [], runs(("git status", False))), "unused")

    def test_mentions_are_not_runs(self) -> None:
        looked = runs(("cat ./scripts/smoke.sh", False), ("grep -n deploy-staging Makefile", False))
        self.assertEqual(procrun.outcome(STEPS, [], looked), "unused")
        self.assertEqual(
            procrun.outcome(STEPS, [], runs(("grep -n x ./scripts/smoke.sh", True))), "unused"
        )
        quoted = 'juno procedure --slug deploy "Run make deploy-staging" "Run ./scripts/smoke.sh"'
        self.assertEqual(procrun.outcome(STEPS, [], [*BROKE, *runs((quoted, False))]), "failed")

    def test_a_backticked_step_needs_its_own_command(self) -> None:
        step = ["Run `.venv/bin/python tests/run.py`", "Run `.venv/bin/mypy --strict juno`"]
        other = runs(
            (".venv/bin/python -m juno search x", True),
            ("cd x && ruff check . && .venv/bin/mypy --strict juno", False),
        )
        self.assertEqual(procrun.outcome(step, [], other), "unused")
        both = runs(
            ("cd x && .venv/bin/mypy --strict juno && .venv/bin/python tests/run.py", False)
        )
        self.assertEqual(procrun.outcome(step, [], both), "ok")

    def test_one_step_of_two_is_not_ok(self) -> None:
        three = [*STEPS, "Run curl -s staging/health"]
        self.assertEqual(procrun.outcome(three, [], runs(("make deploy-staging", False))), "unused")

    def test_steps_in_both_shapes(self) -> None:
        legacy = proc("user").split("---\n", 2)[2]
        sections = proc("user", checks=["The health check is green"]).split("---\n", 2)[2]
        self.assertEqual(procrun.steps_of(legacy), STEPS)
        self.assertEqual(procrun.steps_of(sections), STEPS)

    def test_repairs_name_the_fix(self) -> None:
        self.assertEqual(
            procrun.repairs(STEPS, FIXED),
            [(1, "make deploy-staging", "make deploy-staging FORCE=1")],
        )
        rerun = runs(("make deploy-staging", True), ("make deploy-staging", False))
        self.assertEqual(procrun.repairs(STEPS, rerun), [])  # the code was fixed, not the step
        step = ["Run `.venv/bin/mypy --strict juno`"]
        edited = runs(
            ("python3 - <<'EOF'\nedit one\nEOF\n.venv/bin/mypy --strict juno", True),
            ("python3 - <<'EOF'\nedit two\nEOF\n.venv/bin/mypy --strict juno", False),
        )
        self.assertEqual(procrun.repairs(step, edited), [])
        changed = runs(
            (".venv/bin/mypy --strict juno", True), (".venv/bin/mypy --strict juno tests", False)
        )
        self.assertEqual(len(procrun.repairs(step, changed)), 1)

    def test_merge_review_and_earned(self) -> None:
        rows = procrun.merge([], {"sid": "a", "outcome": "ok", "sha": "1"})
        rows = procrun.merge(rows, {"sid": "a", "outcome": "unused", "sha": "2"})
        self.assertEqual(rows, [{"sid": "a", "outcome": "ok", "sha": "1"}])  # never downgraded
        self.assertTrue(procrun.earned(rows, "1"))
        self.assertFalse(procrun.earned(rows, "2"))  # a new text must earn it again
        two = [
            {"sid": "b", "outcome": "failed", "sha": "1"},
            {"sid": "c", "outcome": "failed", "sha": "1"},
        ]
        self.assertTrue(procrun.review(rows + two))
        repaired = {"sid": "d", "outcome": "repaired", "sha": "1"}
        self.assertTrue(procrun.review([*two, repaired]))  # a repair is not judged
        self.assertFalse(procrun.earned([repaired], "1"))
        patched = [two[0], {**two[1], "sha": "2"}]
        self.assertFalse(procrun.review(patched))  # patched between the failures


class Signals(unittest.TestCase):
    def test_typed_skill(self) -> None:
        self.assertEqual(prompts.invoked_skill("/juno-deploy-staging now"), "deploy-staging")
        self.assertEqual(
            prompts.invoked_skill("<command-name>/juno-deploy-staging</command-name>"),
            "deploy-staging",
        )
        self.assertEqual(prompts.invoked_skill("/juno:learn"), "")
        self.assertEqual(prompts.invoked_skill("see /juno-x"), "")

    def test_skill_tool(self) -> None:
        self.assertEqual(post_tool_use.skill_slug("Skill", {"skill": "juno-deploy"}), "deploy")
        self.assertEqual(post_tool_use.skill_slug("Skill", {"skill": "other"}), "")
        self.assertEqual(post_tool_use.skill_slug("Bash", {"skill": "juno-deploy"}), "")


class Tracking(Base):
    def run_with(
        self, commands: list[tuple[str, str, bool]], sid: str, ev: str = "proc_fired"
    ) -> str:
        ledgerio.append(self.cfg, sid, {"ev": ev, "slug": "deploy"})
        return track(self.cfg, ledgerio.fold(self.cfg, sid), commands)

    def skill(self) -> str:
        with open(os.path.join(self.cfg.claude_dir, "skills", "juno-deploy", "SKILL.md")) as handle:
            return handle.read()

    def test_a_clean_run_earns_export_and_invocation(self) -> None:
        self.put("procedures/deploy.md", proc("none"))
        skillsync.reconcile(self.cfg)
        self.assertFalse(os.path.exists(os.path.join(self.cfg.claude_dir, "skills", "juno-deploy")))
        self.assertEqual(self.run_with(OK, "seg-ok-1"), "")
        skillsync.reconcile(self.cfg)
        self.assertIn("disable-model-invocation: false", self.skill())
        row = procrunio.load(self.cfg)["deploy"][0]
        self.assertEqual((row["outcome"], row["how"]), ("ok", "fired"))

    def test_a_fixed_step_is_hinted_and_does_not_earn(self) -> None:
        self.put("procedures/deploy.md", proc("user"))
        hint = self.run_with(FIXED, "seg-fix-1", "proc_used")
        self.assertIn("procedures/deploy.md step 1 failed: $ make deploy-staging", hint)
        self.assertIn("fixed by: $ make deploy-staging FORCE=1", hint)
        self.assertEqual(procrunio.load(self.cfg)["deploy"][0]["outcome"], "repaired")
        self.assertFalse(procrunio.earned(self.cfg, "deploy", proc("user")))

    def test_slash_juno_checks_reaches_the_juno_checks_procedure(self) -> None:
        self.put("procedures/juno-deploy.md", proc("user"))
        ledgerio.append(self.cfg, "seg-j-1", {"ev": "proc_used", "slug": "deploy"})  # /juno-deploy
        track(self.cfg, ledgerio.fold(self.cfg, "seg-j-1"), OK)
        self.assertEqual(procrunio.load(self.cfg)["juno-deploy"][0]["how"], "skill")

    def test_two_failures_mark_review(self) -> None:
        self.put("procedures/deploy.md", proc("test"))
        self.run_with(BROKE, "seg-bad-1", "proc_used")
        self.run_with(BROKE, "seg-bad-2")
        self.assertEqual(procrunio.reviewing(self.cfg), frozenset({"deploy"}))
        skillsync.reconcile(self.cfg)
        self.assertIn("disable-model-invocation: true", self.skill())
        self.assertIn(skillfmt.REVIEW, self.skill())
        hits = [("procedure-deploy", "procedures/deploy.md", ["deploy-staging"])]
        block = topics.render(
            DiskVault(self.cfg), hits, lambda _: True, 2000, 0, frozenset(), frozenset({"deploy"})
        )
        self.assertIn("(needs review: its last runs failed)", block)

    def test_state_file_is_private(self) -> None:
        self.put("procedures/deploy.md", proc("user"))
        self.run_with(OK, "seg-ok-2")
        self.assertEqual(oct(os.stat(procrunio.path(self.cfg)).st_mode & 0o777), "0o600")
        with open(procrunio.path(self.cfg), encoding="utf-8") as handle:
            self.assertNotIn("make", json.dumps(json.load(handle)))


class Recording(HookCase):
    def slugs(self, ev: str) -> list[str]:
        return [r["slug"] for r in self.ledger() if r.get("ev") == ev]

    def test_trigger_fire_typed_skill_and_skill_tool_are_recorded(self) -> None:
        self.write("procedures/deploy.md", proc("user"))
        self.hook(
            "user_prompt_submit",
            self.payload("UserPromptSubmit", prompt="ship it with deploy-staging now"),
        )
        self.assertEqual(self.slugs("proc_fired"), ["deploy"])
        self.hook("user_prompt_submit", self.payload("UserPromptSubmit", prompt="/juno-deploy"))
        tool = {"tool_name": "Skill", "tool_input": {"skill": "juno-deploy"}, "tool_response": {}}
        self.hook("post_tool_use", self.payload("PostToolUse", **tool))
        self.assertEqual(self.slugs("proc_used"), ["deploy", "deploy"])


class CardRewrite(CardCase):
    def test_card_run_rewrite_keeps_user_level_and_pin_and_drops_test(self) -> None:
        self.dirty()
        for was, expect in (("user", "verified: user"), ("test", "verified: user")):
            path = os.path.join(self.cfg().vault, "procedures", "release-tag.md")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            old = procfmt.procedure_text(
                "Tag a release", "2026-12-01", "abcd1234", ["Run git tag v1", "Run git push origin v1"],
                [], [], "session", was, pinned=True,
            )  # fmt: skip
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(old)
            item = {"slug": "release-tag", "title": "Tag and ship a release",
                    "steps": ["Run git tag v1.2.0", "Run git push origin v1.2.0"]}  # fmt: skip
            commands = [("git tag v1.2.0", False), ("git push origin v1.2.0", False)]
            learnio.apply(
                self.cfg(), self.seg(), json.dumps({"procedures": [item]}), "", [],
                commands=commands,
            )  # fmt: skip
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            self.assertIn(expect, text)
            self.assertIn("pinned: true", text)
            self.assertIn("origin: session", text)


class Rewrite(Base):
    def test_plain_update_keeps_verified_origin_and_pin(self) -> None:
        self.put("procedures/deploy.md", proc("user", pinned=True))
        self.ok("procedure", "--slug", "deploy", "--title", "Deploy staging",
                "--evidence", "hello there, this is the first typed prompt", *STEPS)  # fmt: skip
        text = self.get("procedures/deploy.md")
        self.assertIn("verified: user", text)
        self.assertIn("origin: session", text)
        self.assertIn("pinned: true", text)

    def test_stronger_level_wins(self) -> None:
        self.assertEqual(procfmt.stronger("user", "none"), "user")
        self.assertEqual(procfmt.stronger("user", "test"), "test")
        self.assertEqual(procfmt.stronger("", ""), "")
        self.assertEqual(procfmt.stronger("", "none"), "none")  # a card run's none is kept
        self.assertEqual(procfmt.stronger("none", ""), "none")
        self.assertEqual(procfmt.stronger("", "test"), "test")
        self.assertEqual(procfmt.rewritten("", "none"), "none")


if __name__ == "__main__":
    unittest.main()
