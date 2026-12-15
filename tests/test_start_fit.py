"""SessionStart fit (avenoxai/avenoxbeyin#1318, #1288, #1239): the RULES block leaves room for the
must-have CONTEXT lines, a pack with no room is still deferred to the next prompt, and doctor
measures the real start output block by block and checks the rule caps against the hook cap."""

import unittest
from unittest import mock

from juno import config
from juno.core import inject
from juno.handlers import delivery
from tests.support.hooks import SID
from tests.support.startcase import CrowdedStart

OTHER = "8a1c3f9e-0000-4000-8000-00000000c0de"
TRUNCATED = "[... Juno truncated"
SEGMENT = f"Juno segment id: {SID[:8]}."


class FitReport(unittest.TestCase):
    def test_each_block_is_whole_cut_or_dropped(self) -> None:
        text, fates = inject.fit_report(["a" * 40, "", "b" * 400, "c" * 40], 300)
        self.assertEqual(fates, ["whole", "", "cut", "dropped"])
        self.assertLessEqual(len(text), 300)
        self.assertEqual(text, inject.fit_blocks(["a" * 40, "", "b" * 400, "c" * 40], 300))

    def test_everything_fits(self) -> None:
        text, fates = inject.fit_report(["one", "two"], 100)
        self.assertEqual((text, fates), ("one\n\ntwo", ["whole", "whole"]))


class GreenDoctorButCut(CrowdedStart):
    """The reported case: doctor green (core 3469, global 4319), yet the start was cut."""

    def setUp(self) -> None:
        super().setUp()
        self.crowd()
        self.weekly_report()

    def test_doctor_rules_size_is_green(self) -> None:
        found = self.doctor(self.repo)
        self.assertTrue(found["rules size"].startswith("PASS"), found["rules size"])
        self.assertTrue(found["budget"].startswith("PASS"), found["budget"])

    def test_the_start_is_cut_but_the_pack_is_deferred_to_the_next_prompt(self) -> None:
        text = self.start(SID, self.repo)
        self.assertIn(TRUNCATED, text)
        self.assertIn(SEGMENT, text)
        self.assertNotIn("=== Juno pack: repo myrepo ===", text)
        self.assertEqual(
            [(e["key"], e["mode"]) for e in self.packs_of(SID)], [("repo:myrepo", "pointer")]
        )
        follow = self.prompt(SID, "please look at the build again", self.repo)
        self.assertIn("=== Juno pack: repo myrepo ===", follow)
        self.assertIn("gotcha 059", follow)
        modes = [(e["key"], e["mode"]) for e in self.packs_of(SID)]
        self.assertEqual(modes, [("repo:myrepo", "pointer"), ("repo:myrepo", "full")])

    def test_doctor_names_the_cut_and_dropped_start_blocks(self) -> None:
        found = self.doctor(self.repo)
        level, _, detail = found["start fit"].partition(" ")
        self.assertEqual(level, "WARN", detail)
        self.assertIn("repo myrepo", detail)
        self.assertIn("self cut", detail)
        self.assertRegex(detail, r"pack (dropped|deferred)")


class DoctorParity(CrowdedStart):
    """Doctor's dry render and the real start keep and cut the same blocks (no one-shot notice,
    no greeting: those are left out of the dry render)."""

    def setUp(self) -> None:
        super().setUp()
        self.crowd()

    def test_doctor_agrees_with_the_real_start(self) -> None:
        from juno.handlers import session_start

        cfg = config.load(dict(self.env))
        blocks, fates, size = session_start.dry_start(cfg, self.repo)
        text = self.start(SID, self.repo, source="resume")
        self.assertEqual(size, len(text))
        checked = 0
        for (name, block), fate in zip(blocks, fates, strict=True):
            if name in ("rules", "session") or not block:
                continue
            first = block.splitlines()[1] if "\n" in block else block
            if fate == "whole":
                self.assertIn(block, text, name)
            elif fate == "cut":
                self.assertIn(first, text, name)
                self.assertNotIn(block, text, name)
            else:
                self.assertNotIn(first, text, name)
            checked += 1
        self.assertGreaterEqual(checked, 3)
        self.assertIn("cut", fates)
        detail = self.doctor(self.repo)["start fit"]
        self.assertIn("pack dropped", detail)
        self.assertNotIn("=== Juno pack", text)
        self.assertEqual([e.get("shown") for e in self.packs_of(SID)], [False])

    def test_the_dry_render_writes_nothing(self) -> None:
        import os

        from juno.handlers import session_start

        def snapshot() -> dict[str, float]:
            out = {}
            for top in (self.sb.state, self.sb.vault):
                for base, _, files in os.walk(top):
                    for name in files:
                        path = os.path.join(base, name)
                        out[path] = os.stat(path).st_mtime_ns
            return out

        other = self.make_repo("loose", "main", root=os.path.join(self.sb.root, "elsewhere"))
        cfg = config.load(dict(self.env))
        before = snapshot()
        from tests.support import REPO  # a git checkout outside temp: auto-detected

        for cwd in (self.repo, other, self.projects, self.work, REPO):
            session_start.dry_start(cfg, cwd)
        self.assertEqual(snapshot(), before)


