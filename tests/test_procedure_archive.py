"""#82 reopened: archiving a procedure is a decision that lasts. The session-end run follows the
reason and `covered_by` of an alike archived file, the user's own write is never held back, and
`merges` lists pairs with the same purpose. All fixtures are synthetic."""

import argparse
import json
import os
import time
import unittest

from juno.adapters import learnio, ledgerio, proccurator, procpool, procrunio, writelog
from juno.cmd import doctor_skills, undo
from juno.core import (
    doctor_learning,
    procarchive,
    procearn,
    procfmt,
    procmatch,
    procpurpose,
    skillfmt,
    vaultfmt,
)
from tests.support import procflows
from tests.support.cardcase import CardCase, card, with_extract
from tests.test_writegate_cli import QUOTE, Base

LOOP = procflows.ARCHIVED["board-review-loop"]


class Pattern(unittest.TestCase):
    """The fixtures score the way the six files in the issue do."""

    def test_scores_match_the_table_of_the_issue(self) -> None:
        for new, want in ((procflows.NEW_ONE, 6 / 7), (procflows.NEW_TWO, 1.0)):
            got = [
                procmatch.verdict(procflows.proc(new), procflows.proc(old))
                for old in procflows.ARCHIVED.values()
            ]
            self.assertEqual(got, [(want, "commands")] * 3 + [None])


class Pool(Base):
    def test_archived_files_are_a_pool_of_their_own(self) -> None:
        self.put("procedures/live.md", procflows.text(LOOP))
        self.put(
            "procedures/old.md",
            procflows.text(LOOP, status="archived", archived_reason="other", covered_by="live"),
        )
        self.put("procedures/older.md", procflows.text(LOOP, status="archived"))
        self.assertEqual(list(procpool.pool(self.cfg)), ["live"])
        found = procpool.archived(self.cfg)
        self.assertEqual(
            {s: (a.reason, a.covered_by) for s, a in found.items()},
            {"old": ("other", "live"), "older": ("copy", "")},
        )
        self.assertEqual(procpool.unexplained(self.cfg), ["older"])


