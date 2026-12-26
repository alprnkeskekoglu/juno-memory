"""`juno rule add` refuses a rule that restates one of the same file in other words (#86), and
`juno rule change` rewords a rule in place. Kept apart from tests/test_rule_cli.py."""

import json
import shlex

from juno.adapters import queues
from tests.support.write import WriteCase

OLD = "Talk with the user in Turkish everywhere they read it."
NEW = "Always talk with the user in Turkish, everywhere they read it."
OTHER = "Write commits in English"
TYPED = (
    "always talk with the user in turkish, everywhere they read it; also write commits in "
    "english and run the formatter before committing"
)
QUOTE = "always talk with the user in turkish"
LINE = '- 2026-01-01 · {} · src: user abcd1234 · "talk with the user in turkish"'


class NearDuplicate(WriteCase):
    def setUp(self) -> None:
        super().setUp()
        self.prompt(TYPED, "pid00002")
        self.put("rules/global.md", "# Rules: global\n\n" + LINE.format(OLD) + "\n")

    def add(self, rule: str, scope: str = "global", quote: str = QUOTE) -> tuple[int, str]:
        return self.juno("rule", "add", "--scope", scope, "--quote", quote, rule)

    def rules(self, rel: str = "rules/global.md") -> list[str]:
        return [line for line in self.get(rel).splitlines() if line.startswith("- ")]

    def test_reworded_rule_is_refused_with_the_existing_number_and_line(self) -> None:
        code, out = self.add(NEW)
        self.assertEqual(code, 2, out)
        self.assertIn("Juno: refused: rule 1 of rules/global.md (line 3)", out)
        self.assertIn(OLD, out)
        self.assertEqual(self.rules(), [LINE.format(OLD)])

    def test_refusal_names_rule_change_and_for_an_emphasis_variant_rule_pin(self) -> None:
        _, out = self.add(NEW)
        self.assertIn(
            '`juno rule change --scope global --quote "<your words>" 1 "<new text>"`', out
        )
        self.assertIn('`juno rule pin --scope global --quote "<your words>" 1`', out)

    def test_unrelated_rule_with_shared_words_is_accepted(self) -> None:
        code, out = self.add(OTHER, quote="write commits in english")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.rules()), 2)

    def test_exact_duplicate_is_still_a_no_op(self) -> None:
        code, out = self.add(OLD)
        self.assertEqual(code, 0, out)
        self.assertIn("already present", out)
        self.assertEqual(self.rules(), [LINE.format(OLD)])

    def test_suggested_rule_change_updates_the_line_and_leaves_no_second_one(self) -> None:
        self.assertEqual(self.add(NEW)[0], 2)
        code, out = self.juno("rule", "change", "--scope", "global", "--quote", QUOTE, "1", NEW)
        self.assertEqual(code, 0, out)
        self.assertIn("rule 1 changed in rules/global.md", out)
        [line] = self.rules()
        self.assertIn(f" · {NEW} · src: user pid00002 · ", line)
        self.assertEqual(self.add(NEW)[0], 0)  # now an exact duplicate: a no-op
        self.assertEqual(len(self.rules()), 1)
        changed = [e for e in self.events() if e["ev"] == "rule_changed"]
        self.assertEqual(changed[0]["scope"], "global")

    def test_rule_change_keeps_the_pin_and_refuses_restating_another_rule(self) -> None:
        self.put(
            "rules/global.md",
            "# Rules: global\n\n" + LINE.format(OTHER) + "\n" + LINE.format(OLD) + " · pinned\n",
        )
        code, out = self.juno("rule", "change", "--scope", "global", "--quote", QUOTE, "2", NEW)
        self.assertEqual(code, 0, out)
        self.assertTrue(self.rules()[1].endswith(" · pinned"))
        code, out = self.juno(
            "rule", "change", "--scope", "global", "--quote", "write commits in english", "2", OTHER
        )
        self.assertEqual(code, 2, out)
        self.assertIn("already says this", out)
        code, out = self.juno(
            "rule",
            "change",
            "--scope",
            "global",
            "--quote",
            QUOTE,
            "1",
            "Talk with the user in Turkish wherever they read it",
        )
        self.assertEqual(code, 2, out)
        self.assertIn("rule 2 of rules/global.md", out)
        self.assertNotIn("rule pin", out)  # rule 2 is pinned already

    def test_rule_change_needs_the_quote_and_a_rule_number(self) -> None:
        code, out = self.juno("rule", "change", "--scope", "global", "--quote", QUOTE, "5", NEW)
        self.assertEqual(code, 2)
        self.assertIn("has no rule number 5", out)
        code, out = self.juno(
            "rule", "change", "--scope", "global", "--quote", "never typed this sentence", "1", NEW
        )
        self.assertEqual(code, 2)
        self.assertEqual(self.rules(), [LINE.format(OLD)])

    def test_scoped_rules_compare_only_within_their_own_file(self) -> None:
        code, out = self.add(NEW, scope="repo:alpha")
        self.assertEqual(code, 0, out)
        code, out = self.add(OLD, scope="repo:alpha")
        self.assertEqual(code, 2, out)
        self.assertIn("rule 1 of rules/repos/alpha.md", out)
        self.assertIn("--scope repo:alpha", out)
        self.assertEqual(len(self.rules()), 1)

    def test_moving_a_rule_onto_its_reworded_copy_is_refused(self) -> None:
        self.put("rules/repos/alpha.md", "# Rules: repo:alpha\n\n" + LINE.format(NEW) + "\n")
        code, out = self.juno(
            "rule", "move", "--from", "repo:alpha", "--to", "global", "--quote", QUOTE, "1"
        )
        self.assertEqual(code, 2, out)
        self.assertIn("rule 1 of rules/global.md already says nearly the same", out)
        self.assertIn("remove rule 1 from rules/repos/alpha.md with `juno rule remove`", out)
        self.assertEqual(len(self.rules("rules/repos/alpha.md")), 1)

    def test_an_accepted_candidate_that_restates_a_rule_is_settled_not_written(self) -> None:
        cand = "r1a2b3c"
        self.seed_queue(
            queues.RULES,
            [
                {
                    "id": cand,
                    "rule": NEW,
                    "quote": QUOTE,
                    "scope": "global",
                    "triggers": [],
                    "pid": "pid00002",
                    "sid": self.sid,
                    "seg8": self.sid[:8],
                    "status": "pending",
                    "t": 1.0,
                }
            ],
        )
        self.prompt(f"yes {cand} please", "pid00003")
        code, out = self.juno("rule", "accept", cand)
        self.assertEqual(code, 0, out)
        self.assertIn(f"rule candidate {cand} not added: rule 1 of rules/global.md", out)
        self.assertEqual(self.rules(), [LINE.format(OLD)])
        self.assertEqual(self.queue_status(queues.RULES), {cand: "accepted"})
        self.assertIn(shlex.quote(NEW), out)  # the text is in the command that adds it anyway

    def test_distinct_never_adds_the_opposite_of_a_rule(self) -> None:
        never = "Never talk with the user in Turkish everywhere they read it."
        for flag in ((), ("--distinct",)):
            code, out = self.juno(
                "rule", "add", *flag, "--scope", "global", "--quote", QUOTE, never
            )
            self.assertEqual(code, 2, out)
            self.assertIn("reverses rule 1", out)
            self.assertNotIn("rule add --distinct", out)
            self.assertIn(f" 1 {shlex.quote(never)}`", out)  # the text is in the command
        self.assertEqual(len(self.rules()), 1)

    def test_a_refused_change_does_not_offer_a_third_rule(self) -> None:
        self.put(
            "rules/global.md",
            f"# Rules: global\n\n{LINE.format(OTHER)}\n{LINE.format(OLD)}\n",
        )
        code, out = self.juno("rule", "change", "--scope", "global", "--quote", QUOTE, "1", NEW)
        self.assertEqual(code, 2, out)
        self.assertIn("remove rule 1 with `juno rule remove` and run `juno rule add", out)

    def test_the_refusal_names_the_way_to_add_the_rule_beside_the_one_like_it(self) -> None:
        def duplicates() -> list[str]:
            _, out = self.juno("doctor", "--json", *self.sb.install_args())
            return [
                c["detail"] for c in json.loads(out)["checks"] if c["name"] == "rules duplicates"
            ]

        before = self.rules()
        code, out = self.add(NEW)
        self.assertEqual(code, 2, out)
        command = out.split("if both rules hold, run `juno ")[1].split("`")[0]
        self.assertIn("rule add --distinct --scope global", command)
        code, out = self.juno(*shlex.split(command.replace("<your words>", QUOTE)))
        self.assertEqual(code, 0, out)
        self.assertEqual([len(self.rules()), self.rules()[:1]], [2, before])
        self.assertIn(f" · {NEW} · ", self.rules()[1])
        self.assertEqual(duplicates(), [])
        code, out = self.juno("undo", out.split("(write ")[1].split(";")[0])
        self.assertEqual((code, self.rules()), (0, before), out)
        self.assertEqual(self.get(".duplicate-ack.jsonl").strip(), "")
