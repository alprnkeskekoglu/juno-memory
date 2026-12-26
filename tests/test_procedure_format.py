"""Phase 2: a procedure carries when it applies, its pitfalls and how to check it worked."""

import argparse
import contextlib
import io
import json
import re
import unittest

from juno.adapters import learnio, ledgerio
from juno.adapters.vaultview import DiskVault
from juno.cmd import procedures
from juno.core import procfmt, procids, topics
from tests.support import procflows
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


ID_STEPS = (
    "tool start RUN-202601010000 --build-id 4711000042 --commit 9f8e7d6c5b4a",
    "tool watch RUN-202601010000 RUN-202601010001 --build-id 4711000042 ABC-42",
    "tool diff RUN-202601010000 RUN-202601010001 --commit 9f8e7d6c5b4a ABC-42",
)


class Placeholders(unittest.TestCase):
    """#92: the names a repeated id gets are stable, lowercase and never shared."""

    def test_names_are_stable_and_lowercase(self) -> None:
        ids = procids.repeated(ID_STEPS)
        self.assertEqual(ids, procids.repeated(list(ID_STEPS)))
        self.assertEqual(
            list(ids.values()), ["<run-id>", "<build-id>", "<commit>", "<run-id-2>", "<ticket>"]
        )
        self.assertTrue(all(re.fullmatch(r"<[a-z][a-z0-9-]*>", n) for n in ids.values()))

    def test_a_name_the_steps_already_use_is_not_reused(self) -> None:
        steps = ["tool start <run-id>", "tool open ABC-202601010000", "tool close ABC-202601010000"]
        self.assertEqual(procids.repeated(steps), {"ABC-202601010000": "<run-id-2>"})

    def test_restore_gives_the_literal_steps_back(self) -> None:
        steps, ids = procids.generalised(ID_STEPS)
        self.assertNotEqual(steps, list(ID_STEPS))
        self.assertEqual([procids.restore(s, ids) for s in steps], list(ID_STEPS))

    def test_an_id_repeated_inside_one_step_only_stays(self) -> None:
        steps = ["cp /tmp/RUN-202601010000/a /tmp/RUN-202601010000/b", "tool finish now"]
        self.assertEqual(procids.repeated(steps), {})

    def test_a_quoted_message_does_not_name_the_id(self) -> None:
        steps = ["git commit --message 'ABC-42 fix rounding'", "git push origin feature/ABC-42"]
        self.assertEqual(procids.repeated(steps), {"ABC-42": "<ticket>"})

    def test_a_longer_key_is_not_replaced_inside(self) -> None:
        ids = procids.repeated(["open ABC-1", "close ABC-1"])
        self.assertEqual(
            procids.substitute("open ABC-1 then ABC-12", ids), "open <ticket> then ABC-12"
        )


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
        procflows.seen_before(self.cfg(), item)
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
        procflows.seen_before(self.cfg(), item)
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