class CardRun(CardCase):
    def archive(self, slug: str, lines: list[str], reason: str = "copy", **fields: str) -> str:
        extra = {"archived_reason": reason} if reason else {}
        text = procflows.text(lines, status="archived", **extra, **fields)
        self.write(f"procedures/{slug}.md", text)
        return text

    def propose(
        self, lines: list[str], slug: str = "new-flow", **extra: object
    ) -> tuple[dict[str, object], str]:
        self.dirty()
        item = procflows.item(slug, lines, **extra)
        procflows.seen_before(self.cfg(), item)
        raw = json.dumps({"procedures": [item]})
        ran = [(c, False) for c in procflows.COMMANDS]
        result, sections = learnio.apply(self.cfg(), self.seg(), raw, "-", [], commands=ran)
        return result, sections["procedures"]

    def files(self) -> list[str]:
        return sorted(n for n in os.listdir(self.vp("procedures")) if n.endswith(".md"))

    def test_a_copy_is_dropped_and_logged_with_both_slugs(self) -> None:
        for reason in ("copy", "obsolete"):
            before = self.archive("old-flow", LOOP, reason)
            result, status = self.propose(procflows.NEW_ONE)
            self.assertEqual(status, "dropped:archived_copy")
            self.assertEqual(
                result["archived_copy"],
                {"slug": "new-flow", "archived": "old-flow", "reason": reason},
            )
            self.assertEqual(self.files(), ["old-flow.md"])
            self.assertEqual(self.read("procedures/old-flow.md"), before)

    def test_another_flow_of_the_same_runner_is_no_copy(self) -> None:
        for runner in ("uv run", "uv run python", "npx tsx", "deno run"):
            slug = runner.replace(" ", "-")
            old = [
                "Build the icon set",
                *(f"Run `{runner} {n}.x`" for n in ("icons", "sprite", "cdn")),
            ]
            names = ("move-ledger", "seed-tenants", "verify-ledger")
            new = ["Move the tenant ledger", *(f"Run `{runner} {n}.x`" for n in names)]
            self.archive(f"icons-{slug}", old)
            self.dirty()
            item = procflows.item(f"ledger-{slug}", new)
            procflows.seen_before(self.cfg(), item)
            raw = json.dumps({"procedures": [item]})
            ran = [(f"{runner} {n}.x", False) for n in names]
            result, _ = learnio.apply(self.cfg(), self.seg(), raw, "-", [], commands=ran)
            self.assertNotIn("archived_copy", result, runner)

    def test_the_run_log_has_one_archived_copy_row(self) -> None:
        self.archive("old-flow", LOOP)
        self.dirty()
        data = {"procedures": [procflows.item("new-flow", procflows.NEW_ONE)]}
        path = procflows.transcript(self.sb.root, procflows.COMMANDS)
        row = self.run_card(with_extract(card(), data), transcript=path)
        self.assertEqual(self.sections(row)["procedures"], "dropped:archived_copy")
        self.assertEqual(
            (row["archived_copy"]["slug"], row["archived_copy"]["archived"]),
            ("new-flow", "old-flow"),
        )

    def test_no_reason_counts_as_copy(self) -> None:
        self.archive("old-flow", LOOP, reason="")
        self.assertEqual(self.propose(procflows.NEW_TWO)[1], "dropped:archived_copy")

    def test_neither_new_file_of_the_issue_is_written(self) -> None:
        for slug, lines in procflows.ARCHIVED.items():
            self.archive(slug, lines, reason="")
        for slug, lines in (("n-one", procflows.NEW_ONE), ("n-two", procflows.NEW_TWO)):
            self.assertEqual(self.propose(lines, slug)[1], "dropped:archived_copy", slug)
        self.assertEqual(self.files(), [f"{s}.md" for s in sorted(procflows.ARCHIVED)])

    def test_reason_other_lets_the_flow_be_written(self) -> None:
        before = self.archive("old-flow", LOOP, "other")
        self.assertEqual(self.propose(procflows.NEW_ONE)[1], "ok")
        self.assertEqual(self.files(), ["new-flow.md", "old-flow.md"])
        self.assertEqual(self.read("procedures/old-flow.md"), before)

    def test_reason_other_under_the_archived_slug_takes_a_free_one(self) -> None:
        before = self.archive("old-flow", LOOP, "other")
        result, status = self.propose(procflows.NEW_ONE, "old-flow")
        self.assertEqual(status, "ok")
        self.assertEqual(result["procedures"], {"written": ["old-flow-2"], "dropped": None})
        self.assertEqual(self.read("procedures/old-flow.md"), before)

    def test_the_same_slug_as_an_archived_copy_is_dropped_too(self) -> None:
        self.archive("old-flow", LOOP)
        self.assertEqual(self.propose(procflows.NEW_ONE, "old-flow")[1], "dropped:archived_copy")

    def test_covered_by_a_live_one_updates_that_one(self) -> None:
        """Also when the live file runs the same commands, which alone would drop it as alike."""
        self.archive("old-flow", LOOP, covered_by="b")
        self.write("procedures/b.md", procflows.text(procflows.NEW_TWO, when="A submission waits"))
        _, status = self.propose(procflows.NEW_ONE, pitfalls=["Compose reads the stored verdict"])
        self.assertEqual(status, "ok")
        self.assertEqual(self.files(), ["b.md", "old-flow.md"])
        text = self.read("procedures/b.md")
        self.assertIn("title: Submission pass with cost line", text)
        self.assertIn("when: A submission waits", text)
        self.assertIn("4. Generate outgoing text, `board.py compose <submission>`", text)
        self.assertIn("6. Report cost: `board.py usage <task>`", text)  # this run skipped it
        self.assertIn("- Compose reads the stored verdict", text)

    OTHER_WAY = (
        "Board review with the new CLI", "Run `reviewctl login`",
        "Run `reviewctl next` and read the item", "Run `reviewctl submit <item>`",
        "Confirm in the board that the card moved",
    )  # fmt: skip

    def test_a_covering_file_that_works_another_way_keeps_its_text(self) -> None:
        self.archive("old-flow", LOOP, "obsolete", covered_by="b")
        for extra in ({"pinned": "true"}, {}):
            live = procflows.text(list(self.OTHER_WAY), when="A submission waits", **extra)
            self.write("procedures/b.md", live)
            result, status = self.propose(procflows.NEW_ONE)
            self.assertEqual(status, "dropped:archived_copy")
            row = {"slug": "new-flow", "archived": "old-flow", "reason": "obsolete"}
            self.assertEqual(result["archived_copy"], {**row, "covered_by": "b"})
            self.assertEqual(self.read("procedures/b.md"), live)

    def test_it_gains_only_the_pitfalls_it_does_not_have(self) -> None:
        self.archive("old-flow", LOOP, "obsolete", covered_by="b")
        live = procflows.text(list(self.OTHER_WAY), pinned="true")
        self.write("procedures/b.md", live)
        lesson = "Compose reads the stored verdict"
        result, status = self.propose(procflows.NEW_ONE, pitfalls=[lesson])
        self.assertEqual((status, result["archived_covered"]["covered_by"]), ("ok", "b"))  # type: ignore[index]
        text = self.read("procedures/b.md")
        self.assertEqual(text, f"{live}\n## Pitfalls\n\n- {lesson}\n")
        self.assertEqual(
            self.propose(procflows.NEW_ONE, pitfalls=[lesson])[1], "dropped:archived_copy"
        )
        self.assertEqual(self.read("procedures/b.md"), text)
        fields, body = vaultfmt.parse_frontmatter(text)
        self.assertEqual(len(procpool.proc_of(fields, body).texts), len(self.OTHER_WAY))

    def test_pitfalls_are_added_in_their_own_section(self) -> None:
        body = "---\ntitle: x\n---\n\n## Steps\n\n1. a\n"
        checks = "\n## Verification\n\n- c\n"
        self.assertEqual(
            procfmt.with_pitfalls(body + checks, ["p"]),
            f"{body}\n## Pitfalls\n\n- p\n{checks}",
        )
        self.assertEqual(
            procfmt.with_pitfalls(f"{body}\n## Pitfalls\n\n- p\n{checks}", ["q"]),
            f"{body}\n## Pitfalls\n\n- p\n- q\n{checks}",
        )

    def test_covered_by_something_that_is_not_live_falls_back_to_the_reason(self) -> None:
        self.archive("old-flow", LOOP, covered_by="acme:board")
        result, status = self.propose(procflows.NEW_ONE)
        self.assertEqual(status, "dropped:archived_copy")
        self.assertEqual(result["archived_copy"]["covered_by"], "acme:board")  # type: ignore[index]

    def test_idle_comes_back_as_it_was_on_a_command_match(self) -> None:
        self.archive("old-flow", LOOP, "idle")
        result, status = self.propose(procflows.NEW_ONE)
        self.assertEqual(status, "ok")
        self.assertEqual(self.files(), ["old-flow.md"])
        self.assertEqual(self.read("procedures/old-flow.md"), procflows.text(LOOP))
        self.assertIn("old-flow", procrunio.meta(self.cfg())["restored"])
        self.assertEqual(result["archived_restored"]["archived"], "old-flow")  # type: ignore[index]

    def test_idle_comes_back_with_the_new_steps_on_a_word_match(self) -> None:
        before = self.archive("old-flow", LOOP, "idle", pinned="true")
        steps = [*LOOP[:4], "Assemble the message body and read it: `board.py compose <item>`"]
        self.assertEqual(self.propose([*steps, *LOOP[5:]])[1], "ok")
        text = self.read("procedures/old-flow.md")
        self.assertIn("4. Assemble the message body and read it", text)
        self.assertIn("pinned: true", text)
        self.assertFalse(vaultfmt.is_archived(vaultfmt.parse_frontmatter(text)[0]))
        self.assertNotIn("archived_reason", text)
        run = str(writelog.read(self.cfg())[-1]["run"])
        undo.undo_run(self.cfg(), argparse.Namespace(), self.seg(), run)
        self.assertEqual(self.read("procedures/old-flow.md"), before)

    def test_phrases_survive_every_way_through_the_archive(self) -> None:
        """#132: the user's own words are front matter the model never sees."""
        words = "[kuyruğu erit, sıradakini işle]"
        self.archive("old-flow", LOOP, "idle", asks=words)
        self.assertEqual(self.propose(procflows.NEW_ONE)[1], "ok")  # back as it was
        self.assertIn(f"asks: {words}", self.read("procedures/old-flow.md"))
        steps = [*LOOP[:4], "Assemble the message body and read it: `board.py compose <item>`"]
        self.archive("old-flow", LOOP, "idle", asks=words)
        self.assertEqual(self.propose([*steps, *LOOP[5:]])[1], "ok")  # back with new steps
        self.assertIn(f"asks: {words}", self.read("procedures/old-flow.md"))
        self.archive("old-flow", LOOP, covered_by="b")
        self.write("procedures/b.md", procflows.text(procflows.NEW_TWO, asks=words))
        self.assertEqual(self.propose(procflows.NEW_ONE)[1], "ok")  # the covering one, updated
        self.assertIn(f"asks: {words}", self.read("procedures/b.md"))

    def test_an_idle_file_comes_back_with_what_its_clean_run_is_worth(self) -> None:
        """#72: the same commands are earned, one step more is provisional."""
        text = procflows.text(LOOP)
        self.write("procedures/old-flow.md", text)
        ok = {"sid": "s", "t": 1.0, "outcome": "ok", "how": "skill", "src": "skill"}
        procrunio.save(self.cfg(), runs={"old-flow": [{**ok, "sha": skillfmt.sha(text)}]})
        procrunio.keep_last_ok(self.cfg())

        def level() -> str:
            now = self.read("procedures/old-flow.md")
            return procrunio.standings(self.cfg(), {"old-flow": now})["old-flow"].level

        self.archive("old-flow", LOOP, "idle")
        self.assertEqual(self.propose(procflows.NEW_ONE)[1], "ok")
        self.assertEqual(level(), procearn.EARNED)
        self.archive("old-flow", LOOP, "idle")
        more = [*LOOP, "Print the ledger with `board.py usage-log <item>`"]
        self.assertEqual(self.propose(more)[1], "ok")
        self.assertEqual(level(), procearn.PROVISIONAL)

    def test_a_private_archived_file_never_comes_back(self) -> None:
        self.archive("old-flow", LOOP, "idle", visibility="private")
        self.assertEqual(self.propose(procflows.NEW_ONE)[1], "dropped:path")

    def test_other_commands_are_another_flow_however_alike_the_words(self) -> None:
        old = ["Ship the site bundle", "Run `make bundle` for the site",
               "Upload the site bundle with `oldctl push site`",
               "Check the upload with `oldctl status site`"]  # fmt: skip
        new = [s.replace("oldctl", "newctl") for s in old]
        verdict = procmatch.verdict(procflows.proc(new), procflows.proc(old))
        self.assertEqual(verdict and verdict[1], "words")
        self.archive("old-flow", old, "obsolete")
        self.dirty()
        procflows.seen_before(self.cfg(), procflows.item("new-flow", new))
        raw = json.dumps({"procedures": [procflows.item("new-flow", new)]})
        ran = [(c, False) for c in ("make bundle", "newctl push site", "newctl status site")]
        sections = learnio.apply(self.cfg(), self.seg(), raw, "-", [], commands=ran)[1]
        self.assertEqual(sections["procedures"], "ok")

    def test_other_scripts_of_one_runner_are_another_flow(self) -> None:
        old = ["Asset work", "Execute `npm run build-icons` in web", "Then `npm run sprite`",
               "Finish: `npm run upload-cdn`"]  # fmt: skip
        ran = ["npm run migrate-ledger", "npm run seed-tenants", "npm run verify-ledger"]
        new = ["Release data", *(f"Run `{c}`" for c in ran)]
        for reason in ("copy", "idle"):
            before = self.archive("old-flow", old, reason)
            self.dirty()
            item = procflows.item("new-flow", new)
            procflows.seen_before(self.cfg(), item)
            raw = json.dumps({"procedures": [item]})
            commands = [(c, False) for c in ran]
            sections = learnio.apply(self.cfg(), self.seg(), raw, "-", [], commands=commands)[1]
            self.assertEqual(sections["procedures"], "ok", reason)
            self.assertEqual(self.read("procedures/old-flow.md"), before)
            os.unlink(self.vp("procedures/new-flow.md"))

    def test_the_prompt_names_only_live_procedures(self) -> None:
        self.archive("old-flow", LOOP)
        self.write("procedures/live-flow.md", procflows.text(LOOP))
        state = learnio.vault_state(self.cfg(), self.seg())
        self.assertIn("Procedure files: live-flow\n", state + "\n")


