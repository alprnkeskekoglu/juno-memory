"""/juno:learn: the typed command is the evidence, the origin and how sure the flow is are
recorded, and a near copy of an existing procedure is refused."""

import json
import os
import unittest

from juno.adapters import ledgerio
from juno.core import procmatch, prompts
from tests.support.hooks import HookCase
from tests.test_writegate_cli import QUOTE, Base

STEPS = ("Run make deploy-staging", "Run ./scripts/smoke.sh against staging")


class Command(unittest.TestCase):
    def test_raw_and_wrapped_forms(self) -> None:
        self.assertTrue(prompts.is_learn_command("/juno:learn what I just did"))
        self.assertTrue(
            prompts.is_learn_command("<command-name>/juno:learn</command-name>\n<command-args>x")
        )
        self.assertFalse(prompts.is_learn_command("/juno:learning-path"))
        self.assertFalse(prompts.is_learn_command("can you learn this"))


class Match(unittest.TestCase):
    def test_alike_and_different(self) -> None:
        mine = ["Deploy staging", *STEPS]
        others = {
            "staging-deploy": [
                "Deploy to staging",
                "Run make deploy-staging",
                "Run ./scripts/smoke.sh",
            ],
            "release": ["Tag a release", "Run git tag v<version>", "Run git push --tags"],
        }
        self.assertEqual(procmatch.closest(mine, others)[0], "staging-deploy")  # type: ignore[index]
        self.assertIsNone(procmatch.closest(["Tag a release", "Run git tag"], {"a": mine}))


class Verb(Base):
    def learn_typed(self) -> None:
        ledgerio.append(self.cfg, self.sid, {"ev": "learn_cmd", "pid": "p-learn"})

    def test_the_typed_command_is_the_evidence(self) -> None:
        self.learn_typed()
        out = self.ok(
            "procedure", "--learn", "--slug", "deploy-staging", "--title", "Deploy staging", *STEPS
        )
        self.assertIn("procedures/deploy-staging.md", out)
        text = self.get("procedures/deploy-staging.md")
        self.assertIn("origin: session", text)
        self.assertIn("verified: user", text)
        rows = [json.loads(x) for x in open(os.path.join(self.cfg.state, "writes.jsonl"))]
        self.assertEqual(rows[-1]["evidence"], "learn p-learn")

    def test_without_the_command_it_needs_the_users_words(self) -> None:
        self.refused(
            "procedure", "--learn", "--slug", "deploy-staging", "--title", "Deploy staging", *STEPS
        )
        self.ok(
            "procedure", "--learn", "--evidence", QUOTE, "--slug", "deploy-staging",
            "--title", "Deploy staging", *STEPS,
        )  # fmt: skip

    def test_web_origin_is_not_verified(self) -> None:
        self.learn_typed()
        self.ok(
            "procedure", "--learn", "--origin", "web https://example.invalid/guide",
            "--slug", "guide-flow", "--title", "Guide flow", *STEPS,
        )  # fmt: skip
        self.assertIn("verified: none", self.get("procedures/guide-flow.md"))
        self.refused(
            "procedure",
            "--learn",
            "--origin",
            "gossip",
            "--slug",
            "x-y",
            "--title",
            "Some flow",
            *STEPS,
        )

    def test_a_near_copy_is_refused_unless_new(self) -> None:
        self.learn_typed()
        self.ok(
            "procedure", "--learn", "--slug", "deploy-staging", "--title", "Deploy staging", *STEPS
        )
        out = self.refused(
            "procedure", "--learn", "--slug", "staging-push", "--title", "Deploy to staging", *STEPS
        )
        self.assertIn("procedures/deploy-staging.md is alike", out)
        self.ok(
            "procedure",
            "--learn",
            "--new",
            "--slug",
            "staging-push",
            "--title",
            "Deploy to staging",
            *STEPS,
        )
        self.ok(
            "procedure",
            "--learn",
            "--slug",
            "deploy-staging",
            "--title",
            "Deploy staging again",
            *STEPS,
        )

    def test_reserved_slug(self) -> None:
        self.learn_typed()
        out = self.refused(
            "procedure", "--learn", "--slug", "research", "--title", "Research flow", *STEPS
        )
        self.assertIn("reserved", out)


if __name__ == "__main__":
    unittest.main()


class PromptHook(HookCase):
    def test_both_forms_are_recorded(self) -> None:
        for prompt in ("/juno:learn what I just did", "<command-name>/juno:learn</command-name>"):
            self.hook(
                "user_prompt_submit",
                self.payload("UserPromptSubmit", prompt=prompt, prompt_id="p1"),
            )
        events = [e for e in self.ledger() if e["ev"] == "learn_cmd"]
        self.assertEqual(len(events), 2)
