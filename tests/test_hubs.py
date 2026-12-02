import json
import os
import re
from typing import Any

from juno.adapters import hubsio
from juno.adapters.vaultview import DiskVault
from juno.core import hubs, packs
from juno.core.packs import Caps
from tests.support.write import WriteCase
from tests.test_extract import ExtractCase

PROFILE_A = "---\nrepo: a\n---\n## Purpose\nAlpha.\n## Decisions\n- 2026-01-01 use cents\n- two\n"
PROFILE_B = "---\nrepo: b\n---\n## Purpose\nBeta.\n"
HANDOFF = (
    "# Handoffs · a\n\n"
    "## 2026-11-01 10:00 · - · work · abcd1234\nRepos: a\nTickets: -\nDid it.\nLearned: none\n\n"
    "## 2026-11-03 09:30 · - · more · abcd1235\nRepos: a, b\nTickets: -\nDid more.\nLearned: none\n"
)
NOTE = "---\ndate: 2026-10-05\nrepos: [b]\n---\nA situational note.\n"
MOC_FILES = tuple(f"_generated/moc/{f}.md" for f in hubs.MOC_FOLDERS)


class HubCase(WriteCase):
    def seed(self) -> None:
        self.put("projects/a.md", PROFILE_A)
        self.put("projects/b.md", PROFILE_B)
        self.put("tasks/ABC-1.md", "---\ntitle: Fix refunds\nstatus: open\nrepos: [a]\n---\n# x\n")
        self.put("knowledge/money.md", "---\ntitle: Money\nrepos: [a]\n---\n- fact\n")
        self.put("knowledge/a-cache.md", "---\ntitle: Cache\n---\n- fact\n")
        self.put("notes/2026-10-05-n.md", NOTE)
        self.put("handoffs/a.md", HANDOFF)

    def digest(self) -> str:
        code, out = self.juno("digest")
        self.assertEqual(code, 0, out)
        return out

    def stat_all(self) -> dict[str, tuple[bytes, int]]:
        found = {}
        for rel in [*hubsio.existing(self.cfg), *MOC_FILES]:
            path = self.vp(rel)
            with open(path, "rb") as handle:
                found[rel] = (handle.read(), os.stat(path).st_mtime_ns)
        return found

    def retire(self, *paths: str) -> None:
        entries = [{"path": p, "by": None, "reason": "archived"} for p in paths]
        os.makedirs(self.sb.state, exist_ok=True)
        with open(os.path.join(self.sb.state, "retired.json"), "w", encoding="utf-8") as handle:
            json.dump({"v": 1, "generated": "x", "retired": entries}, handle)


class Content(HubCase):
    def test_hubs_list_what_belongs_to_each_repo(self) -> None:
        self.seed()
        self.digest()
        text = self.get("_generated/hubs/a.md")
        for line in (
            "- [[projects/a]] · a",
            "- [[projects/a#Decisions]] · 2 lines",
            "- [[tasks/ABC-1]] · open · Fix refunds",
            "- [[knowledge/money]] · Money",
            "- [[knowledge/a-cache]] · Cache",
            "- [[handoffs/a]] · 2026-11-03",
        ):
            self.assertIn(line, text)
        self.assertNotIn("notes/", text)
        self.assertIn("- [[notes/2026-10-05-n]]", self.get("_generated/hubs/b.md"))
        self.assertIn("- [[handoffs/a]] · 2026-11-03", self.get("_generated/hubs/b.md"))
        self.assertTrue(text.startswith("# Hub · a\n"))
        self.assertIn(hubs.HEADER, text)

    def test_mocs_and_index(self) -> None:
        self.seed()
        self.digest()
        notes = self.get("_generated/moc/notes.md")
        self.assertIn("## 2026-10\n- [[notes/2026-10-05-n]] ·", notes)
        knowledge = self.get("_generated/moc/knowledge.md")
        self.assertLess(knowledge.index("a-cache"), knowledge.index("money"))
        index = self.get("_generated/index.md")
        self.assertIn("- [[_generated/hubs/a]] ·", index)
        self.assertIn("- [[_generated/moc/knowledge]] · 2 files", index)

    def test_hidden_files_are_listed_nowhere(self) -> None:
        self.seed()
        self.put(
            "tasks/ABC-2.md", "---\ntitle: P\nstatus: open\nrepos: [a]\nvisibility: private\n---\n"
        )
        self.put("knowledge/arch.md", "---\ntitle: Old\nrepos: [a]\nstatus: archived\n---\n")
        self.put("knowledge/gone.md", "---\ntitle: Gone\nrepos: [a]\n---\n")
        self.retire("knowledge/gone.md")
        self.digest()
        for rel in (*hubsio.existing(self.cfg), "_generated/index.md"):
            text = self.get(rel)
            for hidden in ("ABC-2", "arch", "gone"):
                self.assertNotIn(hidden, text, rel)

    def test_a_long_section_is_capped(self) -> None:
        self.put("projects/a.md", PROFILE_A)
        for i in range(hubs.MAX_LINES + 3):
            self.put(f"notes/2026-10-05-n{i:03}.md", "---\nrepos: [a]\n---\nx\n")
        self.digest()
        text = self.get("_generated/hubs/a.md")
        self.assertEqual(text.count("- [[notes/"), hubs.MAX_LINES)
        self.assertIn("- 3 more\n", text)

    def test_titles_are_inert(self) -> None:
        self.seed()
        self.put(
            "knowledge/money.md", '---\ntitle: "X [[ghost]] a · b `c`"\nrepos: [a]\n---\n- f\n'
        )
        self.digest()
        for rel in ("_generated/hubs/a.md", "_generated/moc/knowledge.md"):
            line = next(x for x in self.get(rel).splitlines() if "knowledge/money" in x)
            self.assertNotIn("[[ghost", line)
            self.assertEqual(line.count(" · "), 1)
            self.assertNotIn("`", line)
            self.assertEqual(line.count("[["), 1)


