"""#67: generic triggers are caught when they are written, not a week later by doctor."""

import os
import shlex
import time

from juno import config
from juno.adapters import firesio, shadowio, topicsio
from juno.core import doctor_topics, shadow, topics
from tests.support.write import WriteCase

QUOTE = "this is the first typed prompt"
FILE = "knowledge/flags.md"
PLAIN = (
    "---\ntitle: Flags\nsources: [x]\n---\n# Flags\n\n- The grep flag works · src: x · 2026-01-01\n"
)


class Stoplist(WriteCase):
    def pitfall(self, triggers: str) -> tuple[int, str]:
        return self.juno(
            "pitfall", "--triggers", triggers, "--evidence", QUOTE, "Check the tree first"
        )

    def test_configured_stoplist_refuses_a_list_of_only_its_words(self) -> None:
        self.set_config('[triggers]\nstoplist = ["foo-tool", "bar-tool"]\n')
        code, out = self.pitfall("foo-tool,bar-tool")
        self.assertEqual(code, 2, out)
        self.assertIn("foo-tool, bar-tool", out)
        self.assertNotIn("Check the tree", self.get("pitfalls.md"))

    def test_head_and_mcp_are_on_the_default_stoplist(self) -> None:
        code, out = self.pitfall("head,mcp")
        self.assertEqual(code, 2, out)
        self.assertIn("head, mcp", out)

    def test_a_stoplist_word_is_dropped_beside_a_specific_one(self) -> None:
        self.put(FILE, PLAIN)
        code, out = self.juno(
            "knowledge", "triggers", FILE, "--set", "head, my-specific-tool", "--evidence", QUOTE
        )
        self.assertEqual(code, 0, out)
        self.assertIn("dropped trigger head: on the stoplist", out)
        self.assertIn("triggers: [my-specific-tool]", self.get(FILE))

    def test_pitfall_keeps_the_specific_trigger(self) -> None:
        code, out = self.pitfall("head,--porcelain")
        self.assertEqual(code, 0, out)
        self.assertIn("triggers: --porcelain ·", self.get("pitfalls.md"))

    def test_procedure_and_rule_triggers_are_vetted(self) -> None:
        code, out = self.juno(
            "procedure",
            "--slug",
            "release-flow",
            "--title",
            "Release flow",
            "--triggers",
            "head, release-flow",
            "--evidence",
            QUOTE,
            "step one",
            "step two",
        )
        self.assertEqual(code, 0, out)
        self.assertIn("dropped trigger head", out)
        self.assertNotIn(
            "head", self.get("procedures/release-flow.md").split("triggers:")[1].split("\n")[0]
        )


class Share(WriteCase):
    def shadow(self, prompts: list[str]) -> None:
        cfg = config.load(dict(self.env))
        now = int(time.time())
        for text in prompts:
            shadowio.append(cfg.state, shadow.build_entry(now, self.sid, text, []))

    def test_a_trigger_in_many_prompts_gets_a_warning_with_the_count(self) -> None:
        self.shadow(["deploy billing-api now"] * 5 + ["something else entirely"] * 15)
        self.put(FILE, PLAIN)
        code, out = self.juno(
            "knowledge", "triggers", FILE, "--set", "billing-api, --porcelain", "--evidence", QUOTE
        )
        self.assertEqual(code, 0, out)
        self.assertIn("trigger billing-api matched 5 of your 20 prompts", out)
        self.assertIn("billing-api", self.get(FILE))

    def test_over_the_refuse_share_alone_is_refused(self) -> None:
        self.shadow(["deploy billing-api now"] * 10 + ["something else entirely"] * 10)
        self.put(FILE, PLAIN)
        code, out = self.juno(
            "knowledge", "triggers", FILE, "--set", "billing-api", "--evidence", QUOTE
        )
        self.assertEqual(code, 2, out)
        self.assertIn("more than 30% of your recent prompts", out)

    def test_over_the_refuse_share_beside_a_quiet_one_is_dropped(self) -> None:
        self.shadow(["deploy billing-api now"] * 10 + ["something else entirely"] * 10)
        self.put(FILE, PLAIN)
        code, out = self.juno(
            "knowledge", "triggers", FILE, "--set", "billing-api, --porcelain", "--evidence", QUOTE
        )
        self.assertEqual(code, 0, out)
        self.assertIn("dropped (over [triggers] refuse_share", out)
        self.assertIn("triggers: [--porcelain]", self.get(FILE))

    def test_too_few_prompts_say_nothing(self) -> None:
        self.shadow(["deploy billing-api now"] * 5)
        self.put(FILE, PLAIN)
        code, out = self.juno(
            "knowledge", "triggers", FILE, "--set", "billing-api", "--evidence", QUOTE
        )
        self.assertEqual(code, 0, out)
        self.assertNotIn("matched", out)


