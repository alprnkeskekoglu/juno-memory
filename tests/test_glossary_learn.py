"""The `glossary` learning kind: synonym groups Juno writes to glossary.md at session end from
search retries and the card-run model, checked by `glossarylearn.accept`."""

import contextlib
import io
import json
import os
import unittest
from typing import Any

from juno import cli
from juno.adapters import learnnotice, writelog
from juno.cmd import search as search_cmd
from juno.core import glossarylearn as core
from juno.core import userglossary
from tests.support.cardcase import CardCase, card, with_extract
from tests.support.hooks import SID

VAULT = "/home/dev/notes-vault"
NOTE = "knowledge/session-tokens.md"
NOTE_TEXT = (
    "---\ntitle: Session tokens\n---\n## Notes\n"
    "- The auth token expires after a timeout of 15 minutes; the payment journal keeps "
    "storage receipts.\n"
)
TEMPLATE = (
    "<!-- Synonym groups for juno search and recall, one per list line, e.g.: "
    "- auth = authentication = login -->\n"
)


def user(text: str) -> str:
    return json.dumps({"type": "user", "message": {"content": text}})


def bash(tid: str, command: str, output: str) -> list[str]:
    use = {"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": command}}
    res = {"type": "tool_result", "tool_use_id": tid, "content": output}
    return [
        json.dumps({"type": "assistant", "message": {"content": [use]}}),
        json.dumps({"type": "user", "message": {"content": [res]}}),
    ]


def found(rel: str = NOTE) -> str:
    return f"{rel} · Notes · 2026-11-01\n  The auth token expires after a timeout"


def retry_rows(prompt_between: bool = False) -> list[str]:
    rows = [user("why does the login timeout fire so early?")]
    rows += bash("b1", 'juno search "login timeout"', "no results")
    if prompt_between:
        rows.append(user("never mind, look at the auth side"))
    rows += bash("b2", 'juno search "auth timeout" --limit 3', found())
    return rows


class Parse(unittest.TestCase):
    def events(self, *rows: tuple[str, str, str]) -> list[core.Search]:
        return core.searches(list(rows), VAULT, "/home/dev")

    def test_a_retry_in_one_turn_pairs_the_swapped_word(self) -> None:
        found_ = self.events(
            ("user", "why does the login timeout fire?", ""),
            ("bash", 'juno search "login timeout"', "no results"),
            ("bash", "ls", "x"),
            ("bash", "juno search 'auth timeout' --repo billing-api", found()),
        )
        self.assertEqual([s.hits for s in found_], [(), (NOTE,)])
        pairs = core.retry_pairs(found_, "none", frozenset())
        self.assertEqual(pairs, [core.Pair("login", "auth", (NOTE,))])

    def test_a_typed_prompt_between_the_searches_is_another_need(self) -> None:
        found_ = self.events(
            ("bash", 'juno search "login timeout"', "no results"),
            ("user", "now something else", ""),
            ("bash", 'juno search "auth timeout"', found()),
        )
        self.assertEqual(core.retry_pairs(found_, "none", frozenset()), [])

    def test_two_changed_words_are_ambiguous(self) -> None:
        found_ = self.events(
            ("bash", 'juno search "login expiry"', "no results"),
            ("bash", 'juno search "auth timeout"', found()),
        )
        self.assertEqual(core.retry_pairs(found_, "none", frozenset()), [])

    def test_a_first_search_that_found_the_same_file_is_no_retry(self) -> None:
        found_ = self.events(
            ("bash", 'juno search "login timeout"', found()),
            ("bash", 'juno search "auth timeout"', found()),
        )
        self.assertEqual(core.retry_pairs(found_, "none", frozenset()), [])

    def test_one_call_with_two_wordings_reads_the_empty_one(self) -> None:
        out = found() + '\nno results for: "login timeout"'
        found_ = self.events(("bash", 'juno search "login timeout" "auth timeout"', out))
        self.assertEqual([(s.query, s.hits) for s in found_], [
            ("login timeout", ()), ("auth timeout", (NOTE,))
        ])  # fmt: skip

    def test_reads_what_juno_search_prints(self) -> None:
        hit = {"relpath": NOTE, "heading": "Notes", "day": "2026-11-01", "snippet": "auth x"}
        out = search_cmd.render([hit], {}) + '\nno results for: "login timeout"'
        found_ = self.events(("bash", 'juno search "login timeout" "auth timeout"', out))
        self.assertEqual([s.hits for s in found_], [(), (NOTE,)])
        self.assertEqual(core.search_hits(search_cmd.render([], {})), [])

    def test_json_output_and_a_vault_grep(self) -> None:
        data = json.dumps({"query": "auth", "results": [{"relpath": NOTE}]})
        found_ = self.events(
            ("bash", "grep -rli signin ~/notes-vault", ""),
            ("bash", "grep -rn auth /home/dev/notes-vault/knowledge", f"{VAULT}/{NOTE}:5:auth"),
            ("bash", "juno search auth --json", data),
            ("bash", "grep -rn auth /tmp/elsewhere", "/tmp/elsewhere/a.md:1:auth"),
            ("bash", "grep -rn auth /home/dev/notes-vault2", "/home/dev/notes-vault2/a.md:1:a"),
            ("bash", "grep -rc auth ~/notes-vault", f"{VAULT}/{NOTE}:0"),
            ("bash", 'grep -rn "auth|login" ~/notes-vault', ""),
        )
        self.assertEqual(
            [(s.query, s.hits) for s in found_],
            [("signin", ()), ("auth", (NOTE,)), ("auth", (NOTE,))],
        )


