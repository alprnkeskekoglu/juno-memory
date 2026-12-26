"""Phase 6: the curator ages, reviews and archives procedures; the procedures verbs."""

import json
import os
import time
import unittest

from juno.adapters import firesio, ledgerio, proccurator, procrunio, skillsync
from juno.core import proccurate, procfmt, skillfmt
from tests.test_writegate_cli import Base

DAY = 86400.0
NOW = time.time()
STEPS = ["Run `make deploy-staging`", "Run `./scripts/smoke.sh` against staging"]


def proc(slug: str, day: str = "2026-12-09", **fields: object) -> proccurate.Proc:
    return proccurate.Proc(slug, {"updated": day, **fields}, "1. Run `kubectl apply -f x`\n")


def ago(days: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(NOW - days * DAY))


def text(day: str, **extra: object) -> str:
    out = procfmt.procedure_text(
        "Deploy", day, "abcd1234", STEPS, ["deploy-staging"], [], "session", "user"
    )
    for key, value in extra.items():
        out = out.replace("---\n\n", f"{key}: {value}\n---\n\n", 1)
    return out


class Plan(unittest.TestCase):
    def test_stale_archive_and_pinned(self) -> None:
        procs = [proc("fresh", ago(1)), proc("old", ago(40)), proc("gone", ago(100)),
                 proc("kept", ago(400), pinned="true")]  # fmt: skip
        plan = proccurate.plan(procs, {}, {}, NOW, proccurate.Limits())
        self.assertEqual(plan.stale, {"old"})
        self.assertEqual(plan.archive, {"gone": "no use in 90 days"})

    def test_a_recent_run_keeps_it_fresh(self) -> None:
        runs = {"old": [{"sid": "a", "t": NOW - DAY, "outcome": "unused"}]}
        plan = proccurate.plan([proc("old", ago(200))], runs, {}, NOW, proccurate.Limits())
        self.assertEqual((plan.stale, plan.archive), (set(), {}))

    def test_review_then_archive_after_review_days(self) -> None:
        bad = [{"sid": s, "t": NOW, "outcome": o, "sha": s} for s, o in
               (("a", "ok"), ("b", "failed"), ("c", "failed"), ("d", "failed"))]  # fmt: skip
        self.assertTrue(proccurate.retiring(bad, 3))
        first = proccurate.plan([proc("x", ago(1))], {"x": bad}, {}, NOW, proccurate.Limits())
        self.assertEqual((first.review, first.archive), ({"x"}, {}))
        since = {"x": NOW - 31 * DAY}
        later = proccurate.plan([proc("x", ago(1))], {"x": bad}, since, NOW, proccurate.Limits())
        self.assertEqual(later.archive, {"x": "in review for 30 days"})

    def test_max_active_archives_the_longest_idle(self) -> None:
        procs = [
            proc("a", ago(1)),
            proc("b", ago(20)),
            proc("c", ago(5)),
            proc("p", ago(60), pinned="true"),
        ]
        plan = proccurate.plan(procs, {}, {}, NOW, proccurate.Limits(max_active=3))
        self.assertEqual(list(plan.archive), ["b"])

    def test_review_needs_the_current_text(self) -> None:
        bad = [{"sid": s, "t": NOW, "outcome": "failed", "sha": "A"} for s in "ab"]
        now = proccurate.Proc("x", {"updated": ago(1)}, "", "B")
        self.assertEqual(
            proccurate.plan([now], {"x": bad}, {}, NOW, proccurate.Limits()).review, set()
        )

    def test_uv_run_is_uv(self) -> None:
        self.assertEqual(proccurate.commands("1. Run `uv run pytest -q`\n"), ["uv"])

    def test_missing_commands_only_for_named_tools(self) -> None:
        body = "## Steps\n\n1. Run `kubectl apply -f x && ./run.sh`\n2. Run `cd x && ls`\n"
        self.assertEqual(proccurate.commands(body), ["kubectl"])
        self.assertEqual(proccurate.missing(body, lambda name: None), ["kubectl"])
        self.assertEqual(proccurate.missing(body, lambda name: "/bin/" + name), [])


