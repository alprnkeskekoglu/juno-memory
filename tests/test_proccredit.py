"""#130: a clean run is credited to a procedure only when its skill or its steps led it."""

import datetime
import json
import os
import time
import unittest
from unittest import mock

from juno.adapters import (
    cardrun,
    firesio,
    fs,
    ledgerio,
    proccurator,
    procrunio,
    skillcatalog,
    skillsync,
)
from juno.core import (
    digest,
    doctor_learning,
    ledger,
    proccredit,
    proccurate,
    procearn,
    procfmt,
    procrun,
    prompts,
    skillfmt,
)
from juno.handlers import post_tool_use
from tests.support.cardcase import CardCase
from tests.support.hooks import SID
from tests.test_writegate_cli import QUOTE, Base

DAY = 86400.0
STEPS = [
    "Run `python3 tool.py start`",
    "Run `python3 tool.py review`",
    "Run `python3 tool.py fix`",
    "Run `python3 tool.py check`",
    "Run `python3 tool.py finish`",
    "Run `git push origin main`",
]
FIVE = [f"python3 tool.py {verb}" for verb in ("start", "review", "fix", "check", "finish")]
OTHER = "tracker:run-review"


def proc(steps: list[str] = STEPS, verified: str = "none") -> str:
    return procfmt.procedure_text(
        "Run the review tool", time.strftime("%Y-%m-%d"), "abcd1234", steps, ["tool.py"], [],
        "session", verified,
    )  # fmt: skip


def ran(*commands: str, failed: bool = False) -> list[procrun.Run]:
    return [(c, c, failed) for c in commands]


class Judge(unittest.TestCase):
    """Commands run at 10, 20, 30 ..."""

    def judge(
        self,
        uses: tuple[float, ...] = (),
        steps: tuple[float, ...] = (),
        others: tuple[tuple[str, float, float], ...] = (),
        commands: list[procrun.Run] | None = None,
    ) -> proccredit.Verdict:
        commands = ran(*FIVE) if commands is None else commands
        src = proccredit.Sources(uses, steps, [proccredit.Skill(*o) for o in others])
        times = [10.0 * (n + 1) for n in range(len(commands))]
        return proccredit.judge(STEPS, [], commands, times, src)

    def test_another_skill_before_the_steps_leads_the_run(self) -> None:
        inf = proccredit.FOREVER
        self.assertEqual(self.judge(others=((OTHER, 5, inf),)), ("led", "other", OTHER))
        self.assertEqual(self.judge(steps=(4,), others=((OTHER, 5, inf),))[0], "led")
        self.assertEqual(self.judge(steps=(6,), others=((OTHER, 5, inf),))[0], "led")

    def test_its_own_skill_earns(self) -> None:
        self.assertEqual(self.judge(uses=(5,)), ("ok", "skill", ""))

    def test_its_injected_steps_earn(self) -> None:
        self.assertEqual(self.judge(steps=(5,)), ("ok", "steps", ""))

    def test_steps_that_ran_before_the_trigger_are_no_use(self) -> None:
        self.assertEqual(self.judge(steps=(55,)), ("unused", "", ""))
        self.assertEqual(self.judge(uses=(55,)), ("unused", "", ""))
        self.assertEqual(self.judge(), ("unused", "", ""))

    def test_the_command_that_set_the_trigger_off_is_not_credited_the_rest_is(self) -> None:
        self.assertEqual(self.judge(steps=(11,)), ("ok", "steps", ""))  # 4 of 6 after it
        self.assertEqual(self.judge(steps=(31,)), ("unused", "", ""))  # 2 of 6 after it

    def test_the_skill_invoked_last_before_the_first_step_gets_the_credit(self) -> None:
        inf = proccredit.FOREVER
        self.assertEqual(self.judge(uses=(6,), others=((OTHER, 5, inf),))[:2], ("ok", "skill"))
        self.assertEqual(self.judge(uses=(5,), others=((OTHER, 6, inf),))[0], "led")
        # a skill called in the middle of its own run does not take the run
        self.assertEqual(self.judge(uses=(5,), others=((OTHER, 15, inf),))[:2], ("ok", "skill"))

    def test_a_pointer_followed_after_the_first_command_still_earns(self) -> None:
        self.assertEqual(self.judge(uses=(12,)), ("ok", "skill", ""))

    def test_a_skill_that_ended_before_the_steps_takes_no_credit(self) -> None:
        self.assertEqual(self.judge(steps=(4,), others=((OTHER, 3, 8),)), ("ok", "steps", ""))
        self.assertEqual(self.judge(others=((OTHER, 3, 8),)), ("unused", "", ""))

    def test_another_skill_that_ran_one_step_did_not_lead_the_flow(self) -> None:
        commands = ran("git push origin main", "make other")
        inf = proccredit.FOREVER
        self.assertEqual(self.judge(others=((OTHER, 5, inf),), commands=commands)[0], "unused")

    def test_a_failure_under_another_skill_is_not_the_procedure_s(self) -> None:
        inf = proccredit.FOREVER
        commands = ran(*FIVE, failed=True)
        self.assertEqual(self.judge(others=((OTHER, 5, inf),), commands=commands)[0], "led")
        self.assertEqual(self.judge(steps=(5,), commands=commands)[:2], ("failed", "steps"))

    def test_a_command_without_a_time_is_credited_to_nobody(self) -> None:
        """It may have run before the trigger: a run nobody can place earns nothing."""
        for src in (proccredit.Sources(uses=[99.0]), proccredit.Sources(steps=[99.0])):
            verdict = proccredit.judge(STEPS, [], ran(*FIVE), [0.0] * 5, src)
            self.assertEqual(verdict, ("unused", "", ""))

    def test_steps_injected_in_the_middle_of_another_skill_s_run_belong_to_it(self) -> None:
        """Its first command set the trigger off, then the user typed "go on" (at 25)."""
        self.assertEqual(self.judge(steps=(11,), others=((OTHER, 5, 25),)), ("led", "other", OTHER))
        # injected after its influence ended, or invoked by name: a run of its own
        self.assertEqual(self.judge(steps=(26,), others=((OTHER, 5, 25),))[:2], ("ok", "steps"))
        self.assertEqual(self.judge(uses=(26,), others=((OTHER, 5, 25),))[:2], ("ok", "skill"))


