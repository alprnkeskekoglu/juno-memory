"""Issue #123: a doctor warning about threads or fires describes the state now, and names a
command that changes it."""

import json
import os
import shlex
import time

from juno.adapters import firesio, healthio, queues, refusallog, vault
from juno.cmd import doctor_health
from juno.core import topics
from juno.core.errors import CAP, Refused
from tests.support.doctor_rows import QUOTE, fires
from tests.support.write import WriteCase

HISTORY = "archive/rules/history.md"
RULE = '- 2026-01-01 · Keep the typed output short · src: user abcd1234 · "q"'
TOPIC = "rules/topics/typed.md"
LINE = "- {} · triggers: {} · x; segment abcd1234 · 2026-01-01"
TEXT = "Use the lease flag"
OTHER = "Pin the tool version in the lock file"


def topic(triggers: str, *rules: str) -> str:
    return f"# Rules: topic:typed\ntriggers: {triggers}\n\n" + "\n".join(rules or (RULE,)) + "\n"


class Base(WriteCase):
    def ok(self, *argv: str) -> str:
        code, out = self.juno(*argv)
        self.assertEqual(code, 0, out)
        return out

    def refused(self, *argv: str) -> str:
        code, out = self.juno(*argv)
        self.assertEqual(code, 2, out)
        return out

    def wid(self, out: str) -> str:
        return out.split("(write ")[1].split(";")[0]

    def checks(self, name: str, status: str = "") -> list[str]:
        _, out = self.juno("doctor", "--json", *self.sb.install_args())
        return [
            c["detail"]
            for c in json.loads(out)["checks"]
            if c["name"] == name and status in ("", c["status"])
        ]

    def run_printed(self, detail: str, words: str = QUOTE) -> str:
        """Run the command a warning prints, with the user's words in the placeholder."""
        command = detail[detail.index("juno ") :].replace('"<your words>"', shlex.quote(words))
        return self.ok(*shlex.split(command)[1:])


class Threads(Base):
    def fill(self, count: int) -> None:
        lines = "".join(
            f"- [t{n}] open question number {n} about things · since 2026-12-01\n"
            for n in range(count)
        )
        self.put("threads.md", "# Threads\n\n" + lines)

    def refuse(self, count: int) -> None:
        for _ in range(count):
            refusallog.record(self.cfg, "thread add", Refused("full", CAP, kind="file"))

    def test_an_emptied_file_is_not_called_full(self) -> None:
        self.refuse(11)
        self.fill(0)
        found = self.checks("threads")
        self.assertFalse([d for d in found if "full" in d], found)
        self.assertFalse([d for d in found if "held" in d], found)
        [info] = [d for d in self.checks("threads", "INFO") if "refused" in d]
        self.assertIn("11 new threads were refused in the last 7 days", info)
        self.assertIn("0 open lines now (cap 30)", info)

    def test_a_file_at_its_cap_is_called_full_and_closing_one_clears_it(self) -> None:
        self.fill(30)
        self.refuse(1)
        [warn] = [d for d in self.checks("threads", "WARN") if "threads.md is full" in d]
        self.assertIn("1 threads were refused in the last 7 days", warn)
        self.assertNotIn("held", warn)  # none is waiting
        self.assertIn("juno thread close --line", warn)
        self.ok(
            *("thread", "close", "--line", "3", "--was", "open question number 0"),
            *("--evidence", QUOTE),
        )
        self.assertFalse([d for d in self.checks("threads") if "is full" in d])

    def test_held_threads_are_named_only_while_they_wait(self) -> None:
        self.fill(30)
        self.refused("thread", "add", "--tag", "app", "some new open question here")
        [warn] = [d for d in self.checks("threads", "WARN") if "threads.md is full" in d]
        self.assertIn("1 held until a slot frees", warn)
        queues.write(self.cfg, queues.RULES, [])
        [warn] = [d for d in self.checks("threads", "WARN") if "threads.md is full" in d]
        self.assertNotIn("held", warn)

    def test_a_refusal_of_another_vault_or_an_older_schema_is_not_counted(self) -> None:
        self.refuse(3)
        [row] = refusallog.read(self.cfg)[:1]
        schema = vault.schema_version(self.cfg.vault)
        assert schema is not None
        self.assertEqual(row["schema"], schema)
        rows = [
            {**row, "vault": "00000000"},
            {**row, "schema": schema - 1},
            {k: v for k, v in row.items() if k not in ("vault", "schema")},  # an older Juno's row
            row,
        ]
        with open(refusallog.path(self.cfg), "w", encoding="utf-8") as handle:
            handle.writelines(json.dumps(r) + "\n" for r in rows)
        self.assertEqual(len(healthio.refusal_rows(self.cfg, time.time())), 2)
        self.fill(30)
        full = [c for c in doctor_health.refusal_checks(self.cfg) if c[1] == "threads"]
        self.assertIn("2 threads were refused", full[0][2])