class Pass(Base):
    def old_vault(self) -> None:
        procrunio.save(self.cfg, extra={"first": NOW - 200 * DAY})

    def test_the_first_pass_archives_nothing(self) -> None:
        self.put("procedures/gone.md", text(ago(100)))
        self.put("procedures/undated.md", text(""))
        self.assertEqual(proccurator.run_pass(self.cfg, ledgerio.fold(self.cfg, self.sid), NOW), "")
        self.assertNotIn("status:", self.get("procedures/gone.md"))

    def test_daily_pass_archives_with_one_run_id_and_undo_restores(self) -> None:
        self.old_vault()
        self.put("procedures/gone.md", text(ago(100)))
        self.put("procedures/fresh.md", text(ago(1)))
        seg = ledgerio.fold(self.cfg, self.sid)
        line = proccurator.run_pass(self.cfg, seg, NOW)
        self.assertIn("procedures/gone.md (no use in 90 days)", line)
        self.assertIn("status: archived", self.get("procedures/gone.md"))
        self.assertNotIn("status:", self.get("procedures/fresh.md"))
        self.assertEqual(proccurator.run_pass(self.cfg, seg, NOW), "")  # once a day
        run = line.split("juno undo --run ")[1].split("`")[0]
        self.ok("undo", "--run", run)
        self.assertNotIn("status: archived", self.get("procedures/gone.md"))
        later = proccurator.run_pass(self.cfg, seg, NOW + DAY)
        self.assertEqual(later, "")  # undone means keep: not archived again the next day
        self.assertNotIn("status: archived", self.get("procedures/gone.md"))

    def test_a_trigger_fire_keeps_it_alive(self) -> None:
        self.old_vault()
        self.put("procedures/gone.md", text(ago(100)))
        firesio.record(self.cfg, "procedure-gone", "deploy-staging", now=NOW - DAY)
        self.assertEqual(proccurator.run_pass(self.cfg, ledgerio.fold(self.cfg, self.sid), NOW), "")

    def test_the_undo_command_survives_a_long_list(self) -> None:
        line = proccurator.notice(
            {f"p{i}": "no use in 90 days" for i in range(12)}, "auto-1234abcd"
        )
        self.assertIn("`juno undo --run auto-1234abcd`", line[:120])
        self.assertIn("and 7 more", line)

    def test_a_private_segment_archives_nothing(self) -> None:
        self.old_vault()
        self.put("procedures/gone.md", text(ago(100)))
        ledgerio.append(self.cfg, self.sid, {"ev": "private", "why": "test"})
        self.assertEqual(proccurator.run_pass(self.cfg, ledgerio.fold(self.cfg, self.sid), NOW), "")

    def test_kind_off_archives_nothing(self) -> None:
        self.old_vault()
        self.set_config('[autonomy]\nkinds = ["triggers"]\n')
        self.put("procedures/gone.md", text(ago(100)))
        self.assertEqual(proccurator.run_pass(self.cfg, ledgerio.fold(self.cfg, self.sid), NOW), "")
        self.assertNotIn("status:", self.get("procedures/gone.md"))

    def test_stale_is_not_exported_unless_pinned(self) -> None:
        self.put("procedures/old.md", text(ago(40)))
        self.put("procedures/oldpin.md", text(ago(40), pinned="true"))
        self.assertEqual(skillsync.reconcile(self.cfg).written, ["oldpin"])


class Verbs(Base):
    WORDS = "hello there, this is the first typed prompt"

    def test_pin_archive_restore_and_list(self) -> None:
        self.put("procedures/deploy.md", text(ago(1)))
        self.ok("procedures", "pin", "deploy", "--evidence", self.WORDS)
        self.assertIn("pinned: true", self.get("procedures/deploy.md"))
        self.ok("procedures", "archive", "deploy", "--evidence", self.WORDS)
        self.assertFalse(os.path.exists(os.path.join(self.cfg.claude_dir, "skills", "juno-deploy")))
        out = self.ok("procedures", "list")
        self.assertIn("procedures/deploy.md · archived", out)
        self.ok("procedures", "restore", "deploy", "--evidence", self.WORDS)
        self.assertIn("status: active", self.get("procedures/deploy.md"))
        self.assertIn("deploy", procrunio.meta(self.cfg)["restored"])
        self.refused("procedures", "pin", "nope", "--evidence", self.WORDS)

    def test_merges(self) -> None:
        self.put("procedures/deploy.md", text(ago(1)))
        self.put("procedures/deploy-two.md", text(ago(1)))
        self.assertIn(
            "procedures/deploy-two.md ~ procedures/deploy.md", self.ok("procedures", "merges")
        )

    def test_list_shows_review(self) -> None:
        sha = skillfmt.sha(self.put_text("procedures/deploy.md", text(ago(1))))
        bad = [{"sid": s, "t": NOW, "outcome": "failed", "sha": sha} for s in "ab"]
        procrunio.save(self.cfg, runs={"deploy": bad})
        self.assertIn("procedures/deploy.md · review", self.ok("procedures", "list"))
        self.put("procedures/deploy.md", text(ago(0)))  # patched: a new text leaves review
        self.assertIn("procedures/deploy.md · active", self.ok("procedures", "list"))

    def test_list_row_counts_every_outcome_and_earned(self) -> None:
        sha = skillfmt.sha(self.put_text("procedures/deploy.md", text(ago(1))))
        runs = [{"sid": f"s{n}", "t": NOW, "outcome": "ok", "sha": "old"} for n in range(4)]
        runs += [{"sid": f"r{n}", "t": NOW, "outcome": "repaired", "sha": sha} for n in range(4)]
        procrunio.save(self.cfg, runs={"deploy": runs})
        out = self.ok("procedures", "list")
        self.assertIn("· 4 ok from an unknown source · 0 failed · 4 repaired · 0 unused", out)
        self.assertNotIn("earned", out)  # the ok runs were of an older text
        row = json.loads(self.ok("procedures", "list", "--json"))[0]
        self.assertEqual([row[k] for k in ("ok", "failed", "repaired", "unused")], [4, 0, 4, 0])
        self.assertFalse(row["earned"])
        runs = [{"sid": "a", "t": NOW, "outcome": "repaired", "sha": sha}]
        runs += [{"sid": "b", "t": NOW, "outcome": "failed", "sha": sha}]
        procrunio.save(self.cfg, runs={"deploy": runs})
        self.assertIn("· 0 ok · 1 failed · 1 repaired · 0 unused", self.ok("procedures", "list"))
        self.assertNotIn("irrelevant", self.ok("procedures", "list"))
        noise = {"sid": "n", "t": NOW, "outcome": "irrelevant", "sha": sha}
        procrunio.save(self.cfg, runs={"deploy": [*runs, noise]})
        self.assertIn("· 0 unused · 1 irrelevant", self.ok("procedures", "list"))
        self.assertEqual(json.loads(self.ok("procedures", "list", "--json"))[0]["irrelevant"], 1)
        procrunio.save(
            self.cfg, runs={"deploy": [{"sid": "c", "t": NOW, "outcome": "ok", "sha": sha}]}
        )
        self.assertIn(
            "· 1 ok from an unknown source · 0 failed · 0 repaired · 0 unused · earned",
            self.ok("procedures", "list"),
        )

    def put_text(self, rel: str, body: str) -> str:
        self.put(rel, body)
        return body


if __name__ == "__main__":
    unittest.main()
