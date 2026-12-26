"""Autonomy (spec 12.7): Juno settles pending approvals itself at SessionStart."""

import contextlib
import hashlib
import io
import json
import os
import re
import time
from typing import Any
from unittest import mock

from juno import cli, config
from juno.adapters import autosettle, gate, ledgerio, queues
from juno.core import autonomy, candidates, vaultfmt
from juno.core.errors import Refused
from tests.support import REPO
from tests.support.hooks import OTHER_SID, SID, HookCase

KNOWLEDGE = "---\ntitle: Alpha pipeline\nsources: [x]\n---\nThe pipeline retries.\n"
QUOTE = "always run the formatter before you commit anything"
RULE = "Run the formatter before every commit"
THREAD = "- [app] Ask finance about the invoice export · since 2026-11-01"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class Case(HookCase):
    TICKETS = False

    def cfg(self) -> config.Config:
        return config.load(dict(self.env))

    def start(self, source: str = "startup", env: dict[str, str] | None = None) -> str:
        return self.context(
            self.hook("session_start", self.payload("SessionStart", source=source), env)
        )

    def seed(self, queue: queues.Queue, *items: dict[str, Any]) -> None:
        queues.update(self.cfg(), queue, lambda q: q.extend(items))

    def statuses(self, queue: queues.Queue) -> dict[str, str]:
        return {str(i["id"]): str(i.get("status")) for i in queues.read(self.cfg(), queue)}

    def typed(self, text: str, pid: str = "pid00002", sid: str = OTHER_SID, **extra: Any) -> None:
        rec = {"ev": "prompt", "pid": pid, "part": 0, "text": text, **extra}
        ledgerio.append(self.cfg(), sid, rec)

    def triggers_item(
        self, rel: str = "knowledge/alpha.md", words: tuple[str, ...] = ("pipeline",)
    ) -> dict[str, Any]:
        queue: list[queues.Item] = []
        candidates.add_proposed_triggers(queue, rel, list(words), time.time())
        return queue[0]

    def rule_item(
        self, quote: str = QUOTE, pid: str = "pid00002", sid: str = OTHER_SID, rule: str = RULE
    ) -> dict[str, Any]:
        return {
            "id": candidates.rule_id(sid, rule),
            "rule": rule,
            "scope": "global",
            "triggers": [],
            "quote": quote,
            "pid": pid,
            "sid": sid,
            "seg8": sid[:8],
            "t": time.time(),
            "status": "pending",
        }

    def thread_item(self, line: str = THREAD, **extra: Any) -> dict[str, Any]:
        return {
            "id": candidates.thread_id(line),
            "line": line,
            "signals": ["PR app#1 merged"],
            "t": time.time(),
            "status": "pending",
            **extra,
        }

    def writes(self) -> list[dict[str, Any]]:
        path = os.path.join(self.sb.state, "writes.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as handle:
            return [json.loads(x) for x in handle.read().splitlines()]

    def verb(self, *argv: str) -> tuple[int, str]:
        buffer = io.StringIO()
        env = dict(self.env, CLAUDE_CODE_SESSION_ID=SID)
        with contextlib.redirect_stdout(buffer):
            code = cli.main(list(argv), env)
        return code, buffer.getvalue()

    def status(self) -> dict[str, Any]:
        with open(os.path.join(self.sb.state, "status", SID + ".json"), encoding="utf-8") as handle:
            found: dict[str, Any] = json.load(handle)
        return found


class Triggers(Case):
    def setUp(self) -> None:
        super().setUp()
        self.write("knowledge/alpha.md", KNOWLEDGE)
        self.item = self.triggers_item()
        self.seed(queues.RULES, self.item)

    def test_ac1_a_valid_proposal_is_applied_with_one_auto_row_and_undone_byte_for_byte(
        self,
    ) -> None:
        text = self.start()
        self.assertIn("triggers: [pipeline]", self.read("knowledge/alpha.md"))
        rows = self.writes()
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            (rows[0]["actor"], rows[0]["verb"], rows[0]["file"]),
            ("auto", "knowledge", "knowledge/alpha.md"),
        )
        self.assertTrue(rows[0]["engine"])
        self.assertRegex(rows[0]["run"], r"^auto-[0-9a-f]{8}$")
        self.assertEqual(rows[0]["evidence"], f"auto:triggers:{self.item['id']}")
        self.assertEqual(self.statuses(queues.RULES), {self.item["id"]: "accepted"})
        self.assertIn(f"juno undo --run {rows[0]['run']}", text)
        code, out = self.verb("undo", "--run", rows[0]["run"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("knowledge/alpha.md"), KNOWLEDGE)

    def test_ac6_status_record_and_context_name_the_count_and_the_undo_command(self) -> None:
        text = self.start()
        rows = self.writes()
        auto = self.status()["auto"]
        self.assertEqual(auto, {"n": 1, "run": rows[0]["run"], "kinds": {"triggers": 1}})
        self.assertIn("Juno settled 1 pending approvals", text)
        self.assertIn("In your first reply, tell the user in one line", text)
        self.assertIn(f"`juno undo --run {auto['run']}`", text)

    def test_a_start_with_nothing_to_settle_clears_the_status_field_and_says_nothing(self) -> None:
        self.start()
        self.assertEqual(self.status()["auto"]["n"], 1)
        text = self.start()
        self.assertNotIn("Juno settled", text)
        self.assertEqual(self.status().get("auto"), {})

    def test_writes_lists_the_actor(self) -> None:
        self.start()
        code, out = self.verb("writes", "--last")
        self.assertEqual(code, 0, out)
        self.assertIn("[auto]", out)

    def test_an_invalid_or_hidden_target_stays_pending(self) -> None:
        self.write(
            "knowledge/alpha.md", KNOWLEDGE.replace("---\nThe", "visibility: private\n---\nThe")
        )
        self.write("knowledge/gone.md", "")
        os.unlink(self.vp("knowledge/gone.md"))
        self.seed(queues.RULES, self.triggers_item("knowledge/gone.md", ("tool",)))
        self.start()
        self.assertEqual(set(self.statuses(queues.RULES).values()), {"pending"})
        self.assertEqual(self.writes(), [])

    def test_a_trigger_that_fails_the_knowledge_triggers_validation_stays_pending(self) -> None:
        bad = self.triggers_item("knowledge/alpha.md", ("x",))
        bad["id"] = "r000001"
        queues.update(self.cfg(), queues.RULES, lambda q: q.__setitem__(slice(None), [bad]))
        self.start()
        self.assertEqual(self.statuses(queues.RULES), {"r000001": "pending"})
        self.assertEqual(self.read("knowledge/alpha.md"), KNOWLEDGE)

    def test_the_pass_is_capped_and_the_rest_waits_for_the_next_start(self) -> None:
        items = []
        for n in range(autonomy.PER_PASS + 5):
            self.write(f"knowledge/file{n:02d}.md", KNOWLEDGE.replace("Alpha", f"File{n}"))
            items.append(self.triggers_item(f"knowledge/file{n:02d}.md", (f"tool{n:02d}x",)))
        self.seed(queues.RULES, *items)
        self.start()
        done = list(self.statuses(queues.RULES).values()).count("accepted")
        self.assertEqual(done, autonomy.PER_PASS)
        self.start()
        self.assertEqual(list(self.statuses(queues.RULES).values()).count("pending"), 0)


class Rules(Case):
    def setUp(self) -> None:
        super().setUp()
        self.typed(QUOTE + ", please remember that")

    def test_a_rule_candidate_with_a_verbatim_typed_quote_stays_pending(self) -> None:
        item = self.rule_item()
        self.seed(queues.RULES, item)
        text = self.start()
        self.assertEqual(self.statuses(queues.RULES), {item["id"]: "pending"})
        self.assertEqual(self.writes(), [])
        self.assertNotIn("Juno settled", text)
        self.assertFalse(
            os.path.exists(self.vp("rules/global.md")) and self.read("rules/global.md")
        )
        self.start()
        self.assertEqual(self.statuses(queues.RULES), {item["id"]: "pending"})

    def test_a_rule_candidate_is_offered_to_the_user_at_the_start(self) -> None:
        item = self.rule_item()
        self.seed(queues.RULES, item)
        self.assertIn(str(item["id"]), self.start())

    def test_ac4_a_privacy_hit_keeps_the_item_pending_and_writes_nothing(self) -> None:
        item = self.rule_item(
            rule="Run the formatter before every commit token=abcdef1234567890abcdef"
        )
        self.seed(queues.RULES, item)
        self.seed(queues.THREADS, self.thread_item(THREAD.replace("finance", "a@b-company.com")))
        self.write(
            "threads.md", "# Threads\n\n" + THREAD.replace("finance", "a@b-company.com") + "\n"
        )
        before = self.read("threads.md")
        self.start()
        self.assertEqual(set(self.statuses(queues.RULES).values()), {"pending"})
        self.assertEqual(set(self.statuses(queues.THREADS).values()), {"pending"})
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.read("threads.md"), before)