class RuleTriggers(Base):
    def triggers(self, *argv: str) -> tuple[int, str]:
        words = f"set the triggers of that rule to {argv[1]}"
        if argv[0] == "--add":
            words = f"add {argv[1]} to the triggers of that rule"
        self.prompt(words, "pid00090")
        return self.said(words, *argv)

    def said(self, quote: str, *argv: str) -> tuple[int, str]:
        return self.juno("rule", "triggers", "--scope", "topic:typed", *argv, "--quote", quote)

    def test_words_that_do_not_order_the_change_are_refused(self) -> None:
        self.put(TOPIC, topic("deploy, release-train, kubectl"))
        before = self.get(TOPIC)
        for n, (words, argv) in enumerate(
            (
                ("please deploy the service to staging now", ("--set", "zz-nothing")),
                ("deploy, release-train and kubectl are all down", ("--set", "zz-nothing")),
                ("the rule about triggers is really annoying me", ("--set", "zz-nothing")),
                ("drop deploy from the triggers of that rule", ("--set", "zz-nothing")),
                ("drop deploy from the triggers of that rule", ("--set", "kubectl, release")),
                ("drop deploy from the triggers of that rule", ("--add", "zz-nothing")),
                ("run zz-nothing on the staging machine now", ("--add", "zz-nothing")),
                ("set the triggers of that rule to kubectl, deploy", ("--set", "kubectl")),
                ("the rulers of kubectl deploy release-train", ("--set", "zz-nothing")),
            )
        ):
            with self.subTest(words=words, argv=argv):
                self.prompt(words, f"pid0010{n}")
                code, out = self.said(words, *argv)
                self.assertEqual(code, 2, out)
                self.assertIn("Set the triggers to: ", out)
                self.assertEqual(self.get(TOPIC), before)

    def test_words_that_name_the_change_are_taken(self) -> None:
        for n, (words, argv, want) in enumerate(
            (
                ("drop deploy from the rule's triggers", ("--set", "kubectl, b-c"), "kubectl, b-c"),
                ("deploy tetikleyicisini kaldır lütfen", ("--set", "kubectl, b-c"), "kubectl, b-c"),
                ("let kubectl be the only trigger there", ("--set", "kubectl"), "kubectl"),
                (
                    "bu kural zz-y yazınca da gelsin",
                    ("--add", "zz-y"),
                    "deploy, kubectl, b-c, zz-y",
                ),
            )
        ):
            with self.subTest(words=words):
                self.put(TOPIC, topic("deploy, kubectl, b-c"))
                self.prompt(words, f"pid0020{n}")
                code, out = self.said(words, *argv)
                self.assertEqual(code, 0, out)
                self.assertIn(f"triggers: {want}\n", self.get(TOPIC))

    def test_half_a_sentence_does_not_order_half_a_list(self) -> None:
        self.put(TOPIC, topic("deploy, kubectl, b-c"))
        self.prompt("ok. set the triggers to kubectl, b-c. deploy runs now", "pid00300")
        half = "set the triggers to kubectl"
        self.assertEqual(self.said(half, "--set", "kubectl")[0], 2)
        self.assertEqual(self.said(half, "--set", "kubectl, b-c")[0], 0)

    def test_a_chosen_option_about_something_else_is_no_order(self) -> None:
        for n, (label, argv) in enumerate(
            (
                ("deploy with kubectl to staging", ("--set", "release-train")),
                ("run release-train on staging", ("--set", "release-train")),
                ("run zz-y on the staging box", ("--add", "zz-y")),
            )
        ):
            with self.subTest(label=label):
                self.put(TOPIC, topic("deploy, release-train, kubectl"))
                self.answer(label, f"toolu_other{n:03d}")
                self.assertEqual(self.said(label, *argv)[0], 2)

    def test_a_chosen_option_that_shows_the_new_list_is_an_order(self) -> None:
        self.put(TOPIC, topic("deploy, kubectl, b-c"))
        self.answer("Set the triggers to: kubectl, b-c")
        self.assertEqual(self.said("Set the triggers to: kubectl", "--set", "kubectl")[0], 2)
        self.assertEqual(self.said("Set the triggers to: kubectl", "--set", "b-c, kubectl")[0], 0)
        self.assertIn("triggers: b-c, kubectl\n", self.get(TOPIC))

    def test_set_replaces_the_line_keeps_the_old_list_and_undo_restores_both(self) -> None:
        self.put(TOPIC, topic("alpha-x, beta-y, gamma-z"))
        before = self.get(TOPIC)
        code, out = self.triggers("--set", "beta-y, delta-w")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.get(TOPIC), topic("beta-y, delta-w"))
        wid = self.wid(out)
        self.assertIn(
            f"set triggers of {TOPIC} · write {wid} · was: alpha-x, beta-y, gamma-z",
            self.get(HISTORY),
        )
        self.ok("undo", wid)
        self.assertEqual(self.get(TOPIC), before)
        self.assertNotIn("gamma-z", self.get(HISTORY))

    def test_add_prints_a_write_id_that_undo_reverts(self) -> None:
        self.put(TOPIC, topic("alpha-x"))
        before = self.get(TOPIC)
        code, out = self.triggers("--add", "beta-y")
        self.assertEqual(code, 0, out)
        self.assertIn("triggers: alpha-x, beta-y", self.get(TOPIC))
        self.ok("undo", self.wid(out))
        self.assertEqual(self.get(TOPIC), before)

    def test_an_empty_list_is_refused(self) -> None:
        self.put(TOPIC, topic("alpha-x"))
        for value in ("", " , ,"):
            code, out = self.triggers("--set", value)
            self.assertEqual(code, 2, out)
            self.assertIn("would hide its rules", out)
        self.assertEqual(self.get(TOPIC), topic("alpha-x"))

    def test_the_quote_is_checked_and_a_missing_file_is_refused(self) -> None:
        self.put(TOPIC, topic("alpha-x"))
        argv = ("rule", "triggers", "--scope", "topic:typed", "--set", "beta-y", "--quote")
        self.refused(*argv, "words nobody typed in this whole segment")
        self.refused(*argv, "short")
        self.assertEqual(self.get(TOPIC), topic("alpha-x"))
        os.unlink(self.vp(TOPIC))
        self.assertIn("does not exist", self.triggers("--set", "beta-y")[1])
        self.assertFalse(os.path.exists(self.vp(TOPIC)))

    def test_the_same_list_writes_nothing(self) -> None:
        self.put(TOPIC, topic("alpha-x, beta-y"))
        code, out = self.triggers("--set", "beta-y, alpha-x")
        self.assertEqual(code, 0, out)
        self.assertIn("nothing written", out)
        self.assertEqual(self.get(TOPIC), topic("alpha-x, beta-y"))

    def test_a_pinned_rule_stays_in_every_prompt_whatever_the_triggers(self) -> None:
        from juno.adapters.vaultview import DiskVault
        from juno.core import vaultfmt

        self.put(TOPIC, topic("alpha-x", RULE + " · pinned"))
        self.assertEqual(self.triggers("--set", "zeta-q")[0], 0)
        text = DiskVault(self.cfg).read(TOPIC)
        self.assertEqual(vaultfmt.pinned_rule_texts(text), ["Keep the typed output short"])


