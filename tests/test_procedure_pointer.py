"""#72: a fired procedure whose exported skill the model may call points to that skill."""

import os
import re

from juno import config
from juno.adapters import ledgerio, procrunio, skillsync
from juno.core import procfmt, skillfmt
from tests.support.hooks import HookCase
from tests.support.procflows import track
from tests.test_writegate_cli import Base

STEPS = ["Run `make deploy-staging`", "Run `./scripts/smoke.sh` against staging"]
STEP_LINE = re.compile(r"^\d+\. ", re.M)


def proc(verified: str, title: str = "Deploy staging") -> str:
    return procfmt.procedure_text(
        title, "2026-12-09", "abcd1234", STEPS, ["deploy-staging"], [], "session", verified,
        when="Deploying a service to staging after a merge",
    )  # fmt: skip


class Pointer(HookCase):
    def cfg(self) -> config.Config:
        return config.load(self.env)

    def fire(self, agent: str = "") -> str:
        extra = {"agent_id": agent} if agent else {}
        payload = self.payload(
            "PreToolUse", tool_name="Bash", tool_input={"command": "make deploy-staging"}, **extra
        )
        return self.context(self.hook("pre_tool_use", payload))

    def exported(self, verified: str) -> None:
        self.write("procedures/deploy.md", proc(verified))
        skillsync.reconcile(self.cfg())

    def test_an_invocable_skill_replaces_the_steps(self) -> None:
        self.exported("test")
        block = self.fire()
        self.assertIn("[Procedure · procedures/deploy.md] Deploy staging", block)
        self.assertIn("juno-deploy", block)
        self.assertIn("Skill tool", block)
        self.assertIsNone(STEP_LINE.search(block), block)

    def test_a_skill_the_model_may_not_call_keeps_the_steps(self) -> None:
        self.exported("user")  # exported, but only on /juno-deploy until a clean run earns it
        block = self.fire()
        self.assertIn("1. Run `make deploy-staging`", block)
        self.assertNotIn("Skill tool", block)

    def test_an_unexported_procedure_keeps_the_steps(self) -> None:
        self.exported("none")
        self.assertIn("1. Run `make deploy-staging`", self.fire())

    def test_a_subagent_gets_the_steps(self) -> None:
        self.exported("test")
        block = self.fire("a1")
        self.assertIn("1. Run `make deploy-staging`", block)
        self.assertNotIn("Skill tool", block)

    def test_a_skill_behind_the_procedure_text_keeps_the_steps(self) -> None:
        self.exported("test")
        self.write("procedures/deploy.md", proc("test", "Deploy staging now"))  # not synced yet
        block = self.fire()
        self.assertIn("1. Run `make deploy-staging`", block)

    def test_a_procedure_in_review_keeps_the_steps(self) -> None:
        self.exported("test")  # the skill on disk still says the model may call it
        cfg = self.cfg()
        sha = skillfmt.sha(proc("test"))
        bad = [{"sid": s, "t": 1.0, "outcome": "failed", "sha": sha} for s in "ab"]
        procrunio.save(cfg, runs={"deploy": bad})
        block = self.fire()
        self.assertIn("(needs review: its last runs failed)", block)
        self.assertIn("1. Run `make deploy-staging`", block)
        self.assertNotIn("Skill tool", block)

    def test_a_missing_skill_folder_keeps_the_steps(self) -> None:
        self.exported("test")
        cfg = self.cfg()
        os.remove(skillsync.skill_file(cfg, "deploy"))
        self.assertIn("1. Run `make deploy-staging`", self.fire())


class Tracked(Base):
    def test_a_fired_procedure_called_as_a_skill_is_a_skill_run(self) -> None:
        self.put("procedures/deploy.md", proc("test"))
        ledgerio.append(self.cfg, "seg-p-1", {"ev": "proc_fired", "slug": "deploy"})
        ledgerio.append(self.cfg, "seg-p-1", {"ev": "proc_used", "slug": "deploy"})
        commands = [(c, c, False) for c in ("make deploy-staging", "./scripts/smoke.sh")]
        track(self.cfg, ledgerio.fold(self.cfg, "seg-p-1"), commands)
        row = procrunio.load(self.cfg)["deploy"][0]
        self.assertEqual((row["outcome"], row["how"]), ("ok", "skill"))