def segment(*records: dict[str, object]) -> ledger.Segment:
    return ledger.fold_lines("s", [json.dumps(r) for r in records])


class Ledger(unittest.TestCase):
    def ends(self, *later: str) -> float:
        seg = segment(
            {"ev": "prompt", "pid": "p0", "text": f"/{OTHER} the queue", "t": 1.0},
            {"ev": "skill", "name": OTHER, "by": "user", "turn": 1, "t": 1.0},
            *({"ev": "prompt", "pid": f"p{n}", "text": text, "t": 10.0 * n}
              for n, text in enumerate(later, 1)),
        )  # fmt: skip
        return proccredit.others(seg, lambda name: False)[0].end

    def test_a_call_keeps_name_time_and_turn(self) -> None:
        seg = segment(
            {"ev": "prompt", "pid": "p", "text": "x", "t": 1.0},
            {"ev": "skill", "name": OTHER, "by": "model", "turn": 1, "t": 2.0},
            {"ev": "skill", "name": "other", "agent": True, "t": 3.0},
            {"ev": "skill"},
        )
        self.assertEqual(
            [s[:4] for s in seg.skills], [(OTHER, 2.0, 1, False), ("other", 3.0, 1, True)]
        )

    def test_a_typed_word_after_a_slash_is_a_skill_only_when_one_has_that_name(self) -> None:
        seg = segment({"ev": "skill", "name": "checkout", "by": "user", "t": 1.0})
        self.assertEqual(proccredit.others(seg, lambda n: False, lambda n: False), [])
        self.assertEqual(len(proccredit.others(seg, lambda n: False, lambda n: True)), 1)
        sure = segment({"ev": "skill", "name": "x", "by": "user", "known": True, "t": 1.0})
        self.assertEqual(len(proccredit.others(sure, lambda n: False, lambda n: False)), 1)

    def test_a_prompt_that_does_not_mention_it_ends_its_influence(self) -> None:
        self.assertEqual(self.ends(), proccredit.FOREVER)
        self.assertEqual(self.ends("now deploy the app"), 10.0)
        self.assertEqual(self.ends("continue the run review", "go on"), 20.0)
        self.assertEqual(self.ends("run-review again please"), proccredit.FOREVER)

    def test_a_synthetic_prompt_ends_nothing(self) -> None:
        note = "<task-notification>done</task-notification>"
        self.assertEqual(self.ends(note), proccredit.FOREVER)

    def test_a_subagent_s_skill_and_juno_s_own_lead_nothing(self) -> None:
        seg = segment(
            {"ev": "skill", "name": OTHER, "agent": True, "t": 1.0},
            {"ev": "skill", "name": "juno:juno", "t": 2.0},
            {"ev": "skill", "name": "backlog", "t": 3.0},
            {"ev": "skill", "name": "juno-review", "t": 4.0},
        )
        found = proccredit.others(seg, lambda name: name == "juno-review")
        self.assertEqual(found, [])
        self.assertEqual([s.name for s in proccredit.others(seg, lambda n: False)], ["juno-review"])

    def test_a_pointer_is_no_injection_of_the_steps(self) -> None:
        seg = segment(
            {"ev": "proc_fired", "slug": "a", "ptr": True, "t": 1.0},
            {"ev": "proc_fired", "slug": "b", "t": 2.0},
        )
        self.assertEqual((seg.procs_fired, seg.proc_steps), ({"a", "b"}, [("b", 2.0)]))


