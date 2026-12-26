"""The listing budget of procedure skills: Claude Code lists every skill's name and description in
context, within a budget of about 1% of the context window, and drops descriptions of the least
used skills on overflow. Juno keeps its own model-invocable procedure skills within
`[skills] listing_chars`: pinned first, then the latest clean run, then the newest; the rest are
still exported, reachable by `/juno-<slug>`, with no description in context."""

import json
import time

from juno import config
from juno.adapters import procrunio, skillsync, topicsio, vaultview
from juno.core import skillfmt, topics
from tests.test_skillsync import proc
from tests.test_writegate_cli import Base

INVOCABLE = "disable-model-invocation: false"


def dated(day: str, verified: str = "test", **extra: object) -> str:
    return proc(verified, **extra).replace("2026-12-09", day)


class Budget(Base):
    def rendered(self) -> dict[str, str]:
        return {slug: skill.content for slug, skill in skillsync.wanted(self.cfg).items()}

    def listed(self, out: dict[str, str]) -> set[str]:
        return {slug for slug, text in out.items() if INVOCABLE in text.splitlines()}

    def cost(self, text: str) -> int:
        return skillfmt.listing_chars(text)

    def ok_run(self, slug: str, ago: float) -> None:
        text = self.get(f"procedures/{slug}.md")
        runs = procrunio.load(self.cfg)
        row = {"sid": "s", "t": time.time() - ago, "outcome": "ok", "how": "skill"}
        runs[slug] = [{**row, "sha": skillfmt.sha(text)}]
        procrunio.save(self.cfg, runs=runs)

    def test_the_listing_stays_within_the_budget_and_the_rest_is_still_exported(self) -> None:
        self.set_config("[skills]\nlisting_chars = 300\n")
        for n in range(10):
            self.put(f"procedures/flow-{n}.md", dated(f"2026-12-{n + 1:02d}"))
        out = self.rendered()
        self.assertEqual(len(out), 10)
        listed = self.listed(out)
        self.assertTrue(listed)
        self.assertLessEqual(sum(self.cost(out[s]) for s in listed), 300)
        self.assertGreater(sum(self.cost(t.replace("true", "false")) for t in out.values()), 300)
        for slug in set(out) - listed:
            self.assertIn("disable-model-invocation: true", out[slug])

    def test_the_default_budget_holds_a_full_export_of_long_descriptions(self) -> None:
        long = "Deploying the payments service to the staging cluster after a schema migration "
        for n in range(24):
            self.put(
                f"procedures/flow-{n:02d}-with-a-fairly-long-procedure-slug.md",
                dated(f"2026-12-{n + 1:02d}").replace(
                    "when: Deploying a service to staging after a merge", f"when: {long * 3}"
                ),
            )
        out = self.rendered()
        self.assertEqual(len(out), 24)
        listed = self.listed(out)
        total = sum(self.cost(out[s]) for s in listed)
        self.assertLessEqual(total, 2500)
        self.assertLess(len(listed), 24)

    def test_pinned_and_recently_used_win_over_newer(self) -> None:
        self.put("procedures/newest.md", dated("2026-12-15"))
        self.put("procedures/newer.md", dated("2026-12-14"))
        self.put("procedures/pinned.md", dated("2026-12-01", pinned=True))
        self.put("procedures/used.md", dated("2026-12-02"))
        self.ok_run("used", 60)
        one = self.cost(self.rendered()["newest"].replace("true", "false"))
        self.set_config(f"[skills]\nlisting_chars = {2 * one + 2}\n")
        out = self.rendered()
        self.assertEqual(len(out), 4)
        self.assertEqual(self.listed(out), {"pinned", "used"})

    def test_a_later_clean_run_wins_over_an_earlier_one(self) -> None:
        self.put("procedures/early.md", dated("2026-12-15"))
        self.put("procedures/late.md", dated("2026-12-01"))
        self.ok_run("early", 7200)
        self.ok_run("late", 60)
        one = self.cost(self.rendered()["late"])
        self.set_config(f"[skills]\nlisting_chars = {one + 1}\n")
        self.assertEqual(self.listed(self.rendered()), {"late"})

    def test_a_clean_run_does_not_change_which_procedures_are_exported(self) -> None:
        self.set_config("[skills]\nmax_exported = 1\n")
        self.put("procedures/old.md", dated("2026-12-01"))
        self.put("procedures/new.md", dated("2026-12-15"))
        self.ok_run("old", 60)
        self.assertEqual(list(self.rendered()), ["new"])

    def test_a_budget_of_zero_exports_every_skill_by_name_only(self) -> None:
        self.set_config("[skills]\nlisting_chars = 0\n")
        self.put("procedures/deploy.md", dated("2026-12-10"))
        out = self.rendered()
        self.assertEqual(list(out), ["deploy"])
        self.assertIn("disable-model-invocation: true", out["deploy"])

    def test_a_skill_that_is_not_invocable_costs_nothing(self) -> None:
        self.put("procedures/manual.md", dated("2026-12-15", "user"))
        self.put("procedures/tested.md", dated("2026-12-01"))
        one = self.cost(self.rendered()["tested"])
        self.set_config(f"[skills]\nlisting_chars = {one}\n")
        out = self.rendered()
        self.assertEqual(self.listed(out), {"tested"})
        self.assertIn("disable-model-invocation: true", out["manual"])

    def test_a_demoted_skill_keeps_its_steps_injected(self) -> None:
        self.set_config("[skills]\nlisting_chars = 0\n")
        self.put("procedures/deploy.md", dated("2026-12-10"))
        skillsync.reconcile(self.cfg)
        hit: topics.Entry = [topics.PROCEDURE_PREFIX + "deploy", "procedures/deploy.md"]
        view = vaultview.DiskVault(self.cfg)
        self.assertEqual(topicsio.invocable_skills(self.cfg, view, [hit], None), {})

    def test_a_budget_change_reconciles_at_the_next_session(self) -> None:
        self.put("procedures/deploy.md", dated("2026-12-10"))
        skillsync.reconcile(self.cfg)
        self.assertIsNone(skillsync.maybe_reconcile(self.cfg))
        self.set_config("[skills]\nlisting_chars = 0\n")
        report = skillsync.maybe_reconcile(self.cfg)
        self.assertIsNotNone(report)
        assert report is not None
        self.assertEqual(report.written, ["deploy"])

    def test_listing_counts_what_is_on_disk(self) -> None:
        self.put("procedures/deploy.md", dated("2026-12-10"))
        self.put("procedures/manual.md", dated("2026-12-11", "user"))
        skillsync.reconcile(self.cfg)
        chars, listed, exported = skillsync.listing(self.cfg)
        self.assertEqual((listed, exported), (1, 2))
        self.assertEqual(chars, self.cost(self.rendered()["deploy"]))

    def test_listing_chars_reads_name_and_description(self) -> None:
        text = '---\nname: juno-x\ndescription: "a \\"b\\""\ndisable-model-invocation: false\n---\n'
        self.assertEqual(skillfmt.listing_chars(text), len("juno-x") + 2 + len('a "b"'))
        self.assertEqual(skillfmt.listing_chars(text.replace("false", "true")), 0)


