"""#82: copies of one flow are alike despite path, placeholder and id noise; different flows are
not. All fixtures are synthetic."""

import json
import os
import unittest

from juno.adapters import learnio, ledgerio
from juno.core import procfmt, procmatch, writegate
from tests.support.cardcase import CardCase
from tests.test_writegate_cli import Base

# Flow A: one six-step review queue, saved four times in four wordings.
FLOW_A = {
    "queue-review": [
        "Run python3 /abs/home/tools/scripts/queue.py start --session <session-id>",
        "Run queue.py review-start <run_id>",
        "Run queue.py after-review <run_id> to record the verdict",
        "Run queue.py payload <run_id> to get the cost line",
        "Run queue.py post <run_id>",
        "Run queue.py finish <run_id>",
    ],
    "review-queue-flow": [
        "Run python3 scripts/queue.py start --session <session id>",
        "Run queue.py review-start 20261214093055123",
        "Run queue.py after-review <run-id> and write down the outcome",
        "Run queue.py payload <run-id> for cost and metrics",
        "Run queue.py post <run-id> once the payload looks right",
        "Run queue.py finish <run-id> to close the round",
    ],
    "queue-round": [
        "Start the round: `python3 scripts/queue.py start --session <sid>`",
        "Open the first item with `queue.py review-start <run>`",
        "Record it with `queue.py after-review <run>`",
        "Build the payload: `queue.py payload <run>`",
        "Send it: `queue.py post <run>`",
        "Close the round with `queue.py finish <run>`",
    ],
    "review-round-tool": [
        "Run python3 ~/work/tools/scripts/queue.py start --session 7f3a9c2e1b4d",
        "Run queue.py review-start <id> on the next item",
        "Run queue.py after-review <id>",
        "Run queue.py payload <id>, then read the cost line",
        "Run queue.py post <id>",
        "Run queue.py finish <id> and report usage",
    ],
}
RELEASE = [
    "Run python3 scripts/release.py bump <version>",
    "Run python3 scripts/release.py notes <version>",
    "Run git tag v<version>",
    "Run git push origin --tags",
]


def proc(title: str, steps: list[str], repos: list[str], triggers: list[str]) -> str:
    return procfmt.procedure_text(
        title, "2026-12-14", "abcd1234", steps, triggers, repos, "session", "user"
    )


class Normalise(unittest.TestCase):
    def test_ac1_path_placeholder_and_id_noise_is_alike(self) -> None:
        a = [
            "Tool flow",
            "Run python3 /abs/path/scripts/tool.py start --session <session-id>",
            "Run tool.py review <run_id>",
            "Run tool.py finish <run_id>",
        ]
        b = [
            "Tool flow",
            "Run python3 scripts/tool.py start --session <session id>",
            "Run tool.py review 412345678901 to check it",
            "Run tool.py finish <run-id> for the metrics",
        ]
        self.assertGreaterEqual(procmatch.similarity(a, b), procmatch.SAME)

    def test_ac5_literal_ids_leave_the_word_set(self) -> None:
        got = procmatch.words(["Run tool.py review 412345678901 for PROJ-123 at 3f9a2c7d1e"])
        self.assertTrue({"tool.py", "review"} <= got)
        for gone in ("412345678901", "proj-123", "3f9a2c7d1e"):
            self.assertNotIn(gone, got)

    def test_ports_versions_and_interpreters_stay(self) -> None:
        got = procmatch.words(["Run python3 serve.py --port 8080 for v1.2.3 in 2026"])
        self.assertTrue({"python3", "8080", "v1.2.3", "2026"} <= got)

    def test_a_shell_redirect_is_no_placeholder(self) -> None:
        self.assertIn("out.log", procmatch.words(["Run make build > out.log 2>&1"]))
        self.assertEqual(procmatch.words(["<run_id>"]), set())

    def test_skeleton_reads_prose_and_backticks(self) -> None:
        self.assertEqual(
            procmatch.skeleton(FLOW_A["queue-review"])[:2],
            ["queue.py start", "queue.py review-start"],
        )
        self.assertEqual(
            procmatch.skeleton(FLOW_A["queue-round"]), procmatch.skeleton(FLOW_A["queue-review"])
        )
        self.assertEqual(
            procmatch.skeleton(["Run assemble.sh to produce out/a.mp4"]), ["assemble.sh"]
        )

    def test_a_short_or_partial_skeleton_is_not_alike(self) -> None:
        two = procmatch.skeleton(["Run `git tag v<version>`", "Run `git push --tags`"])
        self.assertEqual(two, ["git tag", "git push"])
        self.assertEqual(procmatch.skeleton_score(two, two), 0.0)
        whole = procmatch.skeleton(FLOW_A["queue-review"])
        self.assertLess(procmatch.skeleton_score(whole, whole[:3]), procmatch.SKELETON)

    def test_the_repo_and_trigger_signal_needs_both_and_a_specific_trigger(self) -> None:
        a = procmatch.Proc(["x"], ["tool"], ["queue.py", "review"])
        self.assertTrue(procmatch.kin(a, procmatch.Proc(["y"], ["tool"], ["queue.py"])))
        self.assertFalse(procmatch.kin(a, procmatch.Proc(["y"], ["tool"], ["review"])))
        self.assertFalse(procmatch.kin(a, procmatch.Proc(["y"], ["other"], ["queue.py"])))
        self.assertFalse(
            procmatch.kin(procmatch.Proc(["x"], [], ["q.py"]), procmatch.Proc(["y"], [], ["q.py"]))
        )


