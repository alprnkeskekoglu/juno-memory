"""After a Juno version change SessionStart names `juno migrate` once when the vault has pending
work: an older schema, protocol files that are an unedited older shipped version or missing, and
the one-off clean-ups. Nothing runs on its own; the line is confirmed like the other one-shot
notices (`noticeack`) and the version is recorded per state dir (`version-seen`)."""

import json
import os
import shutil
import time
from unittest import mock

import juno
from juno import config
from tests.support import REPO, slack, timing, trbench
from tests.support.hooks import SID
from tests.support.startcase import CrowdedStart

SECOND = "6b1d0c2e-0000-4000-8000-000000000012"
THIRD = "6b1d0c2e-0000-4000-8000-000000000013"
FOURTH = "6b1d0c2e-0000-4000-8000-000000000014"
MARKER = "version-seen"  # literals, so the hook tests run on code without the notice
SHOWN = "notices-shown.json"
UPDATED = "Juno updated to "
OLD_RULES = os.path.join(REPO, "tests", "fixtures", "protocol-rules-v5.md")
OLD_VAULT_FILES = os.path.join(REPO, "tests", "fixtures", "protocol-vault-files-v1.md")
CARD = (
    "## 2026-11-0{n} 10:00 · - · work {n} · cccc000{n}\nRepos: {repo}\nTickets: -\nLearned: none\n"
)


class Case(CrowdedStart):
    def setUp(self) -> None:
        super().setUp()
        os.makedirs(self.sb.state, exist_ok=True)

    def seen(self, version: str) -> None:
        with open(self.state_file(MARKER), "w", encoding="utf-8") as handle:
            handle.write(version + "\n")

    def outdate(self, name: str = "rules.md", source: str = OLD_RULES) -> None:
        shutil.copyfile(source, self.vp(f"protocol/{name}"))

    def schema(self, version: int) -> None:
        text = self.read("juno-brain.toml")
        old = next(line for line in text.splitlines() if line.startswith("schema_version"))
        self.write("juno-brain.toml", text.replace(old, f"schema_version = {version}"))

    def age_shown(self, hours: float) -> None:
        path = self.state_file(SHOWN)
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        for entry in data.values():
            entry["t"] -= hours * 3600
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)

    def update_line(self, text: str) -> str:
        found = [line for line in text.splitlines() if UPDATED in line]
        return found[0] if found else ""

    def cfg(self) -> config.Config:
        return config.load(dict(self.env))