class Names(unittest.TestCase):
    def test_typed_commands_are_names_without_arguments(self) -> None:
        for prompt, name in (
            ("/tracker:run-review ABC-12 for Jane", OTHER),
            ("/cut-release", "cut-release"),
            ("<command-message>x</command-message><command-name>/cut-release</command-name>"
             "<command-args>1.2</command-args>", "cut-release"),
            ("/juno-deploy now", "juno-deploy"),
            ("/review", "review"),
            ("/apps/web:run-review the queue", "apps/web:run-review"),
        ):  # fmt: skip
            self.assertEqual(prompts.typed_command(prompt), name)

    def test_built_in_commands_paths_and_prose_are_none(self) -> None:
        for prompt in ("/model", "/clear", "/compact keep the plan", "/tmp is full", "see /x",
                       "/usr/bin/env is missing", "/notes.md is stale", "", None,
                       "<command-name>/compact</command-name>"):  # fmt: skip
            self.assertEqual(prompts.typed_command(prompt), "")

    def test_a_skill_call_gives_its_name_only(self) -> None:
        call = post_tool_use.called_skill
        self.assertEqual(call("Skill", {"skill": OTHER, "args": "ABC-12"}), OTHER)
        self.assertEqual(call("Skill", {"command": "/cut-release 1.2 for Jane"}), "cut-release")
        for name in ("apps/web:run-review", "my.plugin:deploy", "0-setup"):
            self.assertEqual(call("Skill", {"skill": name}), name)
        self.assertEqual(call("Skill", {"skill": 3}), "")
        self.assertEqual(call("Bash", {"command": "make x"}), "")


