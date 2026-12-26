"""A checkout that stays on a ticket branch does not file a read-only visit under it (#118)."""

import contextlib
import io
import json
import os
import re
import time
import unittest
from typing import Any

from juno import cli
from juno.adapters import fs, ledgerio
from juno.core import doctor_tickets, ledger, routing, sessionkey, shellwork, ticketwork, toolrec
from juno.core.detect import Tickets
from juno.core.ledger import Segment
from tests.support import slack, timing
from tests.support.cardcase import CardCase, card
from tests.support.hooks import SID, git

STAY = "ABC-123"
WORK = "ABC-456"


def open_text(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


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

    def last(self) -> dict[str, Any]:
        """The ledger row of the last tool call."""
        return [e for e in self.ledger() if e["ev"] == "tool"][-1]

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

    def test_a_commit_behind_shell_syntax_or_a_wrapper_counts(self) -> None:
        for command in (
            "if ! git diff --cached --quiet; then git commit -m x; fi",
            "timeout 60 git push",
            'cd "$(git rev-parse --show-toplevel)" && git commit -m x',
            "bash -c 'git commit -m x'",
        ):
            with self.subTest(command):
                self.bash(command, cwd=self.main)
                self.assertEqual(self.last()["commits"], [["alpha", STAY]])
        self.assertEqual(self.target()["key"], STAY)

    def test_the_branch_of_a_commit_is_the_one_before_the_command_switched(self) -> None:
        tree = self.worktree()
        git(self.main, "branch", "main")
        for repo, key in ((self.main, STAY), (tree, WORK)):  # a worktree has its own reflog
            other = "main" if repo == self.main else "spare"
            git(repo, "checkout", "-q", *([] if other == "main" else ["-b"]), other)
            self.bash(f"git commit -m x && git push && git checkout {other}", cwd=repo)
            self.assertEqual(self.last()["commits"], [["alpha", key]])
            git(repo, "checkout", "-q", f"feature/{key}")
            self.bash(f"git push; git checkout {other}", cwd=repo)  # refused: no entry for it
            self.assertEqual(self.last()["commits"], [["alpha", key]])

    def test_a_switch_to_another_ticket_never_lends_its_ticket_to_the_commit(self) -> None:
        git(self.main, "checkout", "-q", "-b", f"feature/{WORK}")
        log = os.path.join(self.main, ".git", "logs", "HEAD")
        for text in ("", None):  # an entry far older than the command, then no reflog at all
            if text is None:
                os.unlink(log)
            else:
                raw = open_text(log)
                fs.atomic_write(log, re.sub(r"> \d+ ", "> 1000000000 ", raw).encode())
            self.bash(f"git push && git checkout feature/{WORK}", cwd=self.main)
            self.assertEqual(self.last()["commits"], [["alpha", None]])

    def test_changing_files_through_bash_is_work_on_the_ticket_but_no_edit(self) -> None:
        for command in (
            "sed -i '' s/a/b/ a.py",
            "cat > b.py <<'EOF'\nx\nEOF",
            f"echo x >> {self.main}/notes.txt",
            "git mv a.py b.py",
        ):
            with self.subTest(command):
                self.bash(command, cwd=self.main)
                self.assertEqual(self.last().get("changes"), [["alpha", STAY]])
        self.assertIn(f"ticket:{STAY}", self.packs())
        self.assertEqual((self.target()["key"], self.target()["tickets"]), (STAY, [STAY]))
        self.assertEqual((self.seg().edit_total, self.seg().worked), (0, False))

    def test_output_kept_outside_the_checkout_leaves_the_call_a_visit(self) -> None:
        for command in (
            f"git -C {self.main} log > {self.sb.root}/x",
            "git log > /dev/null 2>&1",
            "echo 'a > b.py'",
            "cat <<'EOF'\nx > b.py\nEOF",
            f"cp a.py {self.sb.root}/copy.py",
        ):
            with self.subTest(command):
                self.bash(command, cwd=self.main)
                self.assertNotIn("changes", self.last())
        self.assertEqual(self.target()["tickets"], [])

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
            "if git diff --quiet; then echo no; else git commit -m x; fi": ["/w"],
            "git add -A && { git commit -m x; }": ["/w"],
            "for i in 1 2; do git push && break; done": ["/w"],
            "for r in a b; do git -C /w/$r push; done": [],
            "timeout 60 git push": ["/w"],
            "timeout -k 5 60 git push": ["/w"],
            "! git push": ["/w"],
            "bash -c 'git commit -m x'": ["/w"],
            "bash -o pipefail -lc 'cd /a && git commit -m \"x y\"'; git push": ["/a", "/w"],
            'cd "$(git rev-parse --show-toplevel)" && git commit -m x': ["/w"],
            "cd $(git -C /a rev-parse --show-toplevel) && git push": ["/a"],
            'REPO=/a; cd "$REPO" && git commit -m x': ["/a"],
            "(cd /a && git commit -m x) && git push": ["/a", "/w"],
            "pushd /a && git commit -m x; popd; git push": ["/a", "/w"],
            "env X=1 git commit": ["/w"],
            "env -u X git commit": ["/w"],
            "GIT_EDITOR=true git commit": ["/w"],
            "sudo -u me git push": ["/w"],
            "command git push; command -v git push": ["/w"],
            "nohup git push &": ["/w"],
            "time git push": ["/w"],
            "retry 3 git push": ["/w"],
            "su me -c 'git push'": ["/w"],
            "out=$(git push 2>&1); echo $out": ["/w"],
            "git --git-dir=/a/.git --work-tree=/a commit -m x": ["/a"],
            "git commit -m \"$(cat <<'EOF'\nfix: don't (a)\n\nEOF\n)\" && cd /a && git push": [
                "/w",
                "/a",
            ],
            "git add . \\\n && git commit -m x": ["/w"],
            "git push  # then git -C /a push": ["/w"],
            "git commit -m 'open": ["/w"],
            "cd /a && git commit -m 'open": [],
            "echo git push": [],
            "ssh host git push": [],
            "ssh host 'git push'": [],
            "git push --dry-run": [],
        }
        for command, want in cases.items():
            self.assertEqual(toolrec.commit_dirs(command, "/w", "/h"), want, command)

    def test_the_files_a_command_changes(self) -> None:
        cases: dict[str, list[str]] = {
            "sed -i '' 's/a/b/' x.py": ["/w/x.py"],
            "sed -i.bak -e 's/a/b/' x.py /a/y.py": ["/w/x.py", "/a/y.py"],
            "sed -n '1,5p' x.py": [],
            "perl -pi -e 's/a/b/' x.py": ["/w/x.py"],
            "perl -ne 'print' x.py": [],
            "make | tee -a log.txt": ["/w/log.txt"],
            "echo x > a.txt 2>&1": ["/w/a.txt"],
            "make &> out.txt; make 2>err.txt": ["/w/out.txt", "/w/err.txt"],
            "cd /a && echo x >> b": ["/a/b"],
            "echo x > $OUT": [],
            "echo x >/dev/null": [],
            "echo '> a.txt' \"> b\"": [],
            "python3 - <<'EOF'\nx > 3\nEOF": [],
            "[[ a > b ]] && (( 2 > 1 ))": [],
            "mv a.py /a/b.py": ["/w/a.py", "/a/b.py"],
            "cp /a/x.py y.py": ["/w/y.py"],
            "cp -t /a x.py": ["/a"],
            "rm -rf build": ["/w/build"],
            "git -C /a mv x y": ["/a"],
            "git rm x": ["/w"],
            "git apply --check p.diff": [],
            "git apply p.diff": ["/w"],
            "git diff > /tmp/x": ["/tmp/x"],
            "grep -rl a /a | xargs sed -i '' 's/a/b/'": ["/a"],
            "git ls-files | xargs sed -i 's/a/b/'": ["/w"],
            "find /a -name '*.py' -exec sed -i 's/a/b/' {} +": ["/a"],
            "find src -name '*.pyc' -delete": ["/w/src"],
            "for f in a b; do sed -i 's/a/b/' $f; done": [],
        }
        for command, want in cases.items():
            found = shellwork.events(command, "/w", "/h")
            self.assertEqual([e.path for e in found if e.kind == "write"], want, command)

    def test_which_checkout_calls_switch_the_branch(self) -> None:
        cases = {
            "git checkout main": ["main"],
            "git checkout -b new origin/main": ["new"],
            "git switch -c new": ["new"],
            "git switch -": ["-"],
            "git checkout -- a.py": [],
            "git checkout main a.py": [],
        }
        for command, want in cases.items():
            found = shellwork.events(command, "/w", "/h")
            self.assertEqual([e.target for e in found], want, command)

    @timing
    def test_a_long_command_is_read_quickly(self) -> None:
        body = 'it\'s a "line" $(with) `marks` > and more\n' * 5000
        start = time.perf_counter()
        found = shellwork.events(f"cat > a <<'EOF'\n{body}EOF\ngit commit -m x", "/w", "/h")
        self.assertEqual([e.kind for e in found], ["write", "commit"])
        self.assertLess(time.perf_counter() - start, slack(1.0))


if __name__ == "__main__":
    unittest.main()