class Decide(unittest.TestCase):
    def test_commands_gone_from_the_machine_do_not_block_their_replacement(self) -> None:
        steps = ["Bundle and push", "Run `make bundle`", "Run `make sign`", "Run `oldctl push`"]
        mine = procflows.proc([s.replace("oldctl", "newctl") for s in steps])
        gone = procarchive.Archived(procflows.proc(steps), "copy", missing=("oldctl",))
        self.assertIsNone(procarchive.deciding(mine, {"old": gone}, ()))
        there = gone._replace(missing=())
        self.assertIsNotNone(procarchive.deciding(mine, {"old": there}, ()))

    def test_a_script_missing_from_path_still_blocks_its_own_copy(self) -> None:
        old = procarchive.Archived(procflows.proc(LOOP), "copy", missing=("board.py",))
        self.assertIsNotNone(
            procarchive.deciding(procflows.proc(procflows.NEW_TWO), {"old": old}, ())
        )

    def test_covered_wins_over_idle_and_idle_over_copy(self) -> None:
        one = procarchive.Archived(procflows.proc(LOOP), "copy")
        files = {"a": one, "b": one._replace(reason="idle"), "c": one._replace(covered_by="live")}
        mine = procflows.proc(procflows.NEW_ONE)
        for want in ("c", "b", "a"):
            hit = procarchive.deciding(mine, files, {"live"})
            self.assertEqual(hit and hit.slug, want)
            del files[want]

    def test_merging_into_a_longer_file_keeps_its_other_steps(self) -> None:
        live = ["Run `make a`", "Read the log", "Run `make b`", "Run `make c`"]
        new = ["Run `make b` twice", "Run `make extra`"]
        self.assertEqual(
            procarchive.merged(live, new, 12),
            ["Run `make a`", "Read the log", "Run `make b` twice", "Run `make extra`",
             "Run `make c`"],
        )  # fmt: skip
        self.assertEqual(len(procarchive.merged(live, new, 4)), 4)
        self.assertIsNone(procarchive.merged(live, ["Run `npm x`"], 12))

    def test_the_curator_calls_a_failing_one_other(self) -> None:
        self.assertEqual(procarchive.curator_reason("no use in 90 days"), "idle")
        self.assertEqual(procarchive.curator_reason("over 50 active procedures"), "idle")
        self.assertEqual(procarchive.curator_reason("in review for 30 days"), "other")