class Track(Base):
    def log(self, sid: str, *records: dict[str, object]) -> ledger.Segment:
        for record in records:
            ledgerio.append(self.cfg, sid, record)
        return ledgerio.fold(self.cfg, sid)

    def led(self, sid: str, name: str = OTHER) -> None:
        seg = self.log(
            sid,
            {"ev": "skill", "name": name, "turn": 1, "t": 1.0},
            {"ev": "proc_fired", "slug": "review", "t": 11.0},
        )
        procrunio.track(self.cfg, seg, ran(*FIVE), [10.0, 20.0, 30.0, 40.0, 50.0])

    def rows(self) -> list[dict[str, object]]:
        return procrunio.load(self.cfg)["review"]

    def test_a_led_run_names_the_skill_and_does_not_earn(self) -> None:
        self.put("procedures/review.md", proc())
        self.led("seg-led")
        row = self.rows()[0]
        self.assertEqual((row["outcome"], row["led"], row["how"]), ("led", OTHER, "fired"))
        self.assertFalse(procrunio.earned(self.cfg, "review", proc()))
        self.assertIn("· 0 ok · 0 failed · 0 repaired · 0 unused · 1 led by " + OTHER,
                      self.ok("procedures", "list"))  # fmt: skip

    def test_clean_runs_are_listed_by_who_led_them(self) -> None:
        self.put("procedures/review.md", proc())
        by_skill = self.log("seg-a", {"ev": "proc_used", "slug": "review", "t": 1.0})
        procrunio.track(self.cfg, by_skill, ran(*FIVE), [10.0] * 5)
        by_steps = self.log("seg-b", {"ev": "proc_fired", "slug": "review", "t": 1.0})
        procrunio.track(self.cfg, by_steps, ran(*FIVE), [10.0] * 5)
        self.assertEqual([(r["outcome"], r["how"]) for r in self.rows()],
                         [("ok", "skill"), ("ok", "fired")])  # fmt: skip
        self.assertTrue(procrunio.earned(self.cfg, "review", proc()))
        self.assertIn("· 1 ok by skill · 1 ok by trigger · ", self.ok("procedures", "list"))

    def test_a_later_card_keeps_the_verdict_of_the_segment(self) -> None:
        self.put("procedures/review.md", proc())
        self.led("seg-led")
        procrunio.track(self.cfg, ledgerio.fold(self.cfg, "seg-led"), [], [])
        self.assertEqual([r["outcome"] for r in self.rows()], ["led"])
        ok = {"sid": "s", "outcome": "ok", "sha": "1", "how": "skill", "src": "skill"}
        again = {"sid": "s", "outcome": "led", "sha": "2", "how": "fired", "src": "other"}
        self.assertEqual(procrun.merge([ok], {**again, "led": OTHER}), [ok])

    def test_a_led_run_keeps_no_idle_procedure_alive(self) -> None:
        now = time.time()
        old = proc().replace(time.strftime("%Y-%m-%d"), "2020-01-01")
        self.put("procedures/review.md", old)
        self.led("seg-led")
        firesio.record(self.cfg, "procedure-review", "tool.py", sid="seg-led", now=now)
        self.assertIn("review", proccurator.current(self.cfg, now).archive)
        for n in range(11):  # past the window of ten rows
            self.led(f"seg-{n}")
            firesio.record(self.cfg, "procedure-review", "tool.py", sid=f"seg-{n}", now=now)
        self.assertIn("review", proccurator.current(self.cfg, now).archive)
        firesio.record(self.cfg, "procedure-review", "tool.py", sid="seg-other", now=now)
        self.assertNotIn("review", proccurator.current(self.cfg, now).archive)

    def test_five_led_runs_make_one_archive_proposal_once_it_is_switched_on(self) -> None:
        self.put("procedures/review.md", proc())
        for n in range(4):
            self.led(f"seg-{n}")
        self.led("seg-x", "another-skill")
        self.set_config("[procedures]\nled_archive_runs = 5\n")
        self.assertEqual(proccurator.current(self.cfg).propose, {})
        self.led("seg-4")
        found = proccurator.current(self.cfg).propose
        why = f"5 runs led by the skill {OTHER}, none by its own"
        self.assertEqual({k: v.why for k, v in found.items()}, {"review": why})
        self.assertIn(f"archive it? {why}", self.ok("procedures", "list"))
        details = json.loads(self.juno("doctor", "--json", *self.sb.install_args())[1])["checks"]
        named = [
            c for c in details if "juno procedures archive review --reason copy" in c["detail"]
        ]
        self.assertEqual(len(named), 1)
        self.assertIn(f"--covered-by {OTHER} --evidence", named[0]["detail"])
        self.assertNotIn("status:", self.get("procedures/review.md"))  # proposed, not archived
        self.ok("procedures", "archive", "review", "--reason", "copy", "--covered-by", OTHER,
                "--evidence", QUOTE)  # fmt: skip
        self.assertIn(f"archived (copy, covered by {OTHER})", self.ok("procedures", "list"))
        self.assertEqual(proccurator.current(self.cfg).propose, {})

    def test_a_live_procedure_with_the_skill_s_name_is_not_named_as_the_cover(self) -> None:
        self.put("procedures/review.md", proc())
        self.put("procedures/cut-release.md", proc())
        self.led("seg-0", "cut-release")
        self.set_config("[procedures]\nled_archive_runs = 1\n")
        live = proccurator.current(self.cfg).propose
        ((_, _, text),) = doctor_learning.propose_checks(live, ["review", "cut-release"])
        self.assertNotIn("--covered-by", text)  # it would name the file the session end updates

    def test_the_proposal_is_off_by_default_and_stops_at_a_run_by_its_own_skill(self) -> None:
        self.put("procedures/review.md", proc())
        for n in range(6):
            self.led(f"seg-{n}")
        self.assertEqual(proccurator.current(self.cfg).propose, {})
        runs = procrunio.load(self.cfg)["review"]
        ok = {"sid": "o", "t": 1.0, "outcome": "ok", "how": "skill", "src": "skill", "sha": "x"}
        led = procrunio.led_rows(self.cfg)["review"]
        self.assertTrue(proccurate.repeats_skill(runs, led, None, 5))
        self.assertFalse(proccurate.repeats_skill([*runs, ok], led, None, 5))
        self.assertFalse(proccurate.repeats_skill(runs, led, procearn.entry(ok), 5))

    def full_window(self, **src: str) -> None:
        self.put("procedures/review.md", proc())
        row = {"outcome": "ok", "how": "fired", "sha": skillfmt.sha(proc()), **src}
        rows = [{"sid": f"o{n}", "t": float(n + 1), **row} for n in range(10)]
        procrunio.save(self.cfg, runs={"review": rows})
        skillsync.reconcile(self.cfg)
        self.assertTrue(os.path.exists(skillsync.skill_file(self.cfg, "review")))

    def test_led_runs_count_although_a_full_window_drops_them(self) -> None:
        self.set_config("[procedures]\nled_archive_runs = 5\n")
        self.full_window()
        for n in range(6):
            self.led(f"seg-{n}")
        skillsync.reconcile(self.cfg)
        self.assertFalse(procrunio.earned(self.cfg, "review", proc()))
        self.assertFalse(os.path.exists(skillsync.skill_file(self.cfg, "review")))
        self.assertEqual(proccurator.current(self.cfg).propose["review"], (OTHER, 6))
        self.assertIn(f"6 led by {OTHER}", self.ok("procedures", "list"))
        self.assertEqual([r["outcome"] for r in self.rows()], ["ok"] * 10)

    def test_a_later_card_that_says_nothing_takes_no_led_run_back(self) -> None:
        self.full_window()
        self.led("seg-0")
        seg = ledgerio.fold(self.cfg, "seg-0")
        for times in ([], [0.0] * 5):  # a card with no command, and one shorter than its commands
            procrunio.track(self.cfg, seg, ran(*FIVE)[: len(times)], times[:2])
            self.assertEqual(len(procrunio.led_rows(self.cfg)["review"]), 1)

    def test_a_led_run_takes_nothing_from_clean_runs_that_name_their_source(self) -> None:
        self.full_window(src="steps")
        self.led("seg-0")
        self.assertTrue(procrunio.earned(self.cfg, "review", proc()))

    def test_a_restore_ends_the_proposal_until_more_runs_are_led(self) -> None:
        self.set_config("[procedures]\nled_archive_runs = 2\n")
        self.put("procedures/review.md", proc())
        self.led("seg-0")
        self.led("seg-1")
        self.assertIn("review", proccurator.current(self.cfg).propose)
        proccurator.touch(self.cfg, "review")
        self.assertEqual(proccurator.current(self.cfg).propose, {})

    def test_old_rows_count_until_the_next_judged_run(self) -> None:
        self.put("procedures/review.md", proc(verified="user"))
        old = {"sid": "old", "t": 1.0, "outcome": "ok", "how": "fired"}
        procrunio.save(
            self.cfg, runs={"review": [{**old, "sha": skillfmt.sha(proc(verified="user"))}]}
        )
        skillsync.reconcile(self.cfg)
        skill = skillsync.skill_file(self.cfg, "review")
        may = "disable-model-invocation: false"
        self.assertIn(may, self.text(skill))
        self.assertIn("· 1 ok from an unknown source · ", self.ok("procedures", "list"))
        idle = self.log("seg-idle", {"ev": "proc_fired", "slug": "review", "t": 1.0})
        procrunio.track(self.cfg, idle, ran("make other"), [10.0])
        skillsync.reconcile(self.cfg)
        self.assertIn(may, self.text(skill))  # nobody followed it: that judges nothing
        self.led("seg-led")
        skillsync.reconcile(self.cfg)
        self.assertNotIn(may, self.text(skill))
        self.assertEqual(self.rows()[0]["sid"], "old")  # kept
        used = self.log("seg-ok", {"ev": "proc_used", "slug": "review", "t": 1.0})
        procrunio.track(self.cfg, used, ran(*FIVE), [10.0] * 5)
        self.led("seg-led-2")
        skillsync.reconcile(self.cfg)
        self.assertIn(may, self.text(skill))  # a credited run stands against a led one

    def text(self, path: str) -> str:
        with open(path, encoding="utf-8") as handle:
            return handle.read()