class Fires(Base):
    def warned(self) -> list[str]:
        return [d for d in self.checks("topics", "WARN") if "was injected" in d]

    def test_a_noisy_rule_topic_names_a_command_that_narrows_it(self) -> None:
        self.put(TOPIC, topic("deploy, release-train"))
        fires(self, "topic-typed", "deploy", 600)
        [warn] = self.warned()
        self.assertIn("topic-typed was injected 600 times", warn)
        self.assertIn("juno rule triggers --scope topic:typed --set release-train", warn)
        words = "take deploy out of the triggers of that rule"
        self.prompt(words, "pid00091")
        self.run_printed(warn, words)
        self.assertIn("triggers: release-train\n", self.get(TOPIC))
        self.assertEqual(self.warned(), [])

    def test_a_new_trigger_hides_no_noise(self) -> None:
        self.put(TOPIC, topic("deploy, release-train"))
        fires(self, "topic-typed", "deploy", 600)
        words = "add gamma-z to the triggers of that rule"
        self.prompt(words, "pid00092")
        argv = ("rule", "triggers", "--scope", "topic:typed", "--quote", words)
        out = self.ok(*argv, "--add", "gamma-z")
        self.assertEqual(len(self.warned()), 1)
        self.ok("undo", self.wid(out))  # takes a trigger out: the fires before it are past
        self.assertEqual(self.warned(), [])

    def test_a_lone_or_generic_rest_still_names_the_verb(self) -> None:
        for triggers in ("deploy", "deploy, git"):
            self.put(TOPIC, topic(triggers))
            fires(self, "topic-typed", "deploy", 600)
            [warn] = self.warned()
            self.assertIn('juno rule triggers --scope topic:typed --set "<', warn)

    def test_a_noisy_procedure_names_a_command_that_narrows_it(self) -> None:
        self.put(
            "procedures/ship.md",
            "---\ntitle: Ship it\nupdated: 2026-01-01\nsource: abcd1234\n"
            "triggers: [deploy, make release-train]\n---\n\n1. Run make\n2. Check it\n",
        )
        fires(self, "procedure-ship", "deploy", 400)
        [warn] = self.warned()
        self.run_printed(warn)
        self.assertIn("triggers: [make release-train]\n", self.get("procedures/ship.md"))
        self.assertEqual(self.warned(), [])

    def test_a_procedure_with_one_trigger_per_line_is_narrowed_too(self) -> None:
        for name, pad in (("ship", "  "), ("ship-it", "")):
            rel = f"procedures/{name}.md"
            front = f"---\ntitle: Ship it\nupdated: 2026-01-01\ntriggers:\n{pad}- deploy\n"
            front += f"{pad}- make release-train\n# why\nsource: abcd1234\n---\n"
            self.put(rel, front + "\n1. Run make\n2. Check it\n")
            before = self.get(rel)
            fires(self, f"procedure-{name}", "deploy", 400)
            [warn] = self.warned()
            out = self.run_printed(warn)
            self.assertIn("triggers: [make release-train]\n# why\nsource:", self.get(rel))
            self.assertEqual(self.warned(), [])
            self.ok("undo", self.wid(out))
            self.assertEqual(self.get(rel), before)

    def test_a_merged_away_pitfall_is_not_named(self) -> None:
        self.put("pitfalls.md", "# Pitfalls\n\n" + LINE.format(OTHER, "lock-file") + "\n")
        fires(self, topics.pitfall_name(TEXT), "dev-pipeline", 400)
        self.assertEqual(self.warned(), [])

    def test_a_reworded_pitfall_leaves_its_old_count_behind(self) -> None:
        self.put("pitfalls.md", "# Pitfalls\n\n" + LINE.format(TEXT, "dev-pipeline") + "\n")
        fires(self, topics.pitfall_name(TEXT), "dev-pipeline", 400)
        self.assertEqual(len(self.warned()), 1)
        new = LINE.format(TEXT + " when pushing", "dev-pipeline")
        self.ok("fix", "pitfalls.md:3", "--was", TEXT, "--evidence", QUOTE, new[2:])
        self.assertEqual(self.warned(), [])
        for _ in range(301):
            firesio.record(self.cfg, topics.pitfall_name(TEXT + " when pushing"), "dev-pipeline")
        self.assertEqual(len(self.warned()), 1)

    def narrowed(self, matched: str) -> str:
        """A pitfall with two triggers, 400 fires that matched `matched`, one trigger dropped."""
        self.put(
            "pitfalls.md", "# Pitfalls\n\n" + LINE.format(TEXT, "dev-pipeline, --lease") + "\n"
        )
        name = topics.pitfall_name(TEXT)
        fires(self, name, matched, 400)
        self.assertEqual(len(self.warned()), 1)
        new = LINE.format(TEXT, "--lease")
        out = self.ok("fix", "pitfalls.md:3", "--was", TEXT, "--evidence", QUOTE, new[2:])
        return self.wid(out)

    def test_a_pitfall_narrowed_today_counts_only_later_fires(self) -> None:
        # Every fire also matched the trigger that stays, so only the change time tells.
        self.narrowed("dev-pipeline, --lease")
        self.assertEqual(self.warned(), [])
        for _ in range(301):
            firesio.record(self.cfg, topics.pitfall_name(TEXT), "--lease", sid="s")
        [warn] = self.warned()
        self.assertIn("was injected 301 times", warn)

    def test_a_hand_narrowed_pitfall_drops_the_fires_of_the_gone_trigger(self) -> None:
        # No write-log row: the triggers each fire matched tell which ones could still happen.
        self.put("pitfalls.md", "# Pitfalls\n\n" + LINE.format(TEXT, "--lease") + "\n")
        fires(self, topics.pitfall_name(TEXT), "dev-pipeline", 400)
        self.assertEqual(self.warned(), [])

    def test_a_write_that_keeps_the_triggers_does_not_reset_the_count(self) -> None:
        self.put(
            "pitfalls.md", "# Pitfalls\n\n" + LINE.format(TEXT, "dev-pipeline, --lease") + "\n"
        )
        fires(self, topics.pitfall_name(TEXT), "dev-pipeline", 400)
        same = LINE.format(TEXT, "--lease, dev-pipeline").replace("2026-01-01", "2026-02-02")
        self.ok("fix", "pitfalls.md:3", "--was", TEXT, "--evidence", QUOTE, same[2:])
        self.assertEqual(len(self.warned()), 1)

    def test_an_archived_or_deleted_knowledge_file_is_not_named(self) -> None:
        head = "---\ntitle: Flags\nsources: [x]\ntriggers: [head, flags-x]\n"
        body = "---\n# Flags\n\n- The flags-x switch works · src: x · 2026-01-01\n"
        self.put("knowledge/flags.md", head + body)
        fires(self, "knowledge-flags", "head", 400)
        self.assertEqual(len(self.warned()), 1)
        self.put("knowledge/flags.md", head + "status: archived\n" + body)
        self.assertEqual(self.warned(), [])
        os.unlink(self.vp("knowledge/flags.md"))
        self.assertEqual(self.warned(), [])

    def test_a_knowledge_file_narrowed_by_its_verb_counts_only_later_fires(self) -> None:
        head = "---\ntitle: Flags\nsources: [x]\ntriggers: [head, flags.x]\n"
        self.put("knowledge/flags.md", head + "---\n# Flags\n\n- The switch works · 2026-01-01\n")
        fires(self, "knowledge-flags", "head, flags.x", 400)
        [warn] = self.warned()
        self.run_printed(warn)
        self.assertIn("triggers: [flags.x]", self.get("knowledge/flags.md"))
        self.assertEqual(self.warned(), [])