class Stable(HubCase):
    def test_a_second_digest_changes_nothing_and_holds_no_time(self) -> None:
        self.seed()
        self.digest()
        first = self.stat_all()
        self.digest()
        self.assertEqual(self.stat_all(), first)
        for rel, (data, _) in first.items():
            self.assertIsNone(re.search(rb"\d\d:\d\d", data), rel)

    def test_a_deleted_profile_removes_its_hub(self) -> None:
        self.seed()
        self.digest()
        self.assertTrue(os.path.exists(self.vp("_generated/hubs/b.md")))
        os.remove(self.vp("projects/b.md"))
        self.digest()
        self.assertFalse(os.path.exists(self.vp("_generated/hubs/b.md")))
        self.assertTrue(os.path.exists(self.vp("_generated/hubs/a.md")))
        self.assertTrue(os.path.exists(self.vp("_generated/learned.md")))


class Doctor(HubCase):
    def doctor(self) -> dict[str, Any]:
        _, out = self.juno("doctor", "--json", *self.sb.install_args())
        return dict(json.loads(out))

    def lines(self, name: str) -> list[str]:
        return [c["detail"] for c in self.doctor()["checks"] if c["name"] == name]

    def seed_orphans(self) -> None:
        self.seed()
        self.put("notes/2026-10-06-lone.md", "---\ndate: 2026-10-06\n---\nNo owner.\n")
        self.put("ideas/x.md", "---\nstatus: open\n---\n## Idea\nLoose.\n")

    def unlinked(self) -> list[str]:
        return [x for x in self.lines("links") if "notes are not linked" in x or "unlinked:" in x]

    def test_hubs_do_not_change_the_unlinked_count_and_are_reported_apart(self) -> None:
        self.seed_orphans()
        before = self.unlinked()
        self.assertIn("stale; run juno digest", self.lines("hubs"))
        self.digest()
        self.assertEqual(self.unlinked(), before)
        (line,) = self.lines("hubs")
        self.assertEqual(
            line,
            "3 of 7 unlinked notes reach a repo or ticket hub; 4 only a folder MOC: "
            "ideas/x, notes/2026-10-06-lone, projects/a, projects/b",
        )
        found = self.doctor()
        self.assertEqual(
            (found["orphans"], found["orphans_hub"], found["orphans_unattributed"]), (7, 3, 4)
        )

    def test_the_stale_line_shows_only_while_a_visible_file_is_newer(self) -> None:
        self.seed()
        self.assertIn("stale; run juno digest", self.lines("hubs"))
        self.digest()
        self.assertEqual([x for x in self.lines("hubs") if "stale" in x], [])
        index = self.vp(hubs.INDEX_REL)
        os.utime(index, (1.0, os.stat(index).st_mtime - 10))
        self.assertIn("stale; run juno digest", self.lines("hubs"))
        self.digest()
        self.assertEqual([x for x in self.lines("hubs") if "stale" in x], [])


class Wired(ExtractCase):
    def test_a_card_run_that_writes_knowledge_updates_the_hub(self) -> None:
        self.write("projects/billing-api.md", "---\nrepo: billing-api\n---\n## Gotchas\n")
        self.start()
        item = {
            "file": "knowledge/money-rounding.md",
            "text": "Rounding is banker's rounding here",
            "evidence": "src/money.py",
            "title": "Money rounding",
            "repos": ["billing-api"],
        }
        self.ext(knowledge=[item])
        self.assertIn(
            "- [[knowledge/money-rounding]] · Money rounding",
            self.read("_generated/hubs/billing-api.md"),
        )

    def test_session_start_builds_stale_hubs_but_not_after_compact(self) -> None:
        self.write("projects/a.md", PROFILE_A)
        self.hook("session_start", self.payload("SessionStart", source="compact"))
        self.assertFalse(os.path.exists(self.vp("_generated/hubs/a.md")))
        out = self.hook("session_start", self.payload("SessionStart", source="startup"))
        self.assertTrue(os.path.exists(self.vp("_generated/hubs/a.md")))
        self.assertNotIn("_generated", self.context(out))

    def test_hubs_stay_out_of_the_linked_block_injection_and_search(self) -> None:
        self.set_config("[links]\nlinked_block = true\n")
        self.write("projects/billing-api.md", "---\nrepo: billing-api\n---\n## Purpose\nPay.\n")
        self.write(
            "tasks/ABC-111111.md",
            "---\ntitle: Fix\nstatus: open\nrepos: [billing-api]\n---\nSee [[billing-api]].\n",
        )
        os.makedirs(self.sb.state, exist_ok=True)
        with open(os.path.join(self.sb.state, "retired.json"), "w", encoding="utf-8") as handle:
            json.dump({"v": 1, "generated": "x", "retired": []}, handle)

        def pack() -> str:
            view = DiskVault(self.cfg())
            return packs.render_pack(view, Caps.from_config(self.cfg()), "repo", "billing-api", [])

        before = pack()
        self.assertIn("[Linked", before)
        hubsio.rebuild(self.cfg())
        self.assertIn("projects/billing-api", self.read("_generated/hubs/billing-api.md"))
        self.assertEqual(pack(), before)
        out = self.context(self.hook("session_start", self.payload("SessionStart")))
        self.assertNotIn("Hub ·", out)
        self.assertNotIn("_generated/hubs", out)
        self.assertNotIn("_generated/hubs", self.sb.cli("search", "billing")[1])
        self.assertNotIn("Hub ·", self.sb.cli("search", "Hub")[1])
