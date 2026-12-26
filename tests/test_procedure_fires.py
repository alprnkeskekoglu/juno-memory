"""#73: a procedure fires only when the call is about it, once per session side, in its repos."""

import json
import os
import time
import unittest

from juno import config
from juno.adapters import firesio, ledgerio, proccurator, procrunio
from juno.core import proccurate, procfmt, procrun
from tests.support.hooks import HookCase
from tests.support.procflows import track
from tests.test_writegate_cli import Base

STEPS = [
    "Run `python3 scripts/inspection.py start` to open the batch",
    "Work through the items, then run `python3 scripts/inspection.py close`",
]
TRIGGERS = ["inspection", "queue", "review"]


def proc(repos: list[str], triggers: list[str] = TRIGGERS) -> str:
    return procfmt.procedure_text(
        "Work the inspection batch", "2026-12-09", "abcd1234", STEPS, triggers, repos,
        "session", "user",
    )  # fmt: skip


def runs(*rows: tuple[str, bool]) -> list[tuple[str, str, bool]]:
    return [(text, " ".join(text.split()), failed) for text, failed in rows]


class Fires(HookCase):
    def bash(self, command: str, cwd: str, agent: str = "") -> str:
        extra = {"agent_id": agent} if agent else {}
        payload = self.payload(
            "PreToolUse", tool_name="Bash", tool_input={"command": command}, cwd=cwd, **extra
        )
        return self.context(self.hook("pre_tool_use", payload))

    def fires(self) -> list[dict[str, object]]:
        path = os.path.join(self.sb.state, firesio.FIRES_FILE)
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle.read().splitlines()]
        return [r for r in rows if r["name"] == "procedure-inspection"]

    def test_a_scoped_procedure_stays_out_of_another_repo(self) -> None:
        self.write("procedures/inspection.md", proc(["tool"]))
        other = self.make_repo("other")
        self.make_repo("tool")
        self.assertNotIn("[Procedure", self.bash('git commit -m "review comments"', other))
        self.assertNotIn("[Procedure", self.bash("python3 scripts/inspection.py start", other))

    def test_its_own_step_in_its_repo_fires_once(self) -> None:
        self.write("procedures/inspection.md", proc(["tool"]))
        tool = self.make_repo("tool")
        self.assertIn("[Procedure", self.bash("python3 scripts/inspection.py start", tool))
        self.assertNotIn("[Procedure", self.bash("python3 scripts/inspection.py start", tool))
        self.assertEqual(len(self.fires()), 1)

    def test_subagents_share_one_fire(self) -> None:
        self.write("procedures/inspection.md", proc([]))
        tool = self.make_repo("tool")
        got = [
            self.bash("python3 scripts/inspection.py start", tool, a) for a in ("a1", "a2", "a3")
        ]
        self.assertEqual(sum("[Procedure" in g for g in got), 1)
        self.assertEqual(len(self.fires()), 1)

    def test_main_still_gets_it_after_a_subagent(self) -> None:
        self.write("procedures/inspection.md", proc([]))
        tool = self.make_repo("tool")
        self.assertIn("[Procedure", self.bash("python3 scripts/inspection.py start", tool, "a1"))
        self.assertIn("[Procedure", self.bash("python3 scripts/inspection.py start", tool))
        fired = [r["slug"] for r in self.ledger() if r.get("ev") == "proc_fired"]
        self.assertEqual(fired, ["inspection"])

    def test_subagents_get_it_once_even_when_main_has_it(self) -> None:
        self.write("procedures/inspection.md", proc([]))
        tool = self.make_repo("tool")
        self.assertIn("[Procedure", self.bash("python3 scripts/inspection.py start", tool))
        self.assertIn("[Procedure", self.bash("python3 scripts/inspection.py start", tool, "a1"))
        self.assertNotIn("[Procedure", self.bash("python3 scripts/inspection.py start", tool, "a2"))

    def test_a_lone_plain_word_elsewhere_does_not_fire(self) -> None:
        self.write("procedures/inspection.md", proc([]))
        here = self.make_repo("tool")
        self.assertNotIn("[Procedure", self.bash("git log --grep review", here))
        mcp = self.payload(
            "PreToolUse", tool_name="mcp__tracker__review", tool_input={"id": "7"}, cwd=here
        )
        self.assertNotIn("[Procedure", self.context(self.hook("pre_tool_use", mcp)))
        read = self.payload(
            "PreToolUse",
            tool_name="Read",
            tool_input={"file_path": os.path.join(here, "review", "notes.md")},
            cwd=here,
        )
        self.assertNotIn("[Procedure", self.context(self.hook("pre_tool_use", read)))
        self.assertEqual(self.fires(), [])

    def test_the_fire_row_names_hook_agent_and_cwd(self) -> None:
        self.write("procedures/inspection.md", proc([]))
        tool = self.make_repo("tool")
        self.bash("python3 scripts/inspection.py start", tool, "a1")
        row = self.fires()[0]
        self.assertEqual((row["hook"], row["agent_id"], row["cwd"]), ("PreToolUse", "a1", tool))

    def test_a_weak_fire_is_marked_and_keeps_nothing_alive(self) -> None:
        self.write("procedures/inspection.md", proc([]))
        tool = self.make_repo("tool")
        self.bash("python3 scripts/inspection.py start", tool)
        event = next(r for r in self.ledger() if r.get("ev") == "proc_fired")
        self.assertTrue(event.get("weak"))
        self.assertTrue(self.fires()[0].get("weak"))
        cfg = config.load(self.env)
        self.assertEqual(proccurator.floors(cfg, {}, ["inspection"]), {"inspection": 0.0})

    def test_a_call_sharing_a_word_with_the_steps_still_fires(self) -> None:
        """The judge's limit: one shared word of four letters is enough, and a procedure's
        steps are full of command words."""
        self.write("procedures/inspection.md", proc([]))
        tool = self.make_repo("tool")
        self.assertIn("[Procedure", self.bash("python3 scripts/export.py --review", tool))