class Accept(unittest.TestCase):
    def inputs(self, glossary: str = "", **over: Any) -> core.Inputs:
        base: dict[str, Any] = {
            "preset": "none",
            "generic": frozenset({"config", "the"}),
            "existing": userglossary.parse(glossary, "none"),
            "rejected": frozenset(),
            "user_texts": (core.padded("fix the signin and the payout flow", "none"),),
            "private": lambda text: "@" in text,
            "in_vault": lambda key: key in {"login", "payment", "auth"},
        }
        base.update(over)
        return core.Inputs(**base)

    def test_each_check_has_its_reason(self) -> None:
        groups, dropped = core.accept(
            [
                {"terms": ["signin", "login"]},
                {"terms": ["signin", "login"]},
                {"terms": ["config", "settings"]},
                {"terms": ["zebra", "quokka"]},
                {"terms": ["x", "login"]},
                {"terms": ["pr", "login"]},
                {"terms": ["a=b", "login"]},
                {"terms": ["one", "two", "three", "four", "five", "six", "seven"]},
                {"terms": ["payout", "dev@example.com"]},
                {"terms": "signin"},
            ],
            self.inputs(),
        )
        self.assertEqual(groups, [["signin", "login"]])
        self.assertEqual(dropped, {
            "duplicate": 1, "generic": 1, "ungrounded": 1, "length": 1, "short": 1,
            "format": 2, "count": 1, "private": 1,
        })  # fmt: skip

    def test_known_bridge_rejected_and_merged_size(self) -> None:
        glossary = (
            "- auth = authentication\n- signin = sign-in\n- payout = a2 = b2 = c2 = d2 = f2\n"
        )
        rejected = frozenset({frozenset({"payment", "payout"})})
        groups, dropped = core.accept(
            [["auth", "authentication"], ["signin", "auth"], ["payout", "payment"],
             ["payout", "payment2"], ["signin", "login"]],
            self.inputs(glossary, rejected=rejected),
        )  # fmt: skip
        self.assertEqual(groups, [["signin", "login"]])
        self.assertEqual(dropped, {"known": 1, "bridge": 1, "rejected": 1, "count": 1})

    def test_a_term_must_be_in_the_vault_and_another_typed(self) -> None:
        only_typed = self.inputs(in_vault=lambda key: False)
        self.assertEqual(core.accept([["signin", "login"]], only_typed)[1], {"ungrounded": 1})
        same_term = self.inputs(in_vault=lambda key: key == "signin")
        self.assertEqual(core.accept([["signin", "logon"]], same_term)[1], {"ungrounded": 1})

    def test_the_cap(self) -> None:
        inputs = self.inputs(
            user_texts=(core.padded("signin payout ledger bucket", "none"),),
            in_vault=lambda key: key in {"login", "payment", "journal", "storage"},
        )
        groups, dropped = core.accept(
            [["signin", "login"], ["payout", "payment"], ["ledger", "journal"],
             ["bucket", "storage"]],
            inputs,
        )  # fmt: skip
        self.assertEqual(len(groups), 3)
        self.assertEqual(dropped, {"capped": 1})

    def test_rejected_pairs_come_from_removes_and_undos_not_merges(self) -> None:
        add = userglossary.add("- auth = authentication\n", ["auth", "login"], "none")[0]
        merge = {
            "id": "w1",
            "file": "glossary.md",
            "verb": "glossary",
            "hunks": [[0, ["- auth = authentication"], ["- auth = authentication = login"]]],
        }
        undo = {
            "id": "w2",
            "file": "glossary.md",
            "verb": "undo",
            "of": "w1",
            "hunks": [[0, ["- auth = authentication = login"], ["- auth = authentication"]]],
        }
        remove = {"id": "w3", "file": "glossary.md", "verb": "glossary",
                  "hunks": [[1, ["- payout = payment"], []]]}  # fmt: skip
        self.assertEqual(add, "- auth = authentication = login\n")
        self.assertEqual(core.rejected_pairs([merge], "none"), set())
        found_ = core.rejected_pairs([merge, undo, remove], "none")
        self.assertEqual(
            found_,
            {frozenset({"auth", "login"}), frozenset({"authentication", "login"}),
             frozenset({"payout", "payment"})},
        )  # fmt: skip


