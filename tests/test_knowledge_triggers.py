"""Issue #42: `juno knowledge triggers` sets the triggers of a knowledge file."""

import contextlib
import io

from juno import cli, config
from juno.adapters import ledgerio, queues
from juno.core import candidates, vaultfmt, writegate
from tests.support.hooks import SID, HookCase
from tests.support.write import WriteCase

QUOTE = "this is the first typed prompt"
FILE = "knowledge/flags.md"
PLAIN = (
    "---\ntitle: Flags\nsources: [x]\n---\n# Flags\n\n- The grep flag works · src: x · 2026-01-01\n"
)


class Triggers(WriteCase):
    def setUp(self) -> None:
        super().setUp()
        self.put(FILE, PLAIN)

    def set(self, value: str, evidence: str = QUOTE) -> tuple[int, str]:
        return self.juno("knowledge", "triggers", FILE, "--set", value, "--evidence", evidence)

    def test_adds_the_key_and_undo_restores_the_file(self) -> None:
        code, out = self.set("--include, word-split")
        self.assertEqual(code, 0, out)
        self.assertIn("triggers: [--include, word-split]\n---\n", self.get(FILE))
        wid = out.split("(write ")[1].split(";")[0]
        code, out = self.juno("undo", wid)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.get(FILE), PLAIN)

    def test_replaces_existing_triggers_and_keeps_the_body(self) -> None:
        old = PLAIN.replace(
            "sources: [x]\n", "sources: [x]\ntriggers: old-one, old-two\nowner: me\n"
        )
        self.put(FILE, old)
        self.assertEqual(self.set("new-thing, other.thing")[0], 0)
        text = self.get(FILE)
        self.assertIn("triggers: [new-thing, other.thing]\nowner: me\n", text)
        self.assertNotIn("old-one", text)
        self.assertEqual(vaultfmt.parse_frontmatter(text)[1], vaultfmt.parse_frontmatter(old)[1])

    def test_replaces_a_block_list_in_place(self) -> None:
        block = PLAIN.replace("sources: [x]\n", "triggers:\n  - one-a\n  - two-b\nsources: [x]\n")
        self.put(FILE, block)
        self.assertEqual(self.set("new-thing")[0], 0)
        want = PLAIN.replace("sources: [x]\n", "triggers: [new-thing]\nsources: [x]\n")
        self.assertEqual(self.get(FILE), want)

    def test_unanchored_evidence_is_refused(self) -> None:
        code, out = self.set("--include, word-split", "something nobody said in this session")
        self.assertEqual(code, 2, out)
        self.assertIn("not anchored", out)
        self.assertEqual(self.get(FILE), PLAIN)

    def test_generic_triggers_are_refused_with_the_proposal_message(self) -> None:
        code, out = self.set("git")
        self.assertEqual(code, 2, out)
        self.assertIn("triggers are all generic words (git)", out)
        code, out = self.set("a")
        self.assertEqual(code, 2, out)
        self.assertIn("must be 2 to 60 characters", out)
        self.assertEqual(self.get(FILE), PLAIN)

    def test_only_existing_knowledge_files(self) -> None:
        for rel in ("knowledge/missing.md", "notes/x.md", "knowledge/../x.md"):
            code, out = self.juno(
                "knowledge", "triggers", rel, "--set", "ab-cd", "--evidence", QUOTE
            )
            self.assertEqual(code, 2, out)

    def test_decided_proposal_is_removed_and_doctor_stops_warning(self) -> None:
        self.juno("triggers", "propose")
        item = next(i for i in queues.read(self.cfg, queues.RULES) if i["file"] == FILE)
        self.prompt(f"reject {item['id']}", "pid00002")
        self.assertEqual(self.juno("rule", "reject", item["id"])[0], 0)
        self.assertIn(f"{FILE} has no triggers", self.juno("doctor")[1])
        self.assertEqual(self.set("--include, word-split")[0], 0)
        self.assertNotIn(f"{FILE} has no triggers", self.juno("doctor")[1])
        queue = queues.read(self.cfg, queues.RULES)
        self.assertFalse([i for i in queue if candidates.is_triggers(i) and i["file"] == FILE])


class Injection(HookCase):
    def test_a_bash_call_with_the_flag_injects_the_file(self) -> None:
        self.write(FILE, PLAIN)
        env = dict(self.env, CLAUDE_CODE_SESSION_ID=SID, JUNO_TEST_INTERACTIVE="1")
        ledgerio.append(
            config.load(env), SID, {"ev": "prompt", "pid": "pid00001", "part": 0, "text": QUOTE}
        )
        with contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(
                [
                    "knowledge",
                    "triggers",
                    FILE,
                    "--set",
                    "--include, word-split",
                    "--evidence",
                    QUOTE,
                ],
                env,
            )
        self.assertEqual(code, 0)
        out = self.hook(
            "pre_tool_use",
            self.payload(
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": "grep --include='*.py' foo ."},
                tool_use_id="t1",
            ),
        )
        self.assertIn("[Knowledge · knowledge/flags.md]", self.context(out))


class WithField(WriteCase):
    def test_pure_function_cases(self) -> None:
        self.assertEqual(
            writegate.with_field("---\na: 1\n---\nx\n", "b", "[2]"), "---\na: 1\nb: [2]\n---\nx\n"
        )
        self.assertEqual(writegate.with_field("x\n", "b", "[2]"), "---\nb: [2]\n---\n\nx\n")
        self.assertEqual(
            writegate.with_field("---\nb: 1\n---\nx\n", "b", "[2]"), "---\nb: [2]\n---\nx\n"
        )