class Merges(Base):
    def seed(self) -> None:
        for slug, steps in FLOW_A.items():
            self.put(
                f"procedures/{slug}.md", proc(f"Review queue {slug}", steps, ["tool"], ["/review"])
            )

    def test_ac2_every_flow_a_pair_is_listed(self) -> None:
        self.seed()
        out = self.ok("procedures", "merges")
        slugs = sorted(FLOW_A)
        for i, one in enumerate(slugs):
            for two in slugs[i + 1 :]:
                self.assertTrue(
                    f"procedures/{one}.md ~ procedures/{two}.md" in out
                    or f"procedures/{two}.md ~ procedures/{one}.md" in out,
                    f"{one} ~ {two} missing:\n{out}",
                )
        self.assertEqual(out.count(" ~ "), 6)

    def test_the_commands_alone_catch_every_flow_a_pair(self) -> None:
        for slug, steps in FLOW_A.items():
            self.put(f"procedures/{slug}.md", proc(f"Flow {slug}", steps, [], []))
        out = self.ok("procedures", "merges")
        self.assertEqual(out.count("the same commands in order"), 6, out)

    def test_ac4_a_release_flow_in_the_same_repo_is_not_listed(self) -> None:
        self.put(
            "procedures/queue-review.md",
            proc("Review queue", FLOW_A["queue-review"], ["tool"], ["/review", "tool-ship"]),
        )
        self.put(
            "procedures/release.md",
            proc("Ship a release", RELEASE, ["tool"], ["/review", "tool-ship"]),
        )
        self.assertIn("no procedures alike enough to merge", self.ok("procedures", "merges"))

    def test_an_archived_copy_is_not_listed(self) -> None:
        self.seed()
        old = self.get("procedures/queue-round.md")
        self.put("procedures/queue-round.md", writegate.set_field(old, "status", "archived"))
        self.assertNotIn("queue-round", self.ok("procedures", "merges"))


class Verb(Base):
    def test_ac3_a_skeleton_copy_is_refused_naming_the_slug(self) -> None:
        ledgerio.append(self.cfg, self.sid, {"ev": "learn_cmd", "pid": "p-learn"})
        self.put(
            "procedures/queue-review.md",
            proc("Review queue", FLOW_A["queue-review"], ["tool"], ["/review"]),
        )
        steps = FLOW_A["queue-round"]
        out = self.refused(
            "procedure", "--learn", "--slug", "round-two", "--title", "Work a review round",
            "--repos", "tool", "--triggers", "/review", *steps,
        )  # fmt: skip
        self.assertIn("procedures/queue-review.md is alike", out)
        self.assertIn("--slug queue-review", out)
        self.ok(
            "procedure", "--learn", "--new", "--slug", "round-two", "--title", "Work a review round",
            *steps,
        )  # fmt: skip


class CardRun(CardCase):
    DIGEST = (
        "Commands: python3 scripts/queue.py start ; queue.py review-start r1 ; queue.py finish r1\n"
    )

    def card(self, slug: str, title: str, steps: list[str]) -> dict[str, str]:
        item = {"slug": slug, "title": title, "steps": steps, "repos": [], "triggers": ["queue.py"]}
        raw = json.dumps({"procedures": [item]})
        return learnio.apply(self.cfg(), self.seg(), raw, self.DIGEST, [])[1]

    def test_a_word_copy_under_a_new_slug_updates_the_existing_one(self) -> None:
        self.dirty()
        self.write(
            "procedures/queue-review.md",
            proc("Review queue round", FLOW_A["queue-review"], [], ["queue.py"]),
        )
        steps = [s.replace("<run_id>", "<run-id>") for s in FLOW_A["queue-review"]]
        steps[0] = "Run python3 scripts/queue.py start --session <session-id>"
        self.assertEqual(
            self.card("queue-review-two", "Review queue round", steps)["procedures"], "ok"
        )
        self.assertFalse(os.path.exists(self.vp("procedures/queue-review-two.md")))
        self.assertIn("scripts/queue.py start", self.read("procedures/queue-review.md"))

    def test_a_command_only_match_is_dropped_not_overwritten(self) -> None:
        self.dirty()
        before = proc("Review queue round", FLOW_A["queue-review"], [], ["queue.py"])
        self.write("procedures/queue-review.md", before)
        self.card("queue-round", "Work a queue round", FLOW_A["queue-round"])
        self.assertFalse(os.path.exists(self.vp("procedures/queue-round.md")))
        self.assertEqual(self.read("procedures/queue-review.md"), before)


if __name__ == "__main__":
    unittest.main()
