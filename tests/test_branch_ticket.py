"""A checkout that stays on a ticket branch does not file a read-only visit under it (#118)."""

import contextlib
import io
import json
import os
import time
import unittest
from typing import Any

from juno import cli
from juno.adapters import ledgerio
from juno.core import doctor_tickets, ledger, routing, sessionkey, ticketwork, toolrec
from juno.core.detect import Tickets
from juno.core.ledger import Segment
from tests.support.cardcase import CardCase, card
from tests.support.hooks import SID, git

STAY = "ABC-123"
WORK = "ABC-456"
RULES = ledger.Rules(tickets=Tickets(("ABC",)))


class BranchCase(CardCase):
    def setUp(self) -> None:
        super().setUp()
        self.main = self.make_repo("alpha", f"feature/{STAY}")
        git(
            self.main, "-c", "user.name=t", "-c", "user.email=t@example.com",
            "commit", "-q", "--allow-empty", "-m", "first",
        )  # fmt: skip
        self.write("projects/alpha.md", "# alpha\n\n## Gotchas\n- alpha gotcha\n")
        for key in (STAY, WORK):
            self.write(
                f"tasks/{key}.md", f"---\njira: {key}\ntitle: Task {key}\n---\n\n## Notes\n- n\n"
            )

    def worktree(self) -> str:
        tree = os.path.join(self.sb.root, "trees", "alpha-wt")
        os.makedirs(os.path.dirname(tree))
        git(self.main, "worktree", "add", "-q", "-b", f"feature/{WORK}", tree)
        return tree

    def tool(self, name: str, tool_input: dict[str, Any], **fields: Any) -> str:
        payload = self.payload(
            "PostToolUse", tool_name=name, tool_input=tool_input,
            **{"tool_response": {"stdout": ""}, **fields},
        )  # fmt: skip
        return self.context(self.hook("post_tool_use", payload))

    def bash(self, command: str, **fields: Any) -> str:
        return self.tool("Bash", {"command": command}, **fields)

    def edit_in(self, repo: str, **fields: Any) -> str:
        return self.tool("Edit", {"file_path": os.path.join(repo, "a.py")}, **fields)

    def start(self, cwd: str, source: str = "startup") -> str:
        payload = self.payload("SessionStart", cwd=cwd, source=source)
        return self.context(self.hook("session_start", payload))

    def packs(self) -> set[str]:
        return {e["key"] for e in self.ledger() if e["ev"] == "pack"}

    def target(self) -> dict[str, Any]:
        return routing.card_targets(self.seg())[0]


class Criteria(BranchCase):
    def test_a_git_log_in_the_checkout_neither_lists_nor_injects_its_ticket(self) -> None:
        out = self.bash(f"git -C {self.main} log -1")
        self.assertIn("=== Juno pack: repo alpha ===", out)
        self.assertNotIn(STAY, out)
        self.assertEqual(self.packs(), {"repo:alpha"})
        self.assertEqual((self.target()["key"], self.target()["tickets"]), ("-", []))
        self.assertEqual(dict(self.seg().branch_tickets), {STAY: 1})

    def test_the_written_card_of_a_read_only_visit_has_no_ticket(self) -> None:
        self.bash(f"git -C {self.main} log -1")
        for i in range(6):
            self.prompt(f"what does the money type do, part {i}")
        text = card("-").replace("Repos: billing-api", "Repos: alpha")
        self.run_card(text.replace("Tickets: ABC-111111", "Tickets: -"))
        written = self.read("handoffs/alpha.md")
        self.assertIn(f"· {SID[:8]}", written)
        self.assertNotIn(STAY, written)
        self.assertFalse(os.path.exists(self.vp(f"handoffs/{STAY}.md")))
        self.assertNotIn(STAY, self.calls[0]["prompt"])

    def test_an_edit_in_the_checkout_makes_its_ticket_the_target_and_brings_the_pack(self) -> None:
        self.assertNotIn(STAY, self.bash(f"git -C {self.main} log -1"))
        self.assertIn(f"=== Juno pack: ticket {STAY} ===", self.edit_in(self.main))
        self.assertEqual((self.target()["key"], self.target()["tickets"]), (STAY, [STAY]))

    def test_a_typed_key_is_listed(self) -> None:
        self.bash(f"git -C {self.main} log -1")
        self.prompt(f"look at {STAY} please")
        self.assertIn(STAY, self.target()["tickets"])
        self.assertIn(f"ticket:{STAY}", self.packs())

    def test_edits_in_a_worktree_win_over_a_read_checkout(self) -> None:
        tree = self.worktree()
        self.bash(f"git -C {self.main} log -1", cwd=self.main)
        out = self.edit_in(tree, cwd=self.main)  # the session itself runs in the main checkout
        self.assertIn(f"=== Juno pack: ticket {WORK} ===", out)
        self.assertEqual((self.target()["key"], self.target()["tickets"]), (WORK, [WORK]))
        self.assertNotIn(f"ticket:{STAY}", self.packs())


