import json
import os
import time
import unittest
from typing import Any

from juno import config
from juno.adapters import armseg, armsio, firesio, ledgerio, reportio, topicsio
from juno.cmd import report as report_cmd
from juno.core import armmetrics, arms, effectmetrics, reportfmt
from tests.support import REPO
from tests.support.hooks import OTHER_SID, SID, HookCase
from tests.support.write import WriteCase
from tests.test_arms import prereg, put_arm

PITFALL = "- {} · triggers: {} · evidence; segment abcd1234 · 2026-01-0{}\n"
RULE = '- 2026-01-01 · {} · src: user abcd1234 · "quote"\n'


def load(name: str) -> dict[str, Any]:
    with open(os.path.join(REPO, "docs", "prereg", f"{name}.json"), encoding="utf-8") as handle:
        data: dict[str, Any] = json.load(handle)
        return data


class Withheld(HookCase):
    def setUp(self) -> None:
        super().setUp()
        self.write(
            "rules/topics/git.md",
            "# Rules: topic:git\ntriggers: git push\n" + RULE.format("Never force push"),
        )
        self.write(
            "pitfalls.md",
            "# Pitfalls\n\n"
            + PITFALL.format("Push needs a remote", "--force", 1)
            + PITFALL.format("Read the whole error first", "-", 2),
        )
        self.write(
            "knowledge/push.md", "---\ntitle: Push facts\ntriggers: git push\n---\nFirst line.\n"
        )
        self.cfg = config.load(self.env)

    def call(self, command: str = "git push --force origin x", **extra: object) -> str:
        fields = {"tool_name": "Bash", "tool_input": {"command": command}, "tool_use_id": "t1"}
        return self.context(
            self.hook("pre_tool_use", self.payload("PreToolUse", **{**fields, **extra}))
        )

    def start(self, **extra: object) -> str:
        return self.context(self.hook("session_start", self.payload("SessionStart", **extra)))

    def arm(self, feature: str, fraction: float, **over: Any) -> None:
        put_arm(self.sb.state, f"{feature}-value", fraction=fraction, feature=feature, **over)
        stamp = time.time_ns() + 10**9
        os.utime(os.path.join(self.sb.state, "arms"), ns=(stamp, stamp))

    def withheld(self) -> list[dict[str, Any]]:
        return [r for r in firesio.every_row(self.cfg) if r.get("withheld")]

    def test_off_side_injects_no_pitfall_and_logs_one_row_per_session(self) -> None:
        self.arm("pitfalls", 0.0)
        text = self.call()
        self.assertNotIn("Push needs a remote", text)
        self.assertIn("Push facts", text)
        self.call("git push --force origin y")
        rows = self.withheld()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["withheld"], "pitfalls-value")
        self.assertEqual((rows[0]["trigger"], rows[0]["sid"]), ("--force", SID))
        self.assertTrue(rows[0]["name"].startswith("pitfall-"))

    def test_off_side_still_gets_rules(self) -> None:
        self.arm("pitfalls", 0.0)
        self.arm("knowledge", 0.0)
        text = self.call()
        self.assertIn("Never force push", text)
        self.assertNotIn("Push facts", text)
        self.assertEqual(len(self.withheld()), 2)

    def test_a_withheld_item_is_no_injection_for_the_readers_of_the_fire_log(self) -> None:
        self.arm("pitfalls", 0.0)
        self.call()
        self.assertFalse([r for r in firesio.rows(self.cfg) if r["name"].startswith("pitfall-")])
        self.assertEqual(reportio.pitfall_repeats(self.cfg, 0, time.time() + 60), [])

    def test_on_side_equals_a_session_without_an_arm(self) -> None:
        bare = (self.start(), self.call())
        self.arm("pitfalls", 1.0)
        self.arm("knowledge", 1.0)
        fields = {"session_id": OTHER_SID}
        self.assertEqual(self.call(**fields), bare[1])
        block = topicsio.general_block(self.cfg, OTHER_SID)
        self.assertIn(block, bare[0])
        self.assertIn("Read the whole error first", block)
        self.assertEqual(self.withheld(), [])

    def test_a_subagent_takes_the_side_of_its_parent(self) -> None:
        self.arm("pitfalls", 0.0)
        self.assertNotIn("Push needs a remote", self.call(agent_id="agent-1"))
        self.assertEqual([r["agent"] for r in self.withheld()], ["subagent"])

    def test_a_subagent_logs_no_second_row_for_what_main_was_denied(self) -> None:
        self.arm("pitfalls", 0.0)
        self.call()
        self.call(agent_id="agent-1")
        self.assertEqual([r["agent"] for r in self.withheld()], ["main"])

    def test_the_pitfall_cap_counts_for_withheld_items(self) -> None:
        self.write(
            "pitfalls.md",
            "".join(PITFALL.format(f"Push lesson number {n}", "--force", 1) for n in range(5)),
        )
        self.arm("pitfalls", 0.0)
        self.call()
        self.assertEqual(len(self.withheld()), 3)

    def test_general_pitfalls_belong_to_the_feature(self) -> None:
        self.arm("pitfalls", 0.0)
        self.assertNotIn("Read the whole error first", self.start())
        self.assertEqual([r["name"] for r in self.withheld()], ["pitfalls-general"])
        self.start(source="resume")
        self.assertEqual(len(self.withheld()), 1)

    def test_a_stopped_arm_gives_the_items_back(self) -> None:
        self.arm("pitfalls", 0.0)
        self.assertNotIn("Push needs a remote", self.call())
        self.arm("pitfalls", 0.0, status="stopped")
        self.assertIn("Push needs a remote", self.call(session_id=OTHER_SID))
        self.assertIn("Read the whole error first", self.start(session_id=OTHER_SID))
        self.assertIn("Push needs a remote", self.call())  # the running session gets them too

    def test_a_session_keeps_its_side_after_a_resume_and_a_compact(self) -> None:
        self.arm("pitfalls", 0.0)
        self.start()
        self.call()
        for source in ("resume", "compact"):
            self.start(source=source)
            self.assertNotIn("Push needs a remote", self.call(), source)

    def test_a_session_older_than_the_arm_keeps_everything(self) -> None:
        self.start()
        self.arm("pitfalls", 0.0)
        self.assertIn("Push needs a remote", self.call())
        self.start(source="resume")
        self.assertEqual(self.withheld(), [])

    def test_a_call_without_hits_reads_no_arm(self) -> None:
        self.arm("pitfalls", 0.0)
        armsio.CACHE.clear()
        self.assertEqual(self.call("ls -la"), "")
        self.assertEqual(armsio.CACHE, {})

    def test_a_broken_arm_file_withholds_nothing(self) -> None:
        self.arm("pitfalls", 0.0)
        path = armsio.arm_path(self.cfg, "pitfalls-value")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{broken")
        armsio.CACHE.clear()
        self.assertIn("Push needs a remote", self.call())
        self.assertEqual(self.errors(), "")


class Independent(unittest.TestCase):
    def test_a_pitfalls_and_a_knowledge_arm_split_sessions_independently(self) -> None:
        cells = {(a, b): 0 for a in ("on", "off") for b in ("on", "off")}
        for i in range(4000):
            sid = f"session-{i}"
            cells[(arms.assign("a1" * 8, sid, 0.5), arms.assign("b2" * 8, sid, 0.5))] += 1
        for count in cells.values():
            self.assertAlmostEqual(count / 4000, 0.25, delta=0.03)


def unit(side: str, calls: int, fails: int, **more: Any) -> dict[str, Any]:
    counts = {"whole": True, "calls": calls, "fails": fails, "repeats": 0, "chars": 0, **more}
    return {"arms": {"a": side}, "cues": more.pop("cues", 0), "counters": {"a": counts}}


class Metric(unittest.TestCase):
    def rows(self) -> dict[str, dict[str, Any]]:
        return {
            "s1": unit("on", 40, 2, repeats=1, chars=900, shown=2, cues=1),
            "s2": unit("on", 60, 3, chars=300, shown=1),
            "s3": unit("off", 50, 10, repeats=4, withheld=3, cues=2),
            "s4": unit("off", 30, 6, repeats=2),
            "s5": unit("on", 5, 5),
            "s6": unit("off", 100, 90, whole=False),
        }

    def outcome(self, code: str = "fail_rate") -> dict[str, Any]:
        return armmetrics.METRICS[code]("a", {"rows": self.rows()})

    def test_rates_equal_the_hand_computed_values(self) -> None:
        out = self.outcome()
        self.assertEqual(out["n"], {"on": 2, "off": 2})
        self.assertEqual(out["estimate"]["on"]["fail_rate"], 5.0)  # 5 of 100 calls
        self.assertEqual(out["estimate"]["off"]["fail_rate"], 20.0)  # 16 of 80 calls
        self.assertEqual(out["difference"], -15.0)
        self.assertEqual(out["estimate"]["off"]["failure_repeats"], 3.0)
        self.assertEqual(out["estimate"]["on"]["user_corrections"], 0.5)
        self.assertEqual(out["estimate"]["on"]["injected_chars"], 600.0)
        self.assertEqual(out["estimate"]["off"]["withheld"], 3)

    def test_short_sessions_are_reported_apart(self) -> None:
        out = self.outcome()
        self.assertEqual(out["small"]["on"], {"sessions": 1, "fail_rate": 100.0})
        self.assertEqual(out["small"]["off"]["sessions"], 0)

    def test_every_registered_code_is_its_own_primary(self) -> None:
        for code in effectmetrics.CODES:
            out = self.outcome(code)
            sides = out["estimate"]
            self.assertEqual(out["difference"], sides["on"][code] - sides["off"][code], code)

    def steady(self, sessions: int) -> dict[str, dict[str, Any]]:
        """Every session has its side's rate: 5 on the on side, 20 on the off side."""
        rows = {f"n{i}": unit("on", 40, 2) for i in range(sessions)}
        return rows | {f"f{i}": unit("off", 50, 10) for i in range(sessions)}

    def test_no_conclusion_below_min_n_and_a_verdict_above_it(self) -> None:
        out = effectmetrics.effect("fail_rate", "a", {"rows": self.steady(12)})
        self.assertEqual(out["interval"], [-15.0, -15.0])
        self.assertIn("min_n is 13", " ".join(effectmetrics.lines(out, 13)))
        self.assertIn("excludes zero", " ".join(effectmetrics.lines(out, 12)))

    def test_a_handful_of_sessions_has_no_interval_whatever_min_n_says(self) -> None:
        for sessions in (1, 9):
            out = effectmetrics.effect("fail_rate", "a", {"rows": self.steady(sessions)})
            text = " ".join(effectmetrics.lines(out, 1))
            self.assertIsNone(out["interval"])
            self.assertEqual(out["side_intervals"], {"on": None, "off": None})
            self.assertIn("an interval needs 10 sessions per side", text)
            self.assertNotIn("zero", text)
        out = effectmetrics.effect("fail_rate", "a", {"rows": self.steady(10)})
        self.assertIsNotNone(out["interval"])

    def test_sessions_with_a_recall_of_the_withheld_kind_are_left_out_on_both_sides(self) -> None:
        rows = self.steady(12)
        rows |= {"r1": unit("off", 50, 50, recalled=True), "r2": unit("on", 50, 50, recalled=True)}
        out = effectmetrics.effect("fail_rate", "a", {"rows": rows})
        self.assertEqual(out["n"], {"on": 12, "off": 12})
        self.assertEqual(out["difference"], -15.0)
        text = " ".join(effectmetrics.lines(out, 12))
        self.assertIn("showed the withheld kind: on 1 sessions, off 1", text)

    def test_an_empty_arm_reports_without_failing(self) -> None:
        out = armmetrics.METRICS["fail_rate"]("a", {"rows": {}})
        self.assertIsNone(out["difference"])
        self.assertIn("no conclusion", " ".join(effectmetrics.lines(out, 1)))

    def test_the_interval_covers_the_difference_of_uneven_sessions(self) -> None:
        rows = {f"s{i}": unit("on" if i % 2 else "off", 50, i % 7) for i in range(80)}
        out = armmetrics.METRICS["fail_rate"]("a", {"rows": rows})
        low, high = out["interval"]
        self.assertLess(low, out["difference"])
        self.assertGreater(high, out["difference"])


class Ledger(WriteCase):
    def seed(self, sid: str, tools: int, fails: list[tuple[str, str]], side: str = "off") -> None:
        ledgerio.append(self.cfg, sid, {"ev": "start", "arms": {"pit": side}})
        for _ in range(tools):
            ledgerio.append(self.cfg, sid, {"ev": "tool", "name": "Bash", "agent": False})
        for tool, kind in fails:
            ledgerio.append(self.cfg, sid, {"ev": "fail", "tool": tool, "class": kind})

    def arm(self, **over: Any) -> None:
        put_arm(self.sb.state, "pit", feature="pitfalls", **over)
        path = armsio.arm_path(self.cfg, "pit")
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        data["prereg"] = {**load("pitfalls"), "min_n": 3}
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)

    def test_counts_come_from_the_ledger(self) -> None:
        self.arm()
        exits = [("Bash", "exit")] * 3
        self.seed("s1", 16, [*exits, ("Read", "other"), ("Bash", "interrupt")])
        ledgerio.append(self.cfg, "s1", {"ev": "inject", "chars": 120})
        ledgerio.append(self.cfg, "s1", {"ev": "inject", "chars": 80})
        row = armseg.build(self.cfg, "s1", 1.0) or {}
        counts = row["counters"]["pit"]
        self.assertEqual((counts["calls"], counts["fails"], counts["repeats"]), (20, 4, 2))
        self.assertEqual(counts["chars"], 200)

    def test_status_and_weekly_report_print_counts_and_no_conclusion(self) -> None:
        self.arm()
        self.seed("s1", 18, [("Bash", "exit")] * 2)
        self.seed("s2", 20, [], side="on")
        code, out = self.juno("arm", "status")
        self.assertEqual(code, 0, out)
        self.assertIn("segments on 1 / off 1", out)
        self.assertIn("no conclusion", out)
        self.assertIn("off: 1 sessions, failed calls per 100 calls 10.00", out)
        rows = report_cmd.described_arms(self.cfg)
        view = reportio.arm_view(self.cfg, rows, time.time(), 0, 1)
        text = "\n".join(reportfmt.arm_lines(view))
        self.assertIn("n on 1 / off 1 against min_n 3", text)
        self.assertIn("no conclusion", text)
        self.assertIn("difference (on minus off): -10.00", text)

    def test_the_shipped_pre_registrations_start(self) -> None:
        for name, feature in (("pitfalls", "pitfalls-value"), ("aa-items", "aa-items")):
            path = self.body_file(json.dumps(load(name)), f"{name}-p.json")
            extra = ["--feature", "pitfalls"] if name == "pitfalls" else []
            code, out = self.juno("arm", "start", feature, *extra, "--prereg", path)
            self.assertEqual(code, 0, out)
        self.assertEqual(arms.validate(load("knowledge"), armmetrics.METRICS), [])

    def test_an_aa_arm_counts_sessions_and_gates_nothing(self) -> None:
        put_arm(self.sb.state, "aa-items", fraction=0.0, feature="aa-items")
        path = armsio.arm_path(self.cfg, "aa-items")
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        data["prereg"] = {
            **prereg(assignment={"fraction": 0.0}),
            "metric": load("aa-items")["metric"],
        }
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        armsio.CACHE.clear()
        hit = ["pitfall-1234abcd", "pitfalls.md", ["git push"], "Text", "ev", "", ""]
        from juno.adapters import itemgate

        self.assertEqual(itemgate.screen(self.cfg, "s9", None, [hit], {}), [hit])
        ledgerio.append(self.cfg, "s9", {"ev": "start", "arms": {"aa-items": "off"}})
        row = armseg.build(self.cfg, "s9", 1.0) or {}
        self.assertTrue(row["counters"]["aa-items"]["whole"])


if __name__ == "__main__":
    unittest.main()
