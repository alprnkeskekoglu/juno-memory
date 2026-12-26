"""Issue #40: a pitfall does not over-fire on a lone hyphenated word, a bare system directory or a
tool executable, a subagent does not repeat what main received, and fires are logged with context."""

import json
import os
import time
import unittest

from juno import config
from juno.adapters import firesio
from juno.core import bashview, topics
from tests.support.hooks import SID
from tests.test_topics import PITFALL, Base

THRESHOLD = 300


def fires(command: str, triggers: list[str]) -> bool:
    text, execs = bashview.bash_view(command)
    entry = ["pitfall-a", "pitfalls.md", triggers, "fix", "ev; segment abcd1234"]
    return bool(
        topics.matches(
            [entry], text, "none", execs, topics.tool_parts("Bash", {"command": command})[2]
        )
    )


class Firing(unittest.TestCase):
    def test_criterion_1_lone_hyphenated_word_needs_a_second_trigger(self) -> None:
        self.assertFalse(fires("run foo-bar now", ["foo-bar", "baz"]))
        self.assertTrue(fires("run foo-bar baz now", ["foo-bar", "baz"]))

    def test_lone_hyphenated_word_does_not_fire_as_the_executable(self) -> None:
        self.assertFalse(fires("foo-bar --go", ["foo-bar", "baz"]))
        self.assertTrue(fires("foo-bar --go baz", ["foo-bar", "baz"]))

    def test_lone_hyphenated_word_fires_when_the_error_repeats(self) -> None:
        entry = ["pitfall-a", "pitfalls.md", ["foo-bar"], "fix", "run failed: stage_missing.json"]
        self.assertFalse(topics.matches([entry], "echo foo-bar"))
        self.assertTrue(topics.matches([entry], "echo foo-bar stage_missing.json"))

    def test_criterion_2_flags_fire_alone(self) -> None:
        self.assertTrue(fires("git rebase --on-base x", ["--on-base"]))

    def test_paths_with_a_directory_and_phrases_fire_alone(self) -> None:
        self.assertTrue(fires("cat scripts/run.sh", ["scripts/run.sh"]))
        self.assertTrue(fires("echo docker compose up", ["docker compose"]))

    def test_criterion_3_bare_system_directory_never_matches_alone(self) -> None:
        self.assertFalse(fires("cat /tmp/x.json", ["/tmp", "other-name"]))
        self.assertFalse(fires("ls /var/log", ["/var/", "other-name"]))
        self.assertTrue(fires("ls /var/log", ["/var/log"]))

    def test_criterion_4_tool_executables_are_generic(self) -> None:
        self.assertFalse(fires("node --check a.js", ["node"]))
        self.assertFalse(fires("python3 a.py", ["python3"]))
        self.assertFalse(fires("node --check a.js", ["node", "other-name"]))
        self.assertTrue(fires("node --check a.js", ["node", "--check"]))
        self.assertTrue(fires("kubectl get pods", ["kubectl"]))

    def test_doctor_warning_follows_the_new_rule(self) -> None:
        self.assertIsNotNone(topics.plain_triggers_problem(["foo-bar", "git"]))
        self.assertIsNone(topics.plain_triggers_problem(["foo-bar", "x.db"]))

    def test_the_proposal_shape_check_is_unchanged(self) -> None:
        for word in ("word-split", "--include", "foo-bar"):
            self.assertTrue(topics.is_specific(word), word)