class Hardening(Case):
    def test_an_unexpected_error_on_one_item_does_not_silence_session_start(self) -> None:
        self.write("knowledge/alpha.md", KNOWLEDGE)
        rule, trig = self.rule_item(), self.triggers_item()
        self.seed(queues.RULES, rule, trig)
        self.seed(queues.THREADS, self.thread_item())
        self.write("threads.md", "# Threads\n\n" + THREAD + "\n")
        with mock.patch.object(autosettle, "thread", side_effect=RuntimeError("boom")):
            text = self.start()
        self.assertIn("Juno vault:", text)
        self.assertIn("RULES (follow)", text)
        self.assertEqual(
            self.statuses(queues.RULES), {rule["id"]: "pending", trig["id"]: "accepted"}
        )
        self.assertEqual(set(self.statuses(queues.THREADS).values()), {"pending"})
        self.assertIn("autosettle RuntimeError", self.errors())

    def test_an_error_outside_the_items_is_logged_and_the_start_goes_on(self) -> None:
        with mock.patch.object(autosettle, "run_pass", side_effect=ValueError("boom")):
            text = self.start()
        self.assertIn("Juno vault:", text)
        self.assertIn("autosettle ValueError", self.errors())


class Switches(Case):
    def setUp(self) -> None:
        super().setUp()
        self.write("knowledge/alpha.md", KNOWLEDGE)
        self.item = self.triggers_item()
        self.seed(queues.RULES, self.item)

    def assert_untouched(self) -> None:
        self.assertEqual(self.statuses(queues.RULES), {self.item["id"]: "pending"})
        self.assertEqual(self.read("knowledge/alpha.md"), KNOWLEDGE)
        self.assertEqual(self.writes(), [])

    def test_ac3_no_pass_after_compact(self) -> None:
        self.assertNotIn("Juno settled", self.start("compact"))
        self.assert_untouched()

    def test_ac3_no_pass_in_an_agent_context(self) -> None:
        self.start(env={"CLAUDE_CODE_AGENT_ID": "a1"})
        self.assert_untouched()

    def test_ac3_no_pass_with_juno_disable(self) -> None:
        self.start(env={"JUNO_DISABLE": "1"})
        self.assert_untouched()

    def test_ac3_auto_false_disables_everything(self) -> None:
        self.set_config("[autonomy]\nauto = false\n")
        self.assertNotIn("Juno settled", self.start())
        self.assert_untouched()

    def test_a_non_interactive_session_settles_nothing(self) -> None:
        self.start(env={"JUNO_TEST_INTERACTIVE": "", "CLAUDE_CODE_SESSION_ATTENDED": "0"})
        self.assert_untouched()

    def test_the_defaults_are_on_with_every_kind_registered(self) -> None:
        cfg = self.cfg()
        self.assertTrue(cfg.get_bool("autonomy", "auto"))
        self.assertEqual(
            cfg.get_list("autonomy", "kinds"),
            [
                "triggers",
                "import",
                "threads",
                "staged",
                "prefs",
                "promote",
                "backfill",
                "procedures",
                "overflow",
            ],
        )
        self.assertEqual(
            set(autonomy.SETTLED),
            {"triggers", "import", "threads", "staged", "prefs", "promote", "overflow"},
        )
        self.assertEqual(autonomy.enabled_kinds(False, autonomy.KINDS), ())