class Doctor(Base):
    def skill_rows(self) -> list[tuple[str, str]]:
        _, out = self.juno("doctor", "--json", *self.sb.install_args())
        checks = json.loads(out)["checks"]
        return [(c["status"], c["detail"]) for c in checks if c["name"] == "skills"]

    def test_doctor_prints_the_listing_against_the_budget(self) -> None:
        self.put("procedures/deploy.md", dated("2026-12-10"))
        skillsync.reconcile(self.cfg)
        chars, _, _ = skillsync.listing(self.cfg)
        rows = self.skill_rows()
        line = [d for s, d in rows if "listing" in d]
        self.assertEqual(len(line), 1, rows)
        self.assertIn(f"{chars} of 2500 chars", line[0])
        self.assertIn("1 model-invocable", line[0])
        self.assertNotIn("WARN", [s for s, d in rows if "listing" in d])

    def test_doctor_warns_when_the_skills_on_disk_overflow_the_budget(self) -> None:
        self.put("procedures/deploy.md", dated("2026-12-10"))
        skillsync.reconcile(self.cfg)
        self.set_config("[skills]\nlisting_chars = 10\n")
        warned = [d for s, d in self.skill_rows() if s == "WARN" and "over" in d]
        self.assertEqual(len(warned), 1)
        self.assertIn("juno procedures sync", warned[0])


class Clamp(Base):
    def load(self, text: str) -> config.Config:
        self.set_config(text)
        return self.cfg

    def test_out_of_range_values_are_clamped_with_a_warning(self) -> None:
        cfg = self.load(
            "[skills]\nmax_exported = 60\ndescription_chars = 1000\nlisting_chars = -5\n"
        )
        self.assertEqual(cfg.get_int("skills", "max_exported"), 50)
        self.assertEqual(cfg.get_int("skills", "description_chars"), 500)
        self.assertEqual(cfg.get_int("skills", "listing_chars"), 0)
        self.assertEqual(len(cfg.warnings), 3, cfg.warnings)
        self.assertIn("skills.max_exported 60 is out of range 1-50; 50 used", cfg.warnings[0])

    def test_too_small_values_are_raised(self) -> None:
        cfg = self.load("[skills]\nmax_exported = 0\ndescription_chars = 10\n")
        self.assertEqual(cfg.get_int("skills", "max_exported"), 1)
        self.assertEqual(cfg.get_int("skills", "description_chars"), 60)

    def test_in_range_values_stay_without_a_warning(self) -> None:
        cfg = self.load("[skills]\nmax_exported = 1\ndescription_chars = 120\nlisting_chars = 0\n")
        self.assertEqual(cfg.get_int("skills", "max_exported"), 1)
        self.assertEqual(cfg.get_int("skills", "description_chars"), 120)
        self.assertEqual(cfg.warnings, [])

    def test_the_cap_holds_in_the_export(self) -> None:
        self.set_config("[skills]\nmax_exported = 500\nlisting_chars = 0\n")
        for n in range(55):
            self.put(f"procedures/flow-{n:02d}.md", dated("2026-12-10"))
        self.assertEqual(len(skillsync.wanted(self.cfg)), 50)


if __name__ == "__main__":
    import unittest

    unittest.main()