class FireLog(WriteCase):
    def test_every_fire_row_names_its_trigger(self) -> None:
        self.put(
            "pitfalls.md",
            "# Pitfalls\n\n- Never force the push · triggers: --force-with-lease · "
            "x; segment abcd1234 · 2026-01-01\n",
        )
        cfg = config.load(dict(self.env))
        topicsio.for_text(cfg, self.sid, None, "git push --force-with-lease origin", 4000)
        rows = firesio.rows(cfg)
        self.assertTrue(rows)
        self.assertTrue(all(r.get("trigger") for r in rows))

    def test_a_command_name_fire_names_the_command(self) -> None:
        hit = ["pitfall-1", 0, ["head", "wc"]]
        self.assertEqual(topicsio.fired_by(hit, "", [], frozenset({"head"})), ["head"])
        self.assertEqual(topicsio.fired_by(hit, "", [], frozenset()), ["?"])


class NarrowCommand(WriteCase):
    def run_printed(self, command: str) -> tuple[int, str]:
        argv = shlex.split(command.replace('"<your words>"', shlex.quote(QUOTE)))
        self.assertEqual(argv[0], "juno")
        return self.juno(*argv[1:])

    def test_knowledge_command_runs_and_narrows(self) -> None:
        self.put(FILE, PLAIN.replace("sources: [x]\n", "sources: [x]\ntriggers: [head, flags-x]\n"))
        cmd = doctor_topics.narrow_command("knowledge-flags", "head", self.get)
        self.assertIn("juno knowledge triggers knowledge/flags.md --set flags-x", cmd)
        code, out = self.run_printed(cmd)
        self.assertEqual(code, 0, out)
        self.assertIn("triggers: [flags-x]", self.get(FILE))

    def test_pitfall_command_runs_and_narrows(self) -> None:
        line = "- Use the lease flag · triggers: dev-pipeline, --force-with-lease · x; segment abcd1234 · 2026-01-01"
        self.put("pitfalls.md", "# Pitfalls\n\n" + line + "\n")
        name = topics.pitfall_name("Use the lease flag")
        cmd = doctor_topics.narrow_command(name, "dev-pipeline", self.get)
        self.assertTrue(cmd.startswith("juno fix pitfalls.md:3 "), cmd)
        code, out = self.run_printed(cmd)
        self.assertEqual(code, 0, out)
        self.assertIn("triggers: --force-with-lease ·", self.get("pitfalls.md"))
        self.assertNotIn("dev-pipeline", self.get("pitfalls.md"))

    def test_doctor_warning_carries_the_command(self) -> None:
        found = [("knowledge-flags", 400, "head")]
        checks = doctor_topics.noisy(found, 300, {"knowledge-flags": "juno knowledge triggers x"})
        self.assertIn("narrow it: juno knowledge triggers x", checks[0][2])
        old = doctor_topics.noisy([("knowledge-flags", 400, "")], 300)
        self.assertIn("predate trigger logging", old[0][2])

    def test_a_lone_trigger_gets_no_command(self) -> None:
        self.put(FILE, PLAIN.replace("sources: [x]\n", "sources: [x]\ntriggers: [head]\n"))
        self.assertEqual(doctor_topics.narrow_command("knowledge-flags", "head", self.get), "")
        self.assertFalse(os.path.exists(self.vp("x")))