class EdgeCases(BranchCase):
    def test_a_session_that_starts_in_the_checkout_and_only_reads_is_a_visit(self) -> None:
        out = self.start(self.main)
        self.assertIn("=== Juno pack: repo alpha ===", out)
        self.assertNotIn(f"=== Juno pack: ticket {STAY}", out)
        self.tool("Read", {"file_path": os.path.join(self.main, "a.py")}, cwd=self.main)
        self.assertEqual((self.target()["key"], self.target()["tickets"]), ("-", []))
        self.assertEqual(self.packs(), {"repo:alpha"})

    def test_a_compacted_session_gets_the_pack_of_the_ticket_it_worked_on_again(self) -> None:
        self.start(self.main)
        self.edit_in(self.main)
        out = self.start(self.main, "compact")
        self.assertIn(f"=== Juno pack: ticket {STAY} ===", out)

    def test_a_subagent_edit_counts_for_the_parent_session(self) -> None:
        self.assertEqual(self.edit_in(self.main, agent_id="a1"), "")
        self.assertEqual(self.target()["key"], STAY)
        out = self.tool("Read", {"file_path": os.path.join(self.main, "a.py")})
        self.assertIn(f"=== Juno pack: ticket {STAY} ===", out)

    def test_a_subagent_read_is_a_visit_and_its_start_gets_no_ticket_pointer(self) -> None:
        self.bash(f"git -C {self.main} log -1", agent_id="a1")
        self.bash(f"git -C {self.main} log -1")
        self.assertEqual(self.target()["tickets"], [])
        payload = self.payload("SubagentStart", cwd=self.main, agent_id="a1", agent_type="x")
        self.assertNotIn(STAY, self.context(self.hook("subagent_start", payload)))

    def test_commit_and_push_count_as_work_in_the_checkout_they_run_in(self) -> None:
        for command, cwd in (
            ("git commit -m x", self.main),
            (f"git -C {self.main} push", self.work),
            (f"cd {self.main} && git commit -m x", self.work),
        ):
            with self.subTest(command):
                self.bash(command, cwd=cwd, session_id="s" + str(abs(hash(command)))[:8])
                seg = self.seg("s" + str(abs(hash(command)))[:8])
                self.assertEqual(routing.card_targets(seg)[0]["key"], STAY)

    def test_a_commit_in_a_worktree_does_not_count_for_the_checkout_it_is_run_from(self) -> None:
        tree = self.worktree()
        self.bash(f"git -C {tree} commit -m x", cwd=self.main)
        self.assertEqual((self.target()["key"], self.target()["tickets"]), (WORK, [WORK]))

    def test_showing_a_pull_request_url_is_not_work(self) -> None:
        shown = {"stdout": "https://github.com/acme/alpha/pull/7"}
        self.bash("gh pr view 7", cwd=self.main, tool_response=shown)
        self.assertEqual(self.target()["tickets"], [])
        self.assertTrue(self.seg().dirty)  # still a boundary: a card is due

    def test_a_jira_call_that_names_the_key_counts(self) -> None:
        self.bash(f"git -C {self.main} log -1")
        self.tool("mcp__tracker__get_issue", {"issueIdOrKey": STAY})
        self.assertEqual(self.target()["key"], STAY)

    def test_a_detached_head_or_default_branch_gives_no_ticket(self) -> None:
        git(self.main, "checkout", "-q", "--detach")
        self.edit_in(self.main)
        self.assertEqual((self.target()["key"], dict(self.seg().branch_tickets)), ("-", {}))


class Fold(unittest.TestCase):
    def seg(self, *records: dict[str, Any]) -> Segment:
        lines = [json.dumps({"ev": "tool", "agent": False, **r}) for r in records]
        return ledger.fold_lines(SID, lines, RULES)

    def test_an_old_read_row_is_a_visit_and_an_old_edit_row_is_work(self) -> None:
        read = self.seg({"repos": [["a", STAY]]}, {"ev": "start", "repos": [["a", STAY]]})
        self.assertEqual((dict(read.tickets), read.repos), ({}, {"a": None}))
        self.assertEqual(read.branch_tickets[STAY], 2)
        edited = self.seg({"repos": [["a", STAY]], "edits": [["a", STAY]]})
        self.assertEqual(edited.target_ticket(), STAY)

    def test_an_old_commit_row_still_counts_as_work(self) -> None:
        old = self.seg({"repos": [["a", STAY]], "boundary": True})
        self.assertEqual(old.target_ticket(), STAY)
        new = self.seg({"repos": [["a", STAY]], "boundary": True, "commits": []})
        self.assertIsNone(new.target_ticket())

    def test_an_open_session_keeps_the_card_it_already_wrote(self) -> None:
        seg = self.seg({"repos": [["a", STAY]]}, {"ev": "card", "path": f"handoffs/{STAY}.md"})
        self.assertEqual(routing.card_targets(seg)[0]["path"], f"handoffs/{STAY}.md")

    def test_a_visit_is_not_ticket_work(self) -> None:
        self.assertEqual(ticketwork.worked(self.seg({"repos": [["a", STAY]]}), True), [])
        commit = self.seg({"repos": [["a", STAY]], "commits": [["a", STAY]]})
        self.assertEqual(ticketwork.worked(commit, False), [STAY])

    def test_a_typed_key_and_a_branch_name_together_only_list_the_ticket(self) -> None:
        prompt = {"ev": "prompt", "pid": "p", "text": STAY, "tickets": [STAY], "cmd_tickets": []}
        seg = self.seg({"repos": [["a", STAY]]}, prompt)
        self.assertIsNone(seg.target_ticket())
        self.assertEqual(routing.handoff_targets(seg)[0]["tickets"], [STAY])