class Verbs(Base):
    def fields(self, slug: str) -> dict[str, object]:
        return dict(vaultfmt.parse_frontmatter(self.get(f"procedures/{slug}.md"))[0])

    def archive(self, *argv: str) -> str:
        return self.ok("procedures", "archive", *argv, "--evidence", QUOTE)

    def test_archive_stores_reason_and_cover_and_restore_removes_both(self) -> None:
        before = procflows.text(LOOP)
        self.put("procedures/a.md", before)
        self.put("procedures/b.md", procflows.text(procflows.NEW_TWO))
        self.archive("a", "--reason", "obsolete", "--covered-by", "b")
        got = self.fields("a")
        self.assertEqual(
            (got["status"], got["archived_reason"], got["covered_by"]),
            ("archived", "obsolete", "b"),
        )
        self.ok("procedures", "restore", "a", "--evidence", QUOTE)
        self.assertEqual(
            self.get("procedures/a.md"), before.replace("---\n\n", "status: active\n---\n\n", 1)
        )

    def test_archive_without_a_reason_is_a_copy_and_says_so(self) -> None:
        self.put("procedures/a.md", procflows.text(LOOP))
        self.assertIn("reason copy", self.archive("a"))
        self.assertEqual(self.fields("a")["archived_reason"], "copy")

    def test_several_files_and_a_reason_for_an_archived_one(self) -> None:
        self.put("procedures/a.md", procflows.text(LOOP, status="archived"))
        self.put("procedures/b.md", procflows.text(LOOP, status="archived"))
        self.archive("a", "b", "--reason", "other")
        self.assertEqual([self.fields(s)["archived_reason"] for s in "ab"], ["other", "other"])
        self.archive("a", "--covered-by", "acme:board")  # keeps the reason it has
        self.assertEqual(self.fields("a")["archived_reason"], "other")

    def test_the_reason_printed_is_the_one_stored(self) -> None:
        for had, want in (("idle", "copy"), ("other", "other"), ("obsolete", "obsolete")):
            self.put(
                "procedures/a.md", procflows.text(LOOP, status="archived", archived_reason=had)
            )
            self.assertIn(f"reason {want}:", self.archive("a"))
            self.assertEqual(self.fields("a")["archived_reason"], want)

    def test_fields_written_by_hand_are_read_and_removed_whole(self) -> None:
        clean = procflows.text(LOOP, status="active")
        for line in ("[b]", "\n  - b", "\n- b", "procedures/b.md", '"[[b]]"', "b"):
            text = procflows.text(LOOP, status="archived").replace(
                "---\n\n",
                f"covered_by: {line}\narchived_reason: [other]\n---\n\n".replace(": \n", ":\n"),
                1,
            )
            self.put("procedures/a.md", text)
            got = procpool.archived(self.cfg)["a"]
            self.assertEqual((got.covered_by, got.reason), ("b", "other"), line)
            self.archive("a", "--covered-by", "acme:board")
            self.assertEqual(procpool.archived(self.cfg)["a"].covered_by, "acme:board")
            self.assertNotIn("- b", self.get("procedures/a.md"))
            self.put("procedures/a.md", text)
            self.ok("procedures", "restore", "a", "--evidence", QUOTE)
            self.assertEqual(self.get("procedures/a.md"), clean)

    def test_a_file_of_any_name_can_be_given_a_reason(self) -> None:
        for slug in ("my_flow", "My flow"):
            self.put(f"procedures/{slug}.md", procflows.text(LOOP, status="archived"))
            self.assertEqual(procpool.unexplained(self.cfg), [slug])
            self.archive(slug, "--reason", "copy")
            self.assertEqual(procpool.unexplained(self.cfg), [])
        for bad in ("../core", "gone", ""):
            self.refused("procedures", "archive", bad, "--evidence", QUOTE)

    def test_cover_is_checked(self) -> None:
        self.put("procedures/a.md", procflows.text(LOOP))
        self.put("procedures/gone.md", procflows.text(LOOP, status="archived"))
        for cover in ("a", "gone", "two words", "web/run", "../x:y", "a/../x:y"):
            self.refused(
                "procedures", "archive", "a", "--covered-by", cover, "--evidence", QUOTE
            )  # fmt: skip
        for cover in ("acme:board", "apps/web:run-review", "my.plugin:deploy"):
            self.assertIn("name of a skill", self.archive("a", "--covered-by", cover))

    def write_flow(self, slug: str) -> str:
        ledgerio.append(self.cfg, self.sid, {"ev": "learn_cmd", "pid": "p-learn"})
        lines = procflows.NEW_ONE
        return self.ok("procedure", "--learn", "--slug", slug, "--title", lines[0], *lines[1:])

    def test_the_users_own_write_is_never_held_back(self) -> None:
        for reason in procfmt.REASONS:
            old = procflows.text(LOOP, status="archived", archived_reason=reason)
            self.put("procedures/old.md", old)
            out = self.write_flow("mine")
            self.assertIn("the archived procedures/old.md is alike", out)
            self.assertIn(f"archived as {reason}", out)
            self.assertIn("juno procedures restore old", out)
            self.assertEqual(self.get("procedures/old.md"), old)
            os.unlink(self.vp("procedures/mine.md"))

    def test_writing_an_archived_slug_brings_it_back(self) -> None:
        self.put("procedures/old.md", procflows.text(LOOP, status="archived"))
        self.assertIn("procedures/old.md was archived (copy)", self.write_flow("old"))
        self.assertNotIn("status", self.fields("old"))

    def test_the_curator_writes_the_reason(self) -> None:
        day = 86400.0
        now = time.time()
        old = time.strftime("%Y-%m-%d", time.localtime(now - 100 * day))
        procrunio.save(self.cfg, extra={"first": now - 200 * day})
        self.put("procedures/gone.md", procflows.text(LOOP).replace("2026-12-14", old))
        seg = ledgerio.fold(self.cfg, self.sid)
        self.assertIn("gone", proccurator.run_pass(self.cfg, seg, now))
        self.assertEqual(self.fields("gone")["archived_reason"], "idle")


