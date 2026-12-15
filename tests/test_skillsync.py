"""Phase 3: procedures become Claude Code skills under <claude_dir>/skills/juno-<slug>/."""

import os
import unittest

from juno.adapters import ledgerio, skillsync
from juno.core import procfmt, procverify, skillfmt
from juno.handlers import pre_tool_use
from tests.test_writegate_cli import Base

STEPS = ["Run make deploy-staging", "Run ./scripts/smoke.sh against staging"]


def proc(verified: str, **extra: object) -> str:
    return procfmt.procedure_text(
        "Deploy staging", "2026-12-09", "abcd1234", STEPS, [], [], "session", verified,
        when="Deploying a service to staging after a merge", **extra,  # type: ignore[arg-type]
    )  # fmt: skip


class Render(unittest.TestCase):
    def test_front_matter_and_body(self) -> None:
        text = skillfmt.render("deploy", "procedures/deploy.md", proc("user"), False)
        self.assertTrue(text.startswith("---\nname: juno-deploy\n"))
        self.assertIn('description: "Use when deploying a service to staging', text)
        self.assertIn("disable-model-invocation: true", text)
        self.assertIn(f"juno-sha256: {skillfmt.sha(proc('user'))}", text)
        self.assertIn("## Steps\n\n1. Run make deploy-staging", text)
        self.assertNotIn("allowed-tools", text)

    def test_when_line_is_followed_by_a_blank_line(self) -> None:
        text = skillfmt.render("deploy", "procedures/deploy.md", proc("user"), False)
        self.assertIn("after a merge\n\n## Steps", text)

    def test_no_doubled_prefix(self) -> None:
        self.assertEqual(skillfmt.skill_name("juno-checks"), "juno-checks")
        self.assertEqual(skillfmt.skill_name("deploy"), "juno-deploy")
        self.assertEqual(skillfmt.skill_name("juno-checks", {"checks"}), "juno-juno-checks")
        self.assertEqual(skillfmt.slug_of("checks", {"juno-checks"}), "juno-checks")
        self.assertEqual(skillfmt.slug_of("checks", {"checks", "juno-checks"}), "checks")

    def test_repo_suffix_and_cut(self) -> None:
        fields = {"title": "T" * 300, "repos": "[billing]"}
        self.assertEqual(len(skillfmt.description(fields, 200)), 200)
        self.assertEqual(
            skillfmt.description({"title": "Ship", "repos": ["b"]}, 200), "Ship (repo b)."
        )

    def test_trigger_first(self) -> None:
        fields = {
            "title": "Deploy the app",
            "when": "When the user asks to deploy",
            "repos": ["app"],
        }
        text = skillfmt.description(fields, 200)
        self.assertEqual(text, "Use when the user asks to deploy. Deploy the app (repo app).")
        fields = {"title": "Tag a release", "when": "Use when QA signed off the build"}
        self.assertEqual(
            skillfmt.description(fields, 200), "Use when QA signed off the build. Tag a release."
        )
        long = {"title": "Deploy", "when": "When " + "x" * 300}
        self.assertTrue(skillfmt.description(long, 200).startswith("Use when xxx"))


class Tested(unittest.TestCase):
    def test_only_its_own_check_after_the_last_failure(self) -> None:
        steps = ["Run make build", "Run pytest tests/unit"]
        ok = [("pytest tests/unit", True), ("make build", False), ("pytest tests/unit", False)]
        self.assertTrue(procverify.tested(steps, [], ok))
        self.assertFalse(procverify.tested(steps, [], [("pytest tests/other", False)]))
        self.assertFalse(
            procverify.tested(steps, [], [("pytest tests/unit", False), ("make build", True)])
        )


