"""A vault file that cannot be read is passed over, never taken for an empty one (#117, #120, #124)."""

import os
import unittest

from juno.adapters import emptyio, movedatesio, overflowio, refusallog, topicsio
from juno.adapters.vaultview import CountingVault
from juno.cmd import doctor_fires, doctor_health
from juno.core.errors import CAP, Refused
from tests.test_doctor_clears import fires
from tests.test_moved_dates import AUTO
from tests.test_overflow_subjects import REL, SCRIPT, Base, about_script, knowledge, profile

EMPTY = "---\ntitle: x\nrepos: [demo]\n---\n\n# x\n"


@unittest.skipIf(os.geteuid() == 0, "root reads every file")
class Unreadable(Base):
    def lock(self, rel: str) -> None:
        path = self.vp(rel)
        os.chmod(path, 0)
        self.addCleanup(lambda: os.path.exists(path) and os.chmod(path, 0o644))

    def test_the_empty_file_step_passes_over_it(self) -> None:
        self.put("knowledge/bad.md", EMPTY)
        self.put("knowledge/fine.md", EMPTY)
        self.lock("knowledge/bad.md")
        self.assertEqual(list(emptyio.find(self.cfg)), ["knowledge/fine.md"])
        emptyio.archive(self.cfg, lambda _: None)
        self.assertTrue(os.path.exists(self.vp("knowledge/bad.md")))
        self.assertFalse(os.path.exists(self.vp("knowledge/fine.md")))

    def test_an_archive_that_cannot_be_read_is_not_written_over(self) -> None:
        self.put("knowledge/fine.md", EMPTY)
        archive = "archive/rules/history.md"
        self.put("rules/topics/gone.md", "# Rules: topic:gone\ntriggers: a-b\n")
        self.put(archive, "# Rule history\n\n- kept\n")
        self.lock(archive)
        said: list[str] = []
        emptyio.archive(self.cfg, said.append)
        self.assertTrue(os.path.exists(self.vp("rules/topics/gone.md")))
        self.assertIn("cannot be read", "\n".join(said))
        self.assertEqual(emptyio.left(self.cfg), {"knowledge/fine.md"})

    def test_the_moved_dates_step_passes_over_a_file_or_its_profile(self) -> None:
        moved = f"---\nrepos: [%s]\nsources: [{AUTO}]\nverified: 2026-12-17\n---\n- It stops · 2026-10-20\n"
        for name in ("one", "two", "three"):
            self.put(f"projects/{name}.md", "---\nupdated: 2026-09-09\n---\n")
            self.put(f"knowledge/{name}-x.md", moved % name)
        self.lock("knowledge/one-x.md")
        self.lock("projects/two.md")
        found = movedatesio.plan(self.cfg, self.sb.vault)
        self.assertEqual([rel for rel, _ in found], ["knowledge/three-x.md"])

    def test_the_overflow_plan_passes_over_it(self) -> None:
        self.put(REL, profile(*about_script(3)))
        self.put("knowledge/demo-bad.md", knowledge(triggers="script.py"))
        self.put("projects/other.md", profile(*about_script(3)))
        self.lock("knowledge/demo-bad.md")
        self.lock("projects/other.md")
        items, over = overflowio.plans(self.cfg, "weekly", 0)
        self.assertEqual(over, {REL})
        self.assertEqual([g["file"] for g in items[0]["groups"]], [SCRIPT])

    def test_the_other_files_still_fire_and_it_does_when_it_can_be_read_again(self) -> None:
        self.put("knowledge/bad.md", knowledge(triggers="bad.sh"))
        self.put("knowledge/fine.md", knowledge(triggers="fine.sh"))
        self.lock("knowledge/bad.md")
        code, out = self.juno("doctor", "--json", *self.sb.install_args())
        self.assertIn('"checks"', out, code)
        self.assertEqual([e[1] for e in topicsio.index(self.cfg)], ["knowledge/fine.md"])
        os.chmod(self.vp("knowledge/bad.md"), 0o644)
        self.assertEqual(len(topicsio.index(self.cfg)), 2)

    def test_doctor_reads_past_an_unreadable_threads_file_and_a_fired_item(self) -> None:
        self.put("threads.md", "# Threads\n")
        self.put("knowledge/loud.md", knowledge(triggers="deploy"))
        refusallog.record(self.cfg, "thread add", Refused("full", CAP, kind="file"))
        fires(self, "knowledge-loud", "deploy", 400)
        self.assertIn("threads", [c[1] for c in doctor_health.refusal_checks(self.cfg)])
        self.lock("threads.md")
        self.lock("knowledge/loud.md")
        self.assertNotIn("threads", [c[1] for c in doctor_health.refusal_checks(self.cfg)])
        view = CountingVault(self.cfg)
        found = doctor_fires.fire_checks(self.cfg, view)
        self.assertFalse([c for c in found if c[0] == "WARN"])
        self.assertEqual(view.unreadable, {"knowledge/loud.md"})


if __name__ == "__main__":
    unittest.main()