class Doctor(Base):
    def test_files_without_a_reason_are_listed_until_they_have_one(self) -> None:
        self.put("procedures/a.md", procflows.text(LOOP, status="archived"))
        self.put("procedures/b.md", procflows.text(LOOP, status="archived"))
        (row,) = doctor_skills.archive_checks(self.cfg, [], time.time())
        self.assertIn("procedures/a.md, procedures/b.md", row[2])
        self.ok("procedures", "archive", "a", "b", "--reason", "copy", "--evidence", QUOTE)
        self.assertEqual(doctor_skills.archive_checks(self.cfg, [], time.time()), [])

    def test_a_held_back_flow_is_named_while_the_file_holds_it_back(self) -> None:
        now = time.time()
        rows = [{"t": now, "archived_copy": {"slug": "x", "archived": "a", "reason": "copy"}}]
        text = procflows.text(LOOP, status="archived", archived_reason="copy")
        self.put("procedures/a.md", text)
        self.assertIn("procedures/a.md", doctor_skills.archive_checks(self.cfg, rows, now)[0][2])
        self.ok("procedures", "restore", "a", "--evidence", QUOTE)
        self.assertEqual(doctor_skills.archive_checks(self.cfg, rows, now), [])

    def test_archived_copies_are_no_stall(self) -> None:
        now = time.time()
        row = {
            "t": now,
            "sections": {"procedures": "dropped:archived_copy"},
            "proposed": {"procedures": 1},
        }
        checks = doctor_learning.drop_checks([row] * 5, now)
        self.assertEqual([c[0] for c in checks], ["INFO"])