class OverviewFit(CrowdedStart):
    """An overview squeezed under `overview_chars` by the blocks before it is a cut, though the
    fit itself keeps it whole."""

    def setUp(self) -> None:
        super().setUp()
        self.crowd()
        self.write("self/values.md", "# Values\n")
        for n in range(30):
            self.write(
                f"tasks/ABC-{200 + n}.md",
                f"---\ntitle: Open task number {n} with a long enough title\nstatus: open\n---\n",
            )

    def test_doctor_names_the_squeezed_overview(self) -> None:
        text = self.start(SID, self.projects, source="resume")
        overview = text[text.index("=== Juno overview") :]
        self.assertIn(TRUNCATED, overview)
        self.assertNotIn(TRUNCATED, text[: text.index("=== Juno overview")])
        detail = self.doctor(self.projects)["start fit"]
        self.assertTrue(detail.startswith("WARN"), detail)
        self.assertIn("overview cut", detail)

    def test_an_overview_with_room_passes(self) -> None:
        self.write("rules/global.md", "")
        detail = self.doctor(self.projects)["start fit"]
        self.assertTrue(detail.startswith("PASS"), detail)
        self.assertIn("overview: ", detail)


class RaisedCoreChars(CrowdedStart):
    """core_chars 4400 with global rules at their 5000 cap: RULES took the whole hook cap."""

    def setUp(self) -> None:
        super().setUp()
        self.crowd(core=6000, rules=9000)
        self.set_config("[caps]\ncore_chars = 4400\n")
        self.label = self.weekly_report()

    def test_the_segment_and_vault_lines_always_reach_the_session(self) -> None:
        text = self.start(SID, self.repo)
        self.assertLessEqual(len(text), 9500)
        self.assertIn(SEGMENT, text)
        self.assertIn(f"Juno vault: {self.sb.vault}.", text)
        self.assertIn(inject.CONTEXT_LABEL, text)
        self.assertTrue(text.startswith(inject.RULES_LABEL))

    def test_the_pack_is_deferred(self) -> None:
        self.start(SID, self.repo)
        self.assertEqual(
            [(e["key"], e["mode"]) for e in self.packs_of(SID)], [("repo:myrepo", "pointer")]
        )
        self.assertIn("=== Juno pack: repo myrepo ===", self.prompt(SID, "go on", self.repo))

    def test_doctor_warns_that_the_rule_caps_leave_no_context_room(self) -> None:
        found = self.doctor(self.repo)
        level, _, detail = found["rules caps"].partition(" ")
        self.assertEqual(level, "WARN", detail)
        self.assertIn("core_chars 4400", detail)
        self.assertIn("global_rules_chars 5000", detail)
        self.assertIn("hook_output_chars 9500", detail)

    def test_doctor_start_fit_warns(self) -> None:
        self.assertTrue(self.doctor(self.repo)["start fit"].startswith("WARN"))


class RuleCapsCheck(CrowdedStart):
    def test_default_caps_pass(self) -> None:
        found = self.doctor()
        self.assertTrue(found["rules caps"].startswith("PASS"), found["rules caps"])

    def test_default_caps_fit_the_reserve_exactly_enough(self) -> None:
        cfg = config.load(dict(self.env))
        rules = cfg.get_int("caps", "core_chars") + cfg.get_int("caps", "global_rules_chars")
        need = rules + inject.RULES_OVERHEAD + inject.CONTEXT_MIN
        self.assertLessEqual(need, cfg.get_int("caps", "hook_output_chars"))

    def test_a_fresh_vault_has_a_green_start_fit(self) -> None:
        found = self.doctor()
        self.assertTrue(found["start fit"].startswith("PASS"), found["start fit"])

    def test_the_reserve_covers_the_must_have_lines(self) -> None:
        head = inject.context_block(
            ["Juno segment id: 12345678. " + "x" * 170, "Juno vault: /a/typical/vault/path."]
        )
        self.assertLessEqual(len(head) + 2, inject.CONTEXT_MIN)


class DeferredPointer(CrowdedStart):
    def setUp(self) -> None:
        super().setUp()
        self.crowd()

    def test_a_pointer_with_no_room_is_recorded_as_deferred(self) -> None:
        from juno.adapters import ledgerio
        from juno.adapters.vaultview import DiskVault

        cfg = config.load(dict(self.env))
        seg = ledgerio.fold(cfg, SID)
        text = delivery.deliver_packs(cfg, DiskVault(cfg), seg, [("repo", "myrepo")], 10)
        self.assertEqual(text, "")
        self.assertEqual(
            [(e["key"], e["mode"]) for e in self.packs_of(SID)], [("repo:myrepo", "pointer")]
        )
        self.assertEqual(delivery.deferred_packs(ledgerio.fold(cfg, SID)), [("repo", "myrepo")])

    def test_at_the_full_pack_cap_nothing_is_deferred(self) -> None:
        from juno.adapters import ledgerio
        from juno.adapters.vaultview import DiskVault

        cfg = config.load(dict(self.env))
        seg = ledgerio.fold(cfg, SID)
        seg.full_packs = 99
        with mock.patch.object(delivery.ledgerio, "record") as record:
            delivery.deliver_packs(cfg, DiskVault(cfg), seg, [("repo", "myrepo")], 10)
        record.assert_not_called()


if __name__ == "__main__":
    unittest.main()
