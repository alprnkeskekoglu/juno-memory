"""Phase 2: a procedure carries when it applies, its pitfalls and how to check it worked."""

import argparse
import contextlib
import io
import json
import unittest

from juno.adapters import learnio, ledgerio
from juno.adapters.vaultview import DiskVault
from juno.cmd import procedures
from juno.core import procfmt, topics
from tests.support.cardcase import CardCase
from tests.test_writegate_cli import Base

STEPS = ["Run make deploy-staging", "Run ./scripts/smoke.sh against staging"]


class Format(unittest.TestCase):
    def test_legacy_shape_is_kept_without_extras(self) -> None:
        text = procfmt.procedure_text("Deploy", "2026-12-09", "abcd1234", STEPS, [], [])
        self.assertNotIn("## Steps", text)
        self.assertIn("1. Run make deploy-staging", text)

    def test_sections_and_when(self) -> None:
        text = procfmt.procedure_text(
            "Deploy", "2026-12-09", "abcd1234", STEPS, [], [],
            when="Deploying a service to staging after a merge",
            pitfalls=["Run the migration first: the new code reads the new column"],
            checks=["The health endpoint returns ok"],
        )  # fmt: skip
        self.assertIn("when: Deploying a service to staging after a merge", text)
        self.assertIn("## Steps\n\n1. Run make deploy-staging", text)
        self.assertEqual(procfmt.section(text, "Verification"), ["The health endpoint returns ok"])
        self.assertEqual(len(procfmt.section(text, "Pitfalls")), 1)


class Injection(Base):
    def test_block_has_steps_then_the_first_check(self) -> None:
        text = procfmt.procedure_text(
            "Deploy", "2026-12-09", "abcd1234", STEPS, ["deploy-staging"], [],
            pitfalls=["Never skip the smoke test: it catches a bad config"],
            checks=["The health endpoint returns ok"],
        )  # fmt: skip
        self.put("procedures/deploy.md", text)
        block = topics.procedure_block(DiskVault(self.cfg), "procedures/deploy.md")
        self.assertIn("2. Run ./scripts/smoke.sh against staging", block)
        self.assertIn("Check: The health endpoint returns ok", block)
        self.assertNotIn("Never skip", block)


class Verb(Base):
    def test_options_reach_the_file_and_are_checked(self) -> None:
        ledgerio.append(self.cfg, self.sid, {"ev": "learn_cmd", "pid": "p1"})
        self.ok(
            "procedure", "--learn", "--slug", "deploy-staging", "--title", "Deploy staging",
            "--when", "Deploying a service to staging after a merge",
            "--pitfall", "Run the migration first: the new code reads the new column",
            "--verify", "The health endpoint returns ok", *STEPS,
        )  # fmt: skip
        text = self.get("procedures/deploy-staging.md")
        self.assertIn("## Pitfalls", text)
        self.assertIn("- The health endpoint returns ok", text)
        self.refused(
            "procedure", "--learn", "--slug", "deploy-two", "--title", "Deploy two", "--new",
            "--when", "too short", *STEPS,
        )  # fmt: skip


class CardRun(CardCase):
    def test_card_run_writes_the_sections(self) -> None:
        self.dirty()
        item = {
            "slug": "release-tag", "title": "Tag and ship a release",
            "steps": ["Run git tag v1.2.0", "Run git push origin v1.2.0"],
            "when": "Shipping a tagged release of the service",
            "pitfalls": ["Push the tag, not only the branch: CI builds on tags"],
            "verification": ["The release workflow turns green"],
        }  # fmt: skip
        raw = json.dumps({"procedures": [item]})
        digest = "Commands: git tag v1.2.0 ; git push origin v1.2.0\n"
        sections = learnio.apply(self.cfg(), self.seg(), raw, digest, [])[1]
        self.assertEqual(sections["procedures"], "ok")
        text = self.read("procedures/release-tag.md")
        self.assertIn("when: Shipping a tagged release", text)
        self.assertIn("- Push the tag, not only the branch", text)

    def test_card_run_without_a_passing_check_writes_verified_none(self) -> None:
        self.dirty()
        item = {
            "slug": "release-tag", "title": "Tag and ship a release",
            "steps": ["Run git tag v1.2.0", "Run git push origin v1.2.0"],
        }  # fmt: skip
        raw = json.dumps({"procedures": [item]})
        digest = "Commands: git tag v1.2.0 ; git push origin v1.2.0\n"
        learnio.apply(self.cfg(), self.seg(), raw, digest, [])
        self.assertIn("verified: none", self.read("procedures/release-tag.md"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            procedures.show(self.cfg(), argparse.Namespace(json=False))
        self.assertIn("procedures/release-tag.md · active · verified none · 0 ok", out.getvalue())


if __name__ == "__main__":
    unittest.main()