class VersionChange(Case):
    def test_an_unchanged_version_offers_nothing(self) -> None:
        self.seen(juno.__version__)
        self.outdate()
        self.assertEqual(self.update_line(self.start(SID)), "")
        self.assertEqual(self.read_state(MARKER).strip(), juno.__version__)
        self.assertNotIn(MARKER, self.read_state(SHOWN))

    def test_an_outdated_protocol_file_gets_a_line_and_the_version_waits_for_a_prompt(self) -> None:
        self.seen("1.2.0")
        self.outdate()
        self.outdate("vault-files.md", OLD_VAULT_FILES)
        before = self.read("protocol/rules.md")
        line = self.update_line(self.start(SID))
        self.assertIn(f"Juno updated to {juno.__version__} (from 1.2.0)", line)
        self.assertIn("protocol/rules.md and protocol/vault-files.md can be updated", line)
        self.assertIn("`juno migrate --protocol`", line)
        self.assertIn("`--dry-run` first", line)
        self.assertIn("In your first reply, tell the user", line)
        self.assertNotIn("`juno migrate`", line)  # the schema is current
        self.assertEqual(self.read("protocol/rules.md"), before)  # nothing migrated
        self.assertEqual(self.read_state(MARKER).strip(), "1.2.0")
        self.prompt(SID, "thanks, let us carry on with the build")
        self.assertEqual(self.update_line(self.start(SECOND)), "")
        self.assertEqual(self.read_state(MARKER).strip(), juno.__version__)

    def test_nothing_pending_records_the_version_with_no_line(self) -> None:
        self.seen("1.2.0")
        self.assertEqual(self.update_line(self.start(SID)), "")
        self.assertEqual(self.read_state(MARKER).strip(), juno.__version__)
        self.assertNotIn(MARKER, self.read_state(SHOWN))

    def test_no_marker_counts_as_a_change(self) -> None:
        self.outdate()
        line = self.update_line(self.start(SID))
        self.assertIn(f"Juno updated to {juno.__version__}: protocol/rules.md can be", line)
        self.assertEqual(self.read_state(MARKER), "")

    def test_a_fresh_vault_has_nothing_pending(self) -> None:
        self.assertEqual(self.update_line(self.start(SID)), "")
        self.assertEqual(self.read_state(MARKER).strip(), juno.__version__)

    def test_an_older_schema_names_juno_migrate_and_migrates_nothing(self) -> None:
        self.seen("1.2.0")
        self.schema(11)
        line = self.update_line(self.start(SID))
        self.assertIn("the vault is at schema 11", line)
        self.assertIn("run `juno migrate` (it backs up the vault before each step)", line)
        self.assertIn("schema_version = 11", self.read("juno-brain.toml"))

    def test_a_newer_or_missing_schema_names_no_migrate(self) -> None:
        self.seen("1.2.0")
        self.schema(99)  # `juno migrate` refuses both
        self.assertEqual(self.update_line(self.start(SID)), "")
        self.seen("1.2.0")
        self.write("juno-brain.toml", "created = 2026-01-01\n")
        self.assertEqual(self.update_line(self.start(SECOND)), "")

    def test_an_edited_protocol_file_is_never_offered(self) -> None:
        self.seen("1.2.0")
        self.write("protocol/rules.md", self.read("protocol/rules.md") + "\n- My own line.\n")
        self.assertEqual(self.update_line(self.start(SID)), "")
        self.assertEqual(self.read_state(MARKER).strip(), juno.__version__)
        self.seen("1.2.0")
        self.outdate("vault-files.md", OLD_VAULT_FILES)
        line = self.update_line(self.start(SECOND))
        self.assertIn("protocol/vault-files.md can be updated", line)
        self.assertNotIn("rules.md", line)

    def test_a_missing_protocol_file_is_named(self) -> None:
        self.seen("1.2.0")
        os.unlink(self.vp("protocol/links.md"))
        self.assertIn("protocol/links.md is missing", self.update_line(self.start(SID)))

    def test_shown_again_a_day_later_until_confirmed(self) -> None:
        self.seen("1.2.0")
        self.outdate()
        self.assertTrue(self.update_line(self.start(SID)))
        self.assertEqual(self.update_line(self.start(SECOND)), "")  # same day, no prompt yet
        self.age_shown(25)
        self.assertTrue(self.update_line(self.start(THIRD)))
        self.assertEqual(self.read_state(MARKER).strip(), "1.2.0")

    def test_fixed_before_the_next_showing_records_the_version(self) -> None:
        self.seen("1.2.0")
        self.outdate()
        self.assertTrue(self.update_line(self.start(SID)))
        self.assertEqual(self.sb.cli("migrate", "--protocol")[0], 0)
        self.age_shown(25)
        self.assertEqual(self.update_line(self.start(SECOND)), "")
        self.assertEqual(self.read_state(MARKER).strip(), juno.__version__)

    def test_not_after_compact(self) -> None:
        self.seen("1.2.0")
        self.outdate()
        self.assertEqual(self.update_line(self.start(SID, source="compact")), "")

    def test_a_failing_check_never_breaks_the_start(self) -> None:
        from juno.adapters import updatenotice

        self.seen("1.2.0")
        with mock.patch.object(updatenotice, "pending", side_effect=RuntimeError("boom")):
            text = self.start(SID)
        self.assertIn("Juno segment id", text)
        self.assertIn("update-notice", self.errors())
        self.assertEqual(self.read_state(MARKER).strip(), "1.2.0")