class Sync(Base):
    def skill(self, slug: str) -> str:
        return os.path.join(self.cfg.claude_dir, "skills", f"juno-{slug}", "SKILL.md")

    def test_verified_procedures_are_exported_and_unverified_are_not(self) -> None:
        self.put("procedures/deploy.md", proc("user"))
        self.put("procedures/tested.md", proc("test"))
        self.put("procedures/fromweb.md", proc("none"))
        report = skillsync.reconcile(self.cfg)
        self.assertEqual(sorted(report.written), ["deploy", "tested"])
        with open(self.skill("tested"), encoding="utf-8") as handle:
            self.assertIn("disable-model-invocation: false", handle.read())
        self.assertFalse(os.path.exists(self.skill("fromweb")))

    def test_a_learn_write_exports_and_undo_removes(self) -> None:
        ledgerio.append(self.cfg, self.sid, {"ev": "learn_cmd", "pid": "p1"})
        out = self.ok(
            "procedure", "--learn", "--slug", "deploy-staging", "--title", "Deploy staging", *STEPS
        )
        self.assertTrue(os.path.exists(self.skill("deploy-staging")))
        self.ok("undo", self.wid(out))
        self.assertFalse(os.path.exists(self.skill("deploy-staging")))

    def test_an_exported_skill_carries_placeholders_for_a_repeated_id(self) -> None:
        ledgerio.append(self.cfg, self.sid, {"ev": "learn_cmd", "pid": "p1"})
        run = "RUN-202601010000"
        out = self.ok(
            "procedure", "--learn", "--slug", "nightly-run", "--title", "Run a nightly flow",
            "--verify", f"tool status {run} says done",
            "python3 ./scripts/start.py --kind nightly", f"tool check {run} --final",
            f"tool export {run} --out /tmp/{run}/report.json",
        )  # fmt: skip
        self.assertIn("written as <run-id>", out)
        with open(self.skill("nightly-run"), encoding="utf-8") as handle:
            body = handle.read()
        self.assertIn("2. tool check <run-id> --final", body)
        self.assertIn("--out /tmp/<run-id>/report.json", body)
        self.assertIn("- tool status <run-id> says done", body)
        self.assertIn("1. python3 ./scripts/start.py --kind nightly", body)
        self.assertNotIn(run, body)

    def test_a_folder_juno_did_not_write_is_left_alone(self) -> None:
        os.makedirs(os.path.dirname(self.skill("deploy")))
        with open(self.skill("deploy"), "w", encoding="utf-8") as handle:
            handle.write("mine")
        self.put("procedures/deploy.md", proc("user"))
        self.assertEqual(skillsync.reconcile(self.cfg).skipped, ["deploy"])
        with open(self.skill("deploy"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "mine")

    def test_drift_is_backed_up_and_regenerated(self) -> None:
        self.put("procedures/deploy.md", proc("user"))
        skillsync.reconcile(self.cfg)
        with open(self.skill("deploy"), "a", encoding="utf-8") as handle:
            handle.write("\nhand edit\n")
        skillsync.reconcile(self.cfg)  # the sha differs even though the source did not change
        self.assertTrue(os.listdir(os.path.join(self.cfg.state, "backups", "skills")))

    def test_export_off_removes_owned_skills(self) -> None:
        self.put("procedures/deploy.md", proc("user"))
        skillsync.reconcile(self.cfg)
        self.set_config("[skills]\nexport = false\n")
        self.assertEqual(skillsync.reconcile(self.cfg).removed, ["deploy"])
        self.assertFalse(os.path.exists(os.path.dirname(self.skill("deploy"))))

    def test_a_juno_slug_is_not_prefixed_twice_and_an_old_folder_moves(self) -> None:
        self.put("procedures/juno-checks.md", proc("user"))
        old = os.path.join(self.cfg.claude_dir, "skills", "juno-juno-checks", "SKILL.md")
        os.makedirs(os.path.dirname(old))
        with open(old, "w", encoding="utf-8") as handle:
            handle.write("old")
        data = skillsync.load(self.cfg)
        data["skills"]["juno-checks"] = {"sha": skillfmt.sha("old"), "t": 1.0}  # before the rename
        skillsync.save(self.cfg, data)
        skillsync.reconcile(self.cfg)
        new = os.path.join(self.cfg.claude_dir, "skills", "juno-checks", "SKILL.md")
        with open(new, encoding="utf-8") as handle:
            self.assertIn("name: juno-checks\n", handle.read())
        self.assertFalse(os.path.exists(os.path.dirname(old)))
        self.assertTrue(skillsync.owns(self.cfg, new))
        self.assertFalse(skillsync.owns(self.cfg, old))

    def test_cap_and_pinned_first(self) -> None:
        self.set_config("[skills]\nmax_exported = 1\n")
        self.put("procedures/new.md", proc("user").replace("2026-12-09", "2026-12-10"))
        self.put(
            "procedures/old.md",
            proc("user").replace("verified: user", "verified: user\npinned: true"),
        )
        self.assertEqual(skillsync.reconcile(self.cfg).written, ["old"])

    def test_edit_of_a_generated_skill_is_denied(self) -> None:
        self.put("procedures/deploy.md", proc("user"))
        skillsync.reconcile(self.cfg)
        payload = {
            "tool_name": "Edit",
            "tool_input": {"file_path": self.skill("deploy")},
            "cwd": "/",
        }
        refusal = pre_tool_use.vault_refusal(self.cfg, payload)
        self.assertIsNotNone(refusal)
        self.assertIn("generated from a procedure", str(refusal))


if __name__ == "__main__":
    unittest.main()
