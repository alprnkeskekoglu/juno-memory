"""#80: a knowledge item fires when the call is about it, and reaches a session's subagents once."""

import json
import os
import unittest

from juno import config
from juno.adapters import firesio, queues
from juno.core import doctor_topics, topics, triggerprop, trigshape
from tests.support.hooks import HookCase
from tests.test_autonomy import Case

BODY = "Free space on the laptop by pruning stale cleanup targets and launch agents.\n"


def knowledge(triggers: list[str], body: str = BODY) -> str:
    head = "---\ntitle: Laptop space\nsources: [x]\ntriggers: [" + ", ".join(triggers) + "]\n---\n"
    return head + body


class Shape(unittest.TestCase):
    def test_generic_shapes(self) -> None:
        for term in ("worktrees", "prompts/", "/prompts", "disk-cleanup", "launch-agent-list"):
            self.assertTrue(trigshape.generic(term), term)

    def test_specific_shapes(self) -> None:
        for term in ("review.md", "--dry-run", "src/prompts/", "k8s", "deploy-v2", "a_b", "x y"):
            self.assertFalse(trigshape.generic(term), term)

    def test_only_knowledge_holds_a_hyphenated_name_generic(self) -> None:
        self.assertTrue(trigshape.vague("knowledge-x", "disk-cleanup"))
        self.assertFalse(trigshape.vague("procedure-x", "disk-cleanup"))
        self.assertFalse(trigshape.vague("topic-x", "disk-cleanup"))
        self.assertTrue(trigshape.vague("procedure-x", "review"))


class Carried(unittest.TestCase):
    def test_every_word_the_proposer_picks_is_carried(self) -> None:
        title = "Laptop space: launchd agents"
        body = (
            "Run `disk-cleanup.sh` weekly. The launchd agents keep stale caches; "
            "launchd restarts them. Prune caches under ~/Library/Caches/old-tool.\n"
        )
        for preset in ("none", "tr", "multi"):
            got = triggerprop.propose(title, body, preset, own="space")
            self.assertTrue(got, preset)
            self.assertEqual(triggerprop.carried(got, f"{title}\n{body}", preset), got, preset)


class Fires(HookCase):
    def call(self, tool: str, tool_input: dict[str, str], agent: str = "") -> str:
        extra = {"agent_id": agent} if agent else {}
        payload = self.payload("PreToolUse", tool_name=tool, tool_input=tool_input, **extra)
        return self.context(self.hook("pre_tool_use", payload))

    def read_file(self, path: str, agent: str = "") -> str:
        return self.call("Read", {"file_path": path}, agent)

    def bash(self, command: str, agent: str = "") -> str:
        return self.call("Bash", {"command": command}, agent)

    def fires(self) -> list[dict[str, object]]:
        path = os.path.join(self.sb.state, firesio.FIRES_FILE)
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle.read().splitlines()]
        return [r for r in rows if r["name"] == "knowledge-space"]

    def test_a_a_directory_named_like_a_plain_trigger_does_not_fire(self) -> None:
        self.write("knowledge/space.md", knowledge(["disk-cleanup", "launchd", "worktrees"]))
        self.assertNotIn("[Knowledge", self.read_file("/home/u/worktrees/K-1/repo/src/a.py"))
        self.assertEqual(self.fires(), [])

    def test_a_tool_name_in_the_body_is_no_reason(self) -> None:
        body = "Read the launch agents list, then prune stale cleanup targets.\n"
        self.write("knowledge/space.md", knowledge(["launchd", "worktrees"], body))
        self.assertNotIn("[Knowledge", self.read_file("/home/u/worktrees/K-1/repo/src/a.py"))
        self.assertNotIn("[Knowledge", self.bash("ls /home/u/worktrees/K-1"))

    def test_path_words_are_not_judged(self) -> None:
        # A path tool has no command words, so only a specific trigger fires it.
        self.write("knowledge/space.md", knowledge(["worktrees"]))
        self.assertNotIn("[Knowledge", self.read_file("/home/u/worktrees/cleanup/a.py"))

    def test_b_a_call_that_shares_a_body_word_fires(self) -> None:
        self.write("knowledge/space.md", knowledge(["disk-cleanup", "launchd", "worktrees"]))
        got = self.bash("grep -rn cleanup /home/u/worktrees/K-1/repo/src/a.py")
        self.assertIn("[Knowledge", got)

    def test_c_a_bare_directory_trigger_needs_a_shared_word(self) -> None:
        self.write("knowledge/space.md", knowledge(["prompts/"]))
        self.assertNotIn("[Knowledge", self.bash("cat prompts/foo.md"))
        self.assertIn("[Knowledge", self.bash("grep -n cleanup prompts/foo.md"))

    def test_d_a_file_name_trigger_fires_alone(self) -> None:
        self.write("knowledge/space.md", knowledge(["review.md"]))
        self.assertIn("[Knowledge", self.read_file("/home/u/repo/docs/review.md"))

    def test_a_two_segment_path_trigger_fires_alone(self) -> None:
        self.write("knowledge/space.md", knowledge(["src/prompts/"]))
        self.assertIn("[Knowledge", self.read_file("/home/u/repo/src/prompts/a.md"))

    def test_its_own_hyphenated_name_alone_no_longer_fires(self) -> None:
        # The price of #80: a hyphenated name of letters is generic for knowledge.
        self.write("knowledge/space.md", knowledge(["disk-cleanup"]))
        self.assertNotIn("[Knowledge", self.bash("disk-cleanup --dry-run"))
        self.assertIn("[Knowledge", self.bash("disk-cleanup --prune stale"))

    def test_e_main_and_three_subagents_get_it_at_most_twice(self) -> None:
        self.write("knowledge/space.md", knowledge(["review.md"]))
        path = "/home/u/repo/docs/review.md"
        got = [self.read_file(path, a) for a in ("", "a1", "a2", "a3")]
        self.assertEqual(sum("[Knowledge" in g for g in got), 2)
        self.assertEqual(len(self.fires()), 2)

    def test_a_subagent_still_gets_it_after_main(self) -> None:
        self.write("knowledge/space.md", knowledge(["review.md"]))
        path = "/home/u/repo/docs/review.md"
        self.assertIn("[Knowledge", self.read_file(path))
        self.assertIn("[Knowledge", self.read_file(path, "a1"))
        self.assertNotIn("[Knowledge", self.read_file(path, "a2"))

    def test_a_topic_rule_keeps_its_plain_path_match(self) -> None:
        rule = '- 2026-01-01 · Keep the worktrees under one folder · src: user abcd1234 · "q"\n'
        self.write("rules/topics/space.md", "triggers: worktrees\n" + rule)
        self.assertIn("worktrees under one folder", self.read_file("/home/u/worktrees/a.py"))