class Replay(BranchCase):
    def test_it_prints_the_segments_that_lose_a_ticket_and_writes_nothing(self) -> None:
        ledgerio.append(self.cfg(), "read-1", {"ev": "start", "repos": [["alpha", STAY]]})
        ledgerio.append(self.cfg(), "read-1", {"ev": "card", "path": f"handoffs/{STAY}.md"})
        row = {"ev": "tool", "agent": False, "repos": [["alpha", STAY]]}
        ledgerio.append(self.cfg(), "edit-1", {**row, "edits": [["alpha", STAY]]})
        ledgerio.append(self.cfg(), "both-1", {**row, "edits": [["alpha", WORK]]})
        folder = ledgerio.ledger_dir(self.cfg())
        before = {n: os.stat(os.path.join(folder, n)).st_mtime_ns for n in os.listdir(folder)}
        code, out = self.juno("eval", "tickets")
        self.assertEqual(code, 0, out)
        self.assertIn("2 of 3 stored ledgers lose a ticket", out)
        self.assertIn(
            f"{sessionkey.seg8('read-1')} (handoffs/{STAY}.md): loses {STAY}; target {STAY} -> -",
            out,
        )
        self.assertIn(f"{sessionkey.seg8('both-1')} (no card yet): loses {STAY}\n", out + "\n")
        after = {n: os.stat(os.path.join(folder, n)).st_mtime_ns for n in os.listdir(folder)}
        self.assertEqual(before, after)
        data = json.loads(self.juno("eval", "tickets", "--json")[1])
        self.assertEqual((data["ledgers"], len(data["changes"])), (3, 2))

    def juno(self, *argv: str) -> tuple[int, str]:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.main(list(argv), dict(self.env))
        return code, buffer.getvalue()


class DoctorShare(unittest.TestCase):
    NOW = time.mktime((2026, 6, 30, 12, 0, 0, 0, 0, -1))

    def cards(self, listed: int, total: int, day: str = "2026-06-20") -> list[dict[str, Any]]:
        return [
            {
                "seg": f"{n:08x}",
                "time": f"{day} 10:00",
                "key": "-",
                "tickets": [STAY] * (n < listed),
            }
            for n in range(total)
        ]

    def shown(self, cards: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
        return doctor_tickets.share_checks(cards, RULES.tickets, self.NOW)

    def test_a_ticket_on_more_than_a_quarter_of_the_recent_cards_is_an_info_line(self) -> None:
        ((status, _, detail),) = self.shown(self.cards(7, 20))
        self.assertEqual(status, "INFO")
        self.assertIn(f"{STAY} on 7 (35%) of the 20 cards of the last 30 days", detail)

    def test_a_quarter_few_cards_old_cards_and_no_jira_say_nothing(self) -> None:
        self.assertEqual(self.shown(self.cards(5, 20)), [])
        self.assertEqual(self.shown(self.cards(8, 11)), [])
        self.assertEqual(self.shown(self.cards(20, 20, "2026-01-02")), [])
        self.assertEqual(doctor_tickets.share_checks(self.cards(9, 20), Tickets(), self.NOW), [])

    def test_copies_of_one_card_count_once(self) -> None:
        cards = self.cards(5, 20)
        self.assertEqual(self.shown(cards + [dict(cards[0], path="x")] * 9), [])


class CommitDirs(unittest.TestCase):
    def test_the_directory_of_each_commit_push_or_pr(self) -> None:
        cases: dict[str, list[str]] = {
            "git commit -m 'git push later'": ["/w"],
            "git -C /a commit -m x": ["/a"],
            "git -c user.name=x -C /a/b push origin HEAD": ["/a/b"],
            "cd /a && git add -A && git commit -m x; cd /b; git push": ["/a", "/b"],
            "cd sub && git commit -m x": ["/w/sub"],
            "git -C ~/a commit": ["/h/a"],
            "gh pr create --title x": ["/w"],
            "git log -1": [],
            "git stash push": [],
            "gh pr view 3": [],
            "git log --grep 'git commit'": [],
            "git -C $WT commit": [],
            "cd $WT && git commit": [],
            "cd - && git commit": [],
            "cd $WT; cd /a; git commit": ["/a"],
            "cd $WT; cd sub; git commit": [],
            "cat <<'EOF' > x\ngit commit\nEOF": [],
        }
        for command, want in cases.items():
            self.assertEqual(toolrec.commit_dirs(command, "/w", "/h"), want, command)


if __name__ == "__main__":
    unittest.main()