class Overflow(Case):
    """#85: a queued Gotchas overflow move is applied at the start, reported and undone."""

    REL = "projects/demo.md"

    def setUp(self) -> None:
        super().setUp()
        from juno.adapters import overflowio
        from tests.test_gotchas_fit import profile

        with open(self.sb.config, encoding="utf-8") as handle:
            self.config = handle.read()
        self.switch("overflow_apply = true")
        self.write(self.REL, profile())
        self.before = self.read(self.REL)
        self.assertEqual(overflowio.propose(self.cfg(), "session-end"), 1)
        [self.item] = queues.pending(self.cfg(), queues.RULES)

    def switch(self, keys: str) -> None:
        with open(self.sb.config, "w", encoding="utf-8") as handle:
            handle.write(f"{self.config}\n[autonomy]\n{keys}\n")

    def files(self) -> list[str]:
        return [str(g["file"]) for g in self.item["groups"]]

    def test_the_move_is_applied_reported_with_an_undo_id_and_undone_byte_for_byte(self) -> None:
        text = self.start()
        rows = self.writes()
        self.assertEqual(len(rows), 1 + len(self.files()))
        parent = rows[-1]  # written last: a line is never in no file (#117)
        self.assertEqual((parent["verb"], parent["file"]), ("move", self.REL))
        self.assertEqual({r["actor"] for r in rows}, {"auto"})
        self.assertEqual({r["run"] for r in rows}, {parent["run"]})
        self.assertEqual({r.get("link") for r in rows[:-1]}, {parent["id"]})
        self.assertEqual(parent["evidence"], f"auto:overflow:{self.item['id']}")
        self.assertEqual(self.statuses(queues.RULES), {self.item["id"]: "accepted"})
        self.assertEqual(self.status()["auto"]["kinds"], {"overflow": 1})
        self.assertIn("(overflow 1)", text)
        self.assertIn(f"juno undo --run {parent['run']}", text)
        for rel in self.files():
            self.assertTrue(os.path.exists(self.vp(rel)))
        self.assertNotEqual(self.read(self.REL), self.before)
        code, out = self.verb("undo", "--run", parent["run"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read(self.REL), self.before)
        for rel in self.files():
            self.assertFalse(os.path.exists(self.vp(rel)))

    def test_a_move_whose_lines_changed_stays_pending_and_writes_nothing(self) -> None:
        line = self.item["groups"][0]["lines"][0]
        self.write(self.REL, self.before.replace(line, line + " edited"))
        self.start()
        self.assertEqual(self.statuses(queues.RULES), {self.item["id"]: "pending"})
        self.assertEqual(self.writes(), [])

    def test_a_target_file_made_since_keeps_the_move_pending(self) -> None:
        self.write(self.files()[-1], "# mine\n")
        self.start()
        self.assertEqual(self.statuses(queues.RULES), {self.item["id"]: "pending"})
        self.assertEqual(self.read(self.REL), self.before)
        self.assertEqual(self.writes(), [])

    def test_without_the_kind_the_move_waits_for_the_user(self) -> None:
        self.switch('overflow_apply = true\nkinds = ["triggers"]')
        self.assertNotIn("Juno settled", self.start())
        self.assertEqual(self.statuses(queues.RULES), {self.item["id"]: "pending"})
        self.assertEqual(self.read(self.REL), self.before)

    def test_by_default_the_plan_waits_until_the_user_turns_the_moves_on(self) -> None:
        self.switch("")
        self.assertNotIn("Juno settled", self.start())
        self.assertEqual(self.statuses(queues.RULES), {self.item["id"]: "pending"})
        self.assertEqual(self.read(self.REL), self.before)
        self.assertEqual(self.writes(), [])


class Imports(Case):
    def import_rule(self, text: str, source: str = "import:memory/-x/a.md") -> dict[str, Any]:
        return {
            "id": candidates.digest_id("r", "import", source, text),
            "scope": "global",
            "rule": text,
            "quote": "",
            "source": source,
            "batch": "memory-import",
            "kind": "feedback",
            "t": time.time(),
            "status": "pending",
        }

    def import_self(self, text: str) -> dict[str, Any]:
        return {
            "id": candidates.digest_id("s", "import", "import:memory/-x/b.md", text),
            "target": "self",
            "file": "values",
            "text": text,
            "source": "import:memory/-x/b.md",
            "batch": "memory-import",
            "kind": "user",
            "t": time.time(),
            "status": "pending",
        }

    def test_an_imported_rule_candidate_stays_pending_for_the_user(self) -> None:
        item = self.import_rule("Prefer small focused pull requests over large ones")
        self.seed(queues.RULES, item)
        self.start()
        self.assertEqual(self.statuses(queues.RULES), {item["id"]: "pending"})
        self.assertEqual(self.writes(), [])

    def test_a_similar_self_line_waits(self) -> None:
        first = self.import_self("Keeps answers short and checks the code before replying")
        self.seed(queues.SELF, first)
        self.start()
        similar = self.import_self("Keeps answers short and checks the code before replying.")
        similar["source"] = "import:memory/-x/c.md"
        self.seed(queues.SELF, similar)
        self.start()
        self.assertEqual(self.statuses(queues.SELF)[similar["id"]], "pending")
        self.assertEqual(len(self.writes()), 1)

    def test_an_import_self_line_is_accepted_through_the_gate(self) -> None:
        item = self.import_self("Keeps answers short and checks the code before replying")
        self.seed(queues.SELF, item)
        self.start()
        self.assertEqual(self.statuses(queues.SELF), {item["id"]: "accepted"})
        self.assertIn("Keeps answers short", self.read("self/values.md"))
        row = self.writes()[0]
        self.assertEqual((row["verb"], row["auto_kind"], row["actor"]), ("self", "import", "auto"))


class Threads(Case):
    def test_a_suggested_thread_is_closed_and_undone_and_a_missing_line_stays_pending(self) -> None:
        text = (
            "# Threads\n\n" + THREAD + "\n- [app] Keep this one open for now · since 2026-11-02\n"
        )
        self.write("threads.md", text)
        item = self.thread_item()
        missing = self.thread_item("- [app] Not in the file any more · since 2026-10-01")
        self.seed(queues.THREADS, item, missing)
        self.start()
        self.assertEqual(
            self.statuses(queues.THREADS), {item["id"]: "closed", missing["id"]: "pending"}
        )
        self.assertNotIn("invoice export", self.read("threads.md"))
        self.assertIn("Keep this one open", self.read("threads.md"))
        row = self.writes()[0]
        self.assertEqual((row["verb"], row["auto_kind"]), ("thread-close", "threads"))
        self.assertEqual(self.verb("undo", "--run", row["run"])[0], 0)
        self.assertEqual(self.read("threads.md"), text)

    def test_a_thread_with_lines_below_it_stays_for_the_user(self) -> None:
        text = f"# Threads\n\n{THREAD}\n  after the freeze only\n"
        self.write("threads.md", text)
        item = self.thread_item()
        self.seed(queues.THREADS, item)
        self.start()
        self.assertEqual(self.statuses(queues.THREADS), {item["id"]: "pending"})
        self.assertEqual(self.read("threads.md"), text)


class Never(Case):
    def test_ac7_backlog_scope_pinning_and_budget_are_never_settled(self) -> None:
        item = {
            "id": candidates.backlog_id("s", "slug", "log"),
            "slug": "slug",
            "log": "a line",
            "t": time.time(),
            "status": "pending",
        }
        self.seed(queues.BACKLOG, item)
        with open(self.sb.config, encoding="utf-8") as handle:
            toml = handle.read()
        self.start()
        self.assertEqual(self.statuses(queues.BACKLOG), {item["id"]: "pending"})
        self.assertEqual(os.listdir(self.vp("backlog")), [".keep"])
        with open(self.sb.config, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), toml)
        self.assertEqual(self.writes(), [])

    def test_ac7_the_engine_has_no_path_to_pin_backlog_roots_or_a_model(self) -> None:
        with open(
            os.path.join(REPO, "juno", "adapters", "autosettle.py"), encoding="utf-8"
        ) as handle:
            source = handle.read()
        for word in (
            "set_pinned",
            "backlog",
            "modelcall",
            "cardjob",
            "set_runtime",
            "roots",
            "budget",
        ):
            self.assertNotIn(word, source, word)
        self.assertNotIn("backlog", autonomy.KINDS)
        self.assertNotIn("roots", autonomy.KINDS)

    def test_ac7_the_pass_never_writes_a_rule_so_nothing_is_pinned_either(self) -> None:
        self.typed(QUOTE + ", please remember that")
        self.seed(queues.RULES, self.rule_item())
        self.start()
        path = self.vp("rules/global.md")
        body = self.read("rules/global.md") if os.path.exists(path) else ""
        self.assertEqual(vaultfmt.rule_entries(body), [])
        self.assertNotIn("rule", {r["verb"] for r in self.writes()})
        with open(
            os.path.join(REPO, "juno", "adapters", "autosettle.py"), encoding="utf-8"
        ) as handle:
            source = handle.read()
        for word in ("rulepolicy.rule_line", "append_line", "rules_verbatim", "rule-add", "rules/"):
            self.assertNotIn(word, source, word)
        self.assertNotIn("rules_verbatim", autonomy.KINDS)