class Transcript(CardCase):
    """Hooks write the ledger, the transcript gives the commands: the real card-run path."""

    def setUp(self) -> None:
        super().setUp()
        self.write("procedures/review.md", proc())
        self.path = os.path.join(self.sb.root, "transcript.jsonl")
        self.lines: list[str] = []

    def bash(self, command: str) -> None:
        """One Bash call: the model's message, then the PreToolUse hook, then the result."""
        n = len(self.lines)
        stamp = datetime.datetime.now(datetime.UTC).isoformat().replace("+00:00", "Z")
        call = {"type": "tool_use", "id": f"t{n}", "name": "Bash", "input": {"command": command}}
        done = {"type": "tool_result", "tool_use_id": f"t{n}", "content": "ok"}
        time.sleep(0.005)
        self.hook("pre_tool_use", self.payload(
            "PreToolUse", tool_name="Bash", tool_input={"command": command}))  # fmt: skip
        for kind, item in (("assistant", call), ("user", done)):
            entry = {"type": kind, "timestamp": stamp, "message": {"content": [item]}}
            self.lines.append(json.dumps(entry))
        time.sleep(0.005)

    def skill(self, name: str, **extra: object) -> None:
        self.hook("post_tool_use", self.payload(
            "PostToolUse", tool_name="Skill", tool_input={"skill": name, "args": "for Jane"},
            tool_response={}, **extra))  # fmt: skip
        time.sleep(0.005)

    def expanded(self, name: str) -> None:
        """What Claude Code writes to the transcript for a slash command it knows."""
        text = f"<command-message>{name}</command-message>\n<command-name>/{name}</command-name>"
        entry = {"type": "user", "message": {"content": text}}
        self.lines.append(json.dumps(entry))

    def judged(self) -> tuple[object, ...]:
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(self.lines) + "\n")
        cardrun.build(self.cfg(), self.seg(), [{"path": "handoffs/misc.md", "key": "-"}], self.path)
        row = procrunio.load(self.cfg())["review"][0]
        return row["outcome"], row["how"], row.get("led")

    def test_the_transcript_says_when_a_command_was_called(self) -> None:
        self.bash("make lint")
        event = digest.facts_from_lines(self.lines, "")
        self.assertAlmostEqual(event.events[0].t, time.time(), delta=60)
        broken = [line.replace('"timestamp": "2', '"timestamp": "x') for line in self.lines]
        self.assertEqual(digest.facts_from_lines(broken, "").events[0].t, 0.0)

    def test_a_plugin_skill_that_runs_the_steps_leads_the_run(self) -> None:
        self.prompt("work the queue")
        self.skill(OTHER)
        for command in FIVE:
            self.bash(command)
        self.assertEqual(self.judged(), ("led", "fired", OTHER))
        records = [r for r in self.ledger() if r["ev"] == "skill"]
        self.assertEqual([(r["name"], r["by"], r["turn"]) for r in records], [(OTHER, "model", 1)])
        self.assertNotIn("Jane", json.dumps(self.ledger()))

    def test_a_typed_plugin_command_leads_the_run_until_another_prompt(self) -> None:
        self.prompt(f"/{OTHER} the queue")
        self.expanded(OTHER)
        for command in FIVE:
            self.bash(command)
        self.assertEqual(self.judged(), ("led", "fired", OTHER))
        self.assertEqual([r["turn"] for r in self.ledger() if r["ev"] == "skill"], [1])

    def test_a_sentence_that_starts_with_a_slash_leads_nothing(self) -> None:
        self.prompt("/checkout returns 500, run tool.py over it")
        for command in FIVE:
            self.bash(command)
        self.assertEqual(self.judged(), ("ok", "fired", None))

    def test_an_installed_command_leads_when_the_transcript_does_not_show_it(self) -> None:
        folder = os.path.join(self.cfg().claude_dir, "commands")
        os.makedirs(folder)
        with open(os.path.join(folder, "checkout.md"), "w", encoding="utf-8") as handle:
            handle.write("Run the tool\n")
        self.prompt("/checkout the queue")
        for command in FIVE:
            self.bash(command)
        self.assertEqual(self.judged(), ("led", "fired", "checkout"))

    def test_installed_commands_are_listed_at_the_card_run_only(self) -> None:
        """No skill is read for it, no hook does it, and nobody waits for the vault lock."""
        cfg = self.cfg()
        folder = os.path.join(cfg.claude_dir, "skills", "checkout")
        os.makedirs(folder)
        with open(os.path.join(folder, "SKILL.md"), "w", encoding="utf-8") as handle:
            handle.write("---\nname: checkout\n---\n")
        found, seen = skillcatalog.callable_names, []

        def listed(*args: object) -> set[str]:
            with fs.locked(os.path.join(cfg.state, "vault.lock"), 0.05):  # free
                seen.append(found(*args))  # type: ignore[arg-type]
            return seen[-1]

        with (
            mock.patch.object(skillcatalog, "callable_names", listed),
            mock.patch.object(skillcatalog, "head", side_effect=AssertionError("read a skill")),
        ):
            self.prompt("/checkout the queue")
            for command in FIVE:
                self.bash(command)
            self.edit()
            self.assertEqual(seen, [])
            with open(self.path, "w", encoding="utf-8") as handle:
                handle.write("\n".join(self.lines) + "\n")
            self.run_card("{}", transcript=self.path)
        self.assertEqual(len(seen), 1)
        self.assertIn("checkout", seen[0])
        self.assertEqual(procrunio.load(cfg)["review"][0].get("led"), "checkout")

    def test_go_on_in_the_middle_of_a_skill_earns_nothing(self) -> None:
        self.prompt("work the queue")
        self.skill("apps/web:run-review")
        for command in FIVE[:2]:
            self.bash(command)
        self.prompt("looks good, go on")
        for command in FIVE[2:]:
            self.bash(command)
        self.assertEqual(self.judged(), ("led", "fired", "apps/web:run-review"))

    def test_steps_before_the_trigger_earn_nothing_without_times_either(self) -> None:
        self.write("procedures/review.md", proc().replace("[tool.py]", "[git push origin]"))
        self.prompt("work the queue")
        for command in (*FIVE, "git push origin main"):
            self.bash(command)
        for n, line in enumerate(self.lines):
            entry = json.loads(line)
            del entry["timestamp"]
            self.lines[n] = json.dumps(entry)
        self.assertEqual(self.judged(), ("unused", "fired", None))

    def test_its_own_skill_gets_the_run(self) -> None:
        self.prompt("work the queue")
        self.skill(OTHER)
        self.skill("juno-review")
        for command in FIVE:
            self.bash(command)
        self.assertEqual(self.judged(), ("ok", "skill", None))

    def test_the_trigger_in_the_prompt_injects_the_steps_first(self) -> None:
        self.prompt("run tool.py over the queue")
        for command in FIVE:
            self.bash(command)
        self.assertEqual(self.judged(), ("ok", "fired", None))

    def test_a_trigger_on_the_last_step_credits_nothing(self) -> None:
        self.write("procedures/review.md", proc().replace("[tool.py]", "[git push origin]"))
        self.prompt("work the queue")
        for command in (*FIVE, "git push origin main"):
            self.bash(command)
        self.assertEqual(self.judged(), ("unused", "fired", None))

    def test_a_new_prompt_ends_the_other_skill_s_influence(self) -> None:
        self.prompt("work the queue")
        self.skill(OTHER)
        self.prompt("run tool.py over the other queue")
        for command in FIVE:
            self.bash(command)
        self.assertEqual(self.judged(), ("ok", "fired", None))

    def test_a_subagent_s_skill_leads_nothing_in_the_main_session(self) -> None:
        self.prompt("run tool.py over the queue")
        self.skill(OTHER, agent_id="a1")
        for command in FIVE:
            self.bash(command)
        self.assertEqual(self.judged(), ("ok", "fired", None))
        self.assertEqual([r["agent"] for r in self.ledger(SID) if r["ev"] == "skill"], [True])

    def test_a_pointer_nobody_followed_is_no_use(self) -> None:
        self.write("procedures/review.md", proc(verified="test"))
        skillsync.reconcile(self.cfg())
        self.prompt("run tool.py over the queue")
        for command in FIVE:
            self.bash(command)
        self.assertEqual(self.judged(), ("unused", "fired", None))


if __name__ == "__main__":
    unittest.main()