class Run(CardCase):
    def setUp(self) -> None:
        super().setUp()
        self.write(NOTE, NOTE_TEXT)

    def transcript(self, rows: list[str]) -> str:
        path = os.path.join(self.sb.root, "t.jsonl")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(rows) + "\n")
        return path

    def go(self, data: dict[str, Any], rows: list[str] | None = None) -> dict[str, Any]:
        self.dirty("why does the login timeout fire so early in billing-api?")
        path = self.transcript(retry_rows() if rows is None else rows)
        return self.run_card(with_extract(card(), data), transcript=path)

    def glossary(self) -> str | None:
        path = self.vp("glossary.md")
        if not os.path.exists(path):
            return None
        with open(path, "rb") as handle:
            return handle.read().decode("utf-8")

    def verb(self, *argv: str) -> tuple[int, str]:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.main(list(argv), dict(self.env, CLAUDE_CODE_SESSION_ID=SID))
        return code, buffer.getvalue()

    def writes(self) -> list[dict[str, Any]]:
        return [r for r in writelog.read(self.cfg()) if r.get("file") == "glossary.md"]

    def test_a_search_retry_writes_a_group_with_no_model_proposal(self) -> None:
        self.assertEqual(self.glossary(), TEMPLATE)
        row = self.go({"glossary": []})
        self.assertEqual(self.sections(row)["glossary"], "ok", row)
        self.assertEqual(self.glossary(), TEMPLATE + "- login = auth\n")
        self.assertEqual(row["glossary"], {"written": ["login = auth"], "dropped": {}})
        (rec,) = self.writes()
        self.assertEqual(
            (rec["verb"], rec["actor"], rec["run"]), ("glossary", "job:card", row["run"])
        )
        self.assertTrue(rec["engine"])

    def test_a_prompt_between_the_searches_writes_nothing(self) -> None:
        row = self.go({"glossary": []}, retry_rows(prompt_between=True))
        self.assertEqual(self.sections(row)["glossary"], "none")
        self.assertEqual(self.glossary(), TEMPLATE)

    def test_model_groups_are_checked_and_drops_counted(self) -> None:
        data = {
            "glossary": [
                {"terms": ["login", "session tokens"]},
                {"terms": ["config", "settings"]},
                {"terms": ["zebra", "quokka"]},
                {"terms": ["timeout", "dev@example.com"]},
            ]
        }
        row = self.go(data, [])
        self.assertEqual(self.sections(row)["glossary"], "ok", row)
        self.assertEqual(self.glossary(), TEMPLATE + "- login = session tokens\n")
        self.assertEqual(row["glossary"]["dropped"], {"generic": 1, "ungrounded": 1, "private": 1})

    def test_the_card_does_not_ground_a_typed_word(self) -> None:
        # the card text names "refund rounding"; only the card holds "rounding" in the vault
        row = self.go({"glossary": [["login", "rounding"]]}, [])
        self.assertEqual(self.sections(row)["glossary"], "dropped:ungrounded", row)
        self.assertEqual(self.glossary(), TEMPLATE)

    def test_merges_into_the_line_that_shares_a_term(self) -> None:
        self.write("glossary.md", "# Mine\n- auth = authentication\n- deploy = release")
        row = self.go({"glossary": []})
        self.assertEqual(self.sections(row)["glossary"], "ok", row)
        self.assertEqual(
            self.glossary(), "# Mine\n- auth = authentication = login\n- deploy = release\n"
        )

    def test_undo_run_reverts_several_groups_merged_into_one_line(self) -> None:
        before = "# Mine\n- auth = authentication\n- deploy = release\n"
        self.write("glossary.md", before)
        self.dirty("check the signin and payout flows")
        row = self.go({"glossary": [["signin", "auth"], ["payout", "payment"]]})
        self.assertEqual(len(row["glossary"]["written"]), 3, row)
        self.assertEqual(
            self.glossary(),
            "# Mine\n- auth = authentication = login = signin\n- deploy = release\n"
            "- payout = payment\n",
        )
        code, out = self.verb("undo", "--run", row["run"])
        self.assertEqual(code, 0, out)
        self.assertIn("3 of 3 writes reverted", out)
        with open(self.vp("glossary.md"), "rb") as handle:
            self.assertEqual(handle.read(), before.encode("utf-8"))

    def test_three_groups_per_run(self) -> None:
        self.dirty("check the signin, payout, journal and bucket flows")
        data = {
            "glossary": [
                ["payout", "payment"],
                ["bucket", "storage"],
                ["signin", "auth"],
                ["journal", "receipts"],
            ]
        }
        row = self.go(data)
        self.assertEqual(row["glossary"]["dropped"], {"capped": 2})
        self.assertEqual(len(row["glossary"]["written"]), 3)
        self.assertEqual(len(self.writes()), 3)

    def undo_case(self, before: str, terms: list[str]) -> bytes:
        self.write("glossary.md", before)
        self.redirty()
        row = self.go({"glossary": [terms]}, [])
        self.assertEqual(self.sections(row)["glossary"], "ok", row)
        self.assertNotEqual(self.glossary(), before)
        self.assertEqual(self.verb("undo", "--run", row["run"])[0], 0)
        with open(self.vp("glossary.md"), "rb") as handle:
            return handle.read()

    def test_undo_run_restores_the_file_byte_for_byte(self) -> None:
        self.dirty("check the signin, payout, bucket and journal flows")
        for before, terms in (
            (TEMPLATE, ["payout", "payment"]),
            ("# Mine\n\n- auth = authentication\n<!-- kept -->\n", ["signin", "auth"]),
        ):
            with self.subTest(before=before):
                self.assertEqual(self.undo_case(before, terms), before.encode("utf-8"))

    def test_undo_run_restores_the_exact_bytes_of_an_unchanged_file(self) -> None:
        # nothing was written since, so undo puts back the text itself (#124): no newline is
        # added at the end and CRLF line ends stay
        self.dirty("check the bucket and journal flows")
        got = self.undo_case("- deploy = release", ["bucket", "storage"])
        self.assertEqual(got, b"- deploy = release")
        got = self.undo_case("- deploy = release\r\n- ship = publish\r\n", ["journal", "receipts"])
        self.assertEqual(got, b"- deploy = release\r\n- ship = publish\r\n")

    def test_undo_run_deletes_a_file_the_run_created(self) -> None:
        os.unlink(self.vp("glossary.md"))
        row = self.go({"glossary": []})
        self.assertEqual(self.glossary(), "- login = auth\n")
        self.assertEqual(self.verb("undo", "--run", row["run"])[0], 0)
        self.assertIsNone(self.glossary())

    def test_an_undone_group_is_not_learned_again(self) -> None:
        row = self.go({"glossary": []})
        self.assertEqual(self.verb("undo", "--run", row["run"])[0], 0)
        self.redirty()
        again = self.go({"glossary": []})
        self.assertEqual(self.sections(again)["glossary"], "dropped:rejected", again)
        self.assertEqual(self.glossary(), TEMPLATE)

    def test_kind_off_writes_nothing_and_leaves_the_prompt(self) -> None:
        self.set_config("[glossary]\nlearn = false\n")
        row = self.go({"glossary": [["login", "auth"]]})
        self.assertEqual(self.sections(row)["glossary"], "none")
        self.assertNotIn("glossary", row)
        self.assertEqual(self.glossary(), TEMPLATE)
        self.assertNotIn('"glossary"', str(self.calls[0]["prompt"]))

    def test_the_state_lists_the_groups_and_the_start_notice_names_the_kind(self) -> None:
        self.write("glossary.md", "- deploy = release\n")
        learnnotice.notice(self.cfg())  # the first start only seeds the marker
        row = self.go({"glossary": []})
        prompt = str(self.calls[0]["prompt"])
        self.assertIn("Glossary groups:\n- deploy = release", prompt)
        notice = learnnotice.notice(self.cfg())
        line = notice.line if notice else ""
        self.assertIn("glossary 1", line)
        self.assertIn(f"juno undo --run {row['run']}", line)


if __name__ == "__main__":
    unittest.main()