class Evidence(Case):
    def test_ac5_auto_evidence_is_refused_by_the_anchor_and_by_every_verb(self) -> None:
        text = "auto:triggers:r1a2b3c plus some words long enough"
        self.typed(text, sid=SID)
        self.start()
        seg = ledgerio.fold(self.cfg(), SID)
        for evidence in ("auto:triggers:r1a2b3c", text):
            with self.assertRaises(Refused):
                gate.anchor(self.cfg(), seg, evidence, user_only=False)
        code, out = self.verb(
            "knowledge", "add", "--topic", "sneaky", "--evidence", text, "A fact that stays true"
        )
        self.assertEqual(code, 2, out)
        self.assertEqual(
            self.read("knowledge/sneaky.md")
            if os.path.exists(self.vp("knowledge/sneaky.md"))
            else "",
            "",
        )

    def test_ac5_only_the_engine_calls_auto_evidence(self) -> None:
        callers = []
        for base, _, names in os.walk(os.path.join(REPO, "juno")):
            for name in names:
                path = os.path.join(base, name)
                if name.endswith(".py"):
                    with open(path, encoding="utf-8") as handle:
                        if re.search(r"\bauto_evidence\(", handle.read()):
                            callers.append(os.path.relpath(path, REPO))
        self.assertEqual(
            sorted(callers),
            [
                "juno/adapters/autosettle.py",
                "juno/adapters/gate.py",
                "juno/adapters/prefsio.py",
                "juno/adapters/proccurator.py",
            ],
        )

    def test_the_evidence_shape_is_checked(self) -> None:
        self.assertEqual(gate.auto_evidence("triggers", {"id": "r1a2b3c"}), "auto:triggers:r1a2b3c")
        for kind, cid in (("nope", "r1a2b3c"), ("triggers", "x1a2b3c"), ("triggers", "r1a2b3c4")):
            with self.assertRaises(Refused):
                gate.auto_evidence(kind, {"id": cid})