class Cleanups(Case):
    """Each clean-up flag is named exactly when its `juno migrate --<flag>` would change
    something, and the line names commands only, never a vault file of the user's."""

    def flags(self) -> list[str]:
        from juno.adapters import updatenotice

        return updatenotice.pending(self.cfg())[2]

    def test_a_fresh_vault_needs_none(self) -> None:
        self.assertEqual(self.flags(), [])

    def test_card_copies_and_misfiled_cards(self) -> None:
        self.write("projects/alpha.md", "# alpha\n")
        self.write("handoffs/alpha.md", "# Handoffs · alpha\n\n" + CARD.format(n=1, repo="alpha"))
        self.write("handoffs/beta.md", "# Handoffs · beta\n\n" + CARD.format(n=1, repo="alpha"))
        self.assertEqual(self.flags(), ["cards"])
        self.assertEqual(self.sb.cli("migrate", "--cards")[0], 0)
        self.assertEqual(self.flags(), [])
        self.write("handoffs/alpha.md", "# Handoffs · alpha\n\n" + CARD.format(n=2, repo="gamma"))
        self.assertEqual(self.flags(), ["cards"])  # moves to handoffs/gamma.md

    def test_an_empty_handoff_file_counts_unless_a_link_names_it(self) -> None:
        self.write("handoffs/old.md", "# Handoffs · old\n")
        self.assertEqual(self.flags(), ["cards"])
        self.write("notes/2026-11-01-x.md", "# X\n\nSee [[old]].\n")
        self.assertEqual(self.flags(), [])

    def test_a_bodyless_note(self) -> None:
        self.write("notes/2026-11-01-empty.md", "---\ndate: 2026-11-01\n---\n\n")
        self.assertEqual(self.flags(), ["notes"])
        line = self.update_line(self.start(SID))
        self.assertIn("one-off clean-ups wait: `juno migrate --notes`", line)
        self.assertNotIn("2026-11-01-empty", line)

    def test_a_decision_file_a_profile_owns(self) -> None:
        self.write("projects/alpha.md", "# alpha\n")
        self.write(
            "decisions/beta.md", "## Current\n\n- use the queue (user pid00001, 2026-11-01)\n"
        )
        self.assertEqual(self.flags(), [])  # no owner: it stays
        self.write(
            "decisions/alpha.md", "## Current\n\n- use the queue (user pid00001, 2026-11-01)\n"
        )
        self.assertEqual(self.flags(), ["decisions"])
        self.assertEqual(self.sb.cli("migrate", "--decisions")[0], 0)
        self.assertEqual(self.flags(), [])

    def test_a_retired_output_style(self) -> None:
        settings = os.path.join(self.sb.home, ".claude", "settings.json")
        os.makedirs(os.path.dirname(settings), exist_ok=True)
        for style, flags in (("juno:juno-calm", []), ("juno:juno-witty", ["style"])):
            with open(settings, "w", encoding="utf-8") as handle:
                json.dump({"outputStyle": style}, handle)
            self.assertEqual(self.flags(), flags, style)

    def test_links_agree_with_the_migration(self) -> None:
        from juno.adapters import migratesteps, updatenotice

        self.write("projects/alpha.md", "# alpha\n")
        self.write("handoffs/alpha.md", "# Handoffs · alpha\n")
        self.write(
            "notes/2026-11-01-a.md", "# A\n\nIn code: `[[alpha]]`, and [[projects/alpha]].\n"
        )
        cases = (
            ("# B\n\nSee [[gamma]].\n", False),  # one file, or none, has the name
            ("# B\n\n```\n[[alpha]]\n```\n", False),  # fenced
            ("# B\n\nSee [[alpha|the service]].\n", True),
            ("# B\n\nSee [[Alpha#Gotchas]].\n", True),
        )
        for text, want in cases:
            self.write("notes/2026-11-02-b.md", text)
            for warm in (False, True):
                if warm:
                    from juno.adapters import linksio

                    linksio.link_map(self.cfg())
                got = updatenotice.links_pending(self.cfg())
                count, _ = migratesteps.exact_vault_links(self.sb.vault, lambda p, t: None, False)
                self.assertEqual(got, want, (text, warm))
                self.assertEqual(got, count > 0, (text, warm))


class Cost(Case):
    @timing
    def test_the_check_stays_cheap_on_600_files(self) -> None:
        from juno.adapters import linksio, noticeack, updatenotice

        trbench.build(self.sb.vault)
        for repo in ("alpha", "beta", "gamma"):  # shared names: the links check reads files
            self.write(f"projects/{repo}.md", f"# {repo}\n\nSee [[projects/{repo}]].\n")
            self.write(
                f"handoffs/{repo}.md", f"# Handoffs · {repo}\n\n" + CARD.format(n=1, repo=repo)
            )
        cfg = self.cfg()
        updatenotice.pending(cfg)  # imports, and the page cache
        cold = min(self.timed(lambda: updatenotice.pending(cfg)) for _ in range(3))
        linksio.link_map(cfg)
        warm = min(self.timed(lambda: updatenotice.pending(cfg)) for _ in range(3))
        self.assertEqual(updatenotice.pending(cfg), (None, [], []))
        self.assertLess(warm, slack(0.02))
        self.assertLess(cold, slack(0.04))
        self.seen(juno.__version__)
        same = min(self.timed(lambda: updatenotice.notice(cfg, time.time())) for _ in range(5))
        self.assertLess(same, slack(0.002))
        self.assertEqual(noticeack.confirmed(cfg, MARKER), juno.__version__)

    def timed(self, call: object) -> float:
        assert callable(call)
        begun = time.perf_counter()
        call()
        return time.perf_counter() - begun