class Outcome(Base):
    def track(self, commands: list[tuple[str, str, bool]], sid: str, weak: bool) -> None:
        event = {"ev": "proc_fired", "slug": "inspection"} | ({"weak": True} if weak else {})
        ledgerio.append(self.cfg, sid, event)
        track(self.cfg, ledgerio.fold(self.cfg, sid), commands)

    def outcome(self) -> str:
        return str(procrunio.load(self.cfg)["inspection"][-1]["outcome"])

    def test_a_weak_fire_with_nothing_run_is_irrelevant(self) -> None:
        self.put("procedures/inspection.md", proc([]))
        self.track(runs(("git log --oneline", False)), "seg-w-1", weak=True)
        self.assertEqual(self.outcome(), "irrelevant")

    def test_a_specific_fire_with_too_few_steps_is_unused(self) -> None:
        self.put("procedures/inspection.md", proc([]))
        self.track(runs(("git log --oneline", False)), "seg-s-1", weak=False)
        self.assertEqual(self.outcome(), "unused")

    def test_a_weak_fire_whose_step_ran_is_unused(self) -> None:
        self.put("procedures/inspection.md", proc([]))
        self.track(runs(("python3 scripts/inspection.py start", False)), "seg-w-2", weak=True)
        self.assertEqual(self.outcome(), "unused")

    def test_irrelevant_rows_are_no_sign_of_use_and_go_first(self) -> None:
        now = time.time()
        rows = [{"sid": "ok", "t": now - 50 * 86400, "outcome": "ok", "sha": "x"}]
        rows += [{"sid": f"n{i}", "t": now, "outcome": "irrelevant", "sha": "x"} for i in range(9)]
        merged = procrun.merge(rows, {"sid": "n9", "t": now, "outcome": "irrelevant", "sha": "x"})
        self.assertEqual(len(merged), procrun.KEEP)
        self.assertEqual(merged[0]["outcome"], "ok")  # the judged run survives
        merged = procrun.merge(merged, {"sid": "ok", "t": now, "outcome": "irrelevant"})
        self.assertEqual(next(r for r in merged if r["sid"] == "ok")["outcome"], "ok")
        sample = proccurate.Proc("inspection", {"updated": "2020-01-01"}, "")
        self.assertLess(proccurate.last_signal(sample, rows), now - 40 * 86400)
        self.assertEqual(proccurate.retiring(merged, 1), False)


class Lint(Base):
    WORDS = "hello there, this is the first typed prompt"

    def test_plain_word_triggers_are_refused(self) -> None:
        out = self.refused(
            "procedure", "--slug", "inspection", "--title", "Work the inspection batch",
            "--triggers", "inspection,queue,review", "--evidence", self.WORDS, *STEPS,
        )  # fmt: skip
        self.assertIn("inspection, queue, review", out)

    def test_one_specific_trigger_is_enough(self) -> None:
        self.ok(
            "procedure", "--slug", "inspection", "--title", "Work the inspection batch",
            "--triggers", "inspection.py,review", "--evidence", self.WORDS, *STEPS,
        )  # fmt: skip
        self.assertIn("triggers: [inspection.py, review]", self.get("procedures/inspection.md"))


if __name__ == "__main__":
    unittest.main()