class Hook(Base):
    def setUp(self) -> None:
        super().setUp()
        self.write(
            "pitfalls.md", "# Pitfalls\n" + PITFALL.format("Mind the stage", "foo-bar, baz", 1)
        )

    def sub(self, command: str, agent: str = "ag1") -> dict[str, object] | None:
        return self.bash(command, agent_id=agent)

    def test_criterion_5_subagent_skips_what_main_received(self) -> None:
        self.assertIn("Mind the stage", self.context(self.bash("foo-bar baz")))
        self.assertEqual(self.context(self.sub("foo-bar baz")), "")
        names = os.listdir(os.path.join(self.sb.state, "topics"))
        self.assertTrue(any(n.startswith(f"{SID}.main.pitfall-") for n in names))
        self.assertFalse(any(".a-ag1.pitfall-" in n for n in names))

    def test_subagent_still_gets_a_pitfall_main_did_not_receive(self) -> None:
        self.assertIn("Mind the stage", self.context(self.sub("foo-bar baz")))

    def test_subagent_gets_it_again_after_main_markers_reset(self) -> None:
        self.bash("foo-bar baz")
        self.hook("session_start", self.payload("SessionStart", source="compact"))
        self.assertIn("Mind the stage", self.context(self.sub("foo-bar baz")))

    def test_criterion_6_fire_row_has_trigger_agent_and_sid(self) -> None:
        self.bash("foo-bar baz")
        self.sub("foo-bar baz", "ag2")
        rows = firesio.rows(self.cfg())
        pitfall = [r for r in rows if r["name"].startswith("pitfall-")]
        self.assertEqual(len(pitfall), 1)
        self.assertEqual(pitfall[0]["trigger"], "foo-bar, baz")
        self.assertEqual(pitfall[0]["agent"], "main")
        self.assertEqual(pitfall[0]["sid"], SID)

    def test_subagent_fire_row_is_marked_subagent(self) -> None:
        self.sub("foo-bar baz")
        row = [r for r in firesio.rows(self.cfg()) if r["name"].startswith("pitfall-")][0]
        self.assertEqual(row["agent"], "subagent")

    def cfg(self) -> config.Config:
        return config.load(dict(self.env))


class Doctor(Base):
    def log(self, rows: list[dict[str, object]]) -> None:
        with open(os.path.join(self.sb.state, "topic-fires.jsonl"), "a", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row) + "\n")

    def doctor(self) -> str:
        return self.sb.cli("doctor", *self.sb.install_args())[1]

    def item(self, name: str, triggers: str) -> None:
        """The fired item is in the vault: a gone one is not warned about (#123)."""
        head = f"---\ntitle: {name}\nsources: [x]\ntriggers: [{triggers}]\n---\n"
        self.write(f"knowledge/{name}.md", head + "- One fact · 2026-01-01\n")

    def test_criterion_7_warns_over_the_threshold_with_the_top_trigger(self) -> None:
        self.item("aaaa1111", "foo-bar, baz")
        self.item("bbbb2222", "x.db")
        self.item("cccc3333", "old")
        now = time.time()
        rows = [
            {
                "t": now,
                "name": "knowledge-aaaa1111",
                "trigger": "foo-bar",
                "agent": "main",
                "sid": "s",
            }
        ] * 200
        rows += [
            {
                "t": now,
                "name": "knowledge-aaaa1111",
                "trigger": "baz, foo-bar",
                "agent": "subagent",
                "sid": "s",
            }
        ] * 101
        rows += [{"t": now, "name": "knowledge-bbbb2222", "trigger": "x.db"}] * THRESHOLD
        rows += [{"t": now - 9 * 86400, "name": "knowledge-cccc3333", "trigger": "old"}] * 400
        self.log(rows)
        out = self.doctor()
        line = next(x for x in out.splitlines() if "knowledge-aaaa1111 was injected" in x)
        self.assertIn("WARN", line)
        self.assertIn("301 times", line)
        self.assertIn("most frequent trigger: foo-bar", line)
        self.assertNotIn("knowledge-bbbb2222 was injected", out)
        self.assertNotIn("knowledge-cccc3333 was injected", out)

    def test_old_rows_without_a_trigger_still_warn(self) -> None:
        self.item("old", "x.db")
        self.log([{"t": time.time(), "name": "knowledge-old"}] * (THRESHOLD + 1))
        line = next(x for x in self.doctor().splitlines() if "knowledge-old was injected" in x)
        self.assertNotIn("most frequent trigger", line)

    def test_threshold_is_configurable(self) -> None:
        self.set_config("[thresholds]\nfire_warn_7d = 2\n")
        self.item("few", "x.db")
        self.log([{"t": time.time(), "name": "knowledge-few"}] * 3)
        self.assertIn("knowledge-few was injected 3 times", self.doctor())

    def test_old_and_new_rows_parse_together(self) -> None:
        self.log(
            [
                {"t": 1.0, "name": "a"},
                {"t": 2.0, "name": "b", "trigger": "x", "agent": "main", "sid": "s"},
            ]
        )
        self.assertEqual([r["name"] for r in firesio.rows(self.cfg())], ["a", "b"])

    def cfg(self) -> config.Config:
        return config.load(dict(self.env))


if __name__ == "__main__":
    unittest.main()