SAME = (  # one task made in two ways
    ("Publish a report to the wiki", "Publishing a finished report page to the team wiki",
     "Upload a markdown file to the wiki", "A markdown file should appear on the team wiki"),
    ("Publish a report to the wiki", "Publishing a finished report page to the team wiki",
     "Publish an HTML page to the wiki with its images", "An HTML page with images goes on the wiki"),
    ("Upload a markdown file to the wiki", "A markdown file should appear on the team wiki",
     "Share a page on the wiki through its API", "A page must be put on the wiki"),
    ("Review a candidate's take-home repo", "Reviewing a candidate's submitted take-home repo",
     "Assess a candidate repository and write feedback", "A candidate submitted a repository"),
    ("Review a candidate's take-home repo", "", "Assess a candidate repository", ""),
)  # fmt: skip
OTHER = (  # two tasks of one repo
    ("Deploy the API to staging", "Deploying the API to staging after a merge",
     "Deploy the API to production", "Deploying the API to production after a release"),
    ("Deploy the API", "Deploying the API after a merge",
     "Roll back the API", "Rolling back the API after a bad deploy"),
    ("Run the database migration", "Running a schema migration on the billing database",
     "Back up the billing database", "Backing up the billing database before a migration"),
    ("Import customers into billing", "Loading new customers into billing",
     "Import invoices into billing", "Loading new invoices into billing"),
    ("Import customers into billing", "", "Export customers from billing", ""),
    ("Add a feature flag", "A feature needs a flag",
     "Remove a feature flag", "A feature flag is fully rolled out"),
    ("Build the Android app", "", "Build the iOS app", ""),
    ("Create the monthly usage report", "", "Create the weekly usage report", ""),
    ("Update the API docs", "Regenerating the API docs after an endpoint change",
     "Update the API schema", "The API schema changed and needs regenerating"),
    ("Run the e2e tests against staging", "", "Run the load tests against staging", ""),
    ("Review the queue", "Working through the review queue",
     "Review a pull request", "A pull request needs a review"),
    ("Release a new CLI version", "Shipping a tagged version of the CLI",
     "Publish the CLI docs", "Publishing the CLI docs after a change"),
    ("Debug a failing CI job", "CI fails and the log is unclear",
     "Debug a failing cron job", "The nightly cron job fails"),
    ("Regenerate the golden prompts", "A prompt text changed",
     "Regenerate the search fixtures", "The search ranking changed"),
    ("Create a new service from the template", "", "Create a new database from a snapshot", ""),
    ("Rebuild the search index", "", "Rebuild the docs site", ""),
    ("Test the login flow", "Checking the login page",
     "Verify the login certificate", "Checking the login certificate"),
    ("Deploy the web app", "", "Deploy the worker app", ""),
    ("Release the Python SDK", "", "Release the Go SDK", ""),
    ("Create a release branch", "", "Create a feature branch", ""),
    ("Rotate the database password", "", "Rotate the signing password", ""),
    ("Sync customer data from the CRM", "", "Sync product data from the CRM", ""),
    ("Generate the invoice PDF", "", "Generate the receipt PDF", ""),
)  # fmt: skip