class Narrow(HookCase):
    def cfg(self) -> config.Config:
        return config.load(dict(self.env))

    def fire(self, name: str, *triggers: str) -> None:
        firesio.record(self.cfg(), name, ", ".join(triggers), sid="s1")

    def test_g_every_weak_trigger_leaves_the_hint(self) -> None:
        self.write("knowledge/space.md", knowledge(["review", "approve", "yapma", "space.sh"]))
        for triggers in (("review",), ("review", "approve"), ("yapma",), ("space.sh", "review")):
            self.fire("knowledge-space", *triggers)
        weak = firesio.weak_triggers(self.cfg(), "knowledge-space")
        self.assertEqual(weak, {"review", "approve", "yapma"})
        cmd = doctor_topics.narrow_command("knowledge-space", "review", self.read, "none", weak)
        self.assertIn("--set space.sh ", cmd)
        for word in ("review", "approve", "yapma"):
            self.assertNotIn(word, cmd.split("--set", 1)[1].split("--evidence")[0])

    def test_no_hint_when_every_trigger_fired_weakly(self) -> None:
        self.write("knowledge/space.md", knowledge(["review", "approve"]))
        self.fire("knowledge-space", "review")
        self.fire("knowledge-space", "approve")
        weak = firesio.weak_triggers(self.cfg(), "knowledge-space")
        self.assertEqual(
            doctor_topics.narrow_command("knowledge-space", "review", self.read, "none", weak), ""
        )

    def test_a_pitfall_hint_still_drops_only_the_top_trigger(self) -> None:
        line = "- Use the lease flag · triggers: lease, force, --force-with-lease · x; segment abcd1234 · 2026-01-01"
        self.write("pitfalls.md", "# Pitfalls\n\n" + line + "\n")
        name = topics.pitfall_name("Use the lease flag")
        cmd = doctor_topics.narrow_command(name, "lease", self.read, "none", {"lease", "force"})
        self.assertIn("triggers: force, --force-with-lease", cmd)


class AutoAccept(Case):
    def test_a_queued_word_the_item_lacks_is_not_written_by_itself(self) -> None:
        self.write("knowledge/space.md", "---\ntitle: Laptop space\nsources: [x]\n---\n" + BODY)
        mixed = self.triggers_item("knowledge/space.md", ("launch", "onaylamadan"))
        self.seed(queues.RULES, mixed)
        self.start()
        self.assertIn("triggers: [launch]", self.read("knowledge/space.md"))

    def test_only_words_the_item_lacks_stay_for_the_user(self) -> None:
        self.write("knowledge/space.md", "---\ntitle: Laptop space\nsources: [x]\n---\n" + BODY)
        item = self.triggers_item("knowledge/space.md", ("onaylamadan",))
        self.seed(queues.RULES, item)
        self.start()
        self.assertNotIn("triggers:", self.read("knowledge/space.md"))
        self.assertEqual(self.statuses(queues.RULES)[str(item["id"])], "pending")


if __name__ == "__main__":
    unittest.main()