class Reporting(Case):
    def test_the_weekly_report_counts_settled_and_undone_by_kind_without_text(self) -> None:
        from juno.core import report, reportfmt

        records = [
            {"verb": "knowledge", "undid": None, "auto_kind": "triggers"},
            {"verb": "knowledge", "undid": None, "auto_kind": "triggers"},
            {"verb": "undo", "undid": "knowledge", "auto_kind": "triggers"},
            {"verb": "note", "undid": None, "auto_kind": None},
        ]
        found = autonomy.settled_counts(records)
        self.assertEqual(found, {"triggers": {"settled": 2, "undone": 1}})
        self.assertEqual(reportfmt.auto_lines(found), ["- triggers: 2 settled, 1 undone"])
        self.assertEqual(reportfmt.auto_lines(None), ["- settled by Juno: none this week"])
        self.assertIsNone(autonomy.settled_counts([{"verb": "note"}]))
        self.assertTrue(callable(report.build))

    def test_the_rules_invariant_in_core_md_names_only_the_promotion_exception(self) -> None:
        core = self.read("core.md")
        block = re.search(r"## Rules\n(.*?)\n<!-- /juno:invariant -->", core, re.S)
        assert block
        self.assertIn(
            "Juno may promote a learned preference it showed me (`[autonomy]`); "
            "`juno undo --run <id>` reverts.",
            block.group(1),
        )
        self.assertNotIn("accept a rule candidate", block.group(1))
        self.assertLessEqual(len(core), config.DEFAULTS["caps"]["core_chars"])