class Purpose(Base):
    def pair(self, row: tuple[str, str, str, str], repo: str = "tool") -> str:
        one, one_when, two, two_when = row
        self.put("procedures/one.md", procflows.text([one, "Run `alpha go`"], [repo], [], one_when))
        self.put("procedures/two.md", procflows.text([two, "Run `beta up`"], [repo], [], two_when))
        return self.ok("procedures", "merges")

    def test_one_task_made_in_two_ways_is_listed_as_the_same_purpose(self) -> None:
        for row in SAME:
            out = self.pair(row)
            self.assertIn("no procedures alike enough to merge", out)
            self.assertIn("same purpose", out, row)
            self.assertIn("procedures/one.md ~ procedures/two.md (repo tool", out)

    def test_two_tasks_of_one_repo_are_not(self) -> None:
        for row in OTHER:
            self.assertNotIn(" ~ ", self.pair(row), row)

    def test_it_needs_a_shared_repo_or_specific_trigger(self) -> None:
        def flow(row: tuple[str, str], repos: list[str], triggers: list[str]) -> procmatch.Proc:
            return procmatch.Proc([row[0], "Run `x`"], repos, triggers, row[1])

        one, two = SAME[0][:2], SAME[0][2:]
        shared = procpurpose.shared
        self.assertEqual(shared(flow(one, [], []), flow(two, [], [])), "")
        self.assertEqual(shared(flow(one, [], ["wiki"]), flow(two, [], ["wiki"])), "")
        self.assertEqual(
            shared(flow(one, ["api"], ["wiki-cli"]), flow(two, ["web"], ["wiki-cli"])), ""
        )
        self.assertIn("wiki-cli", shared(flow(one, [], ["wiki-cli"]), flow(two, [], ["wiki-cli"])))

    def test_a_pair_that_runs_the_same_commands_is_listed_once_as_a_merge(self) -> None:
        self.put("procedures/one.md", procflows.text(LOOP, ["tool"]))
        self.put("procedures/two.md", procflows.text([LOOP[0], *procflows.NEW_TWO[1:]], ["tool"]))
        out = self.ok("procedures", "merges")
        self.assertEqual(out.count(" ~ "), 1)
        self.assertNotIn("same purpose", out)


if __name__ == "__main__":
    unittest.main()
