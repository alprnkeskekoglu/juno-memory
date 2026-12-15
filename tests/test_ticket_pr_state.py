import json
import os
import stat
import unittest
from typing import Any

from juno.adapters import cardrun
from juno.adapters.learnkinds import ticket
from juno.adapters.learnkinds.base import Ctx
from juno.core import prstate, routing
from tests.support import PYTHON, REPO
from tests.test_ticket_kind import KEY, TicketCase, extract, line, result, say, tool

URL = "https://github.com/acme/billing-api/pull/42"
MERGED_ROW = "PR #42 merged; billing-api change is rules only."
FIXTURE = os.path.join(REPO, "tests", "fixtures", "ticket_pr_unmerged.jsonl")
GH = """#!{python}
import json, os, sys
with open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8") as handle:
    handle.write(" ".join(sys.argv[1:]) + "\\n")
states = json.loads(os.environ.get("FAKE_GH_STATES", "{{}}"))
number = sys.argv[3]
if number not in states:
    sys.exit(1)
print(json.dumps(states[number]))
"""


def opened(number: str = "42") -> list[str]:
    url = f"https://github.com/acme/billing-api/pull/{number}"
    return [
        tool("Bash", {"command": f"gh pr create --title {KEY}"}, f"c{number}"),
        result(f"c{number}", url),
        say(f"Opened PR #{number} for {KEY}: {url}"),
    ]


def unmerged() -> list[str]:
    return [
        *opened(),
        say(f"PR #42 for {KEY} passed: the checks are green and it already holds the rule."),
        say(f"PR #42 for {KEY} has not been merged yet; it waits for a reviewer."),
    ]


def merge(number: str = "42", out: str = "", error: bool = False) -> list[str]:
    text = out or f"Squashed and merged pull request acme/billing-api#{number} ({KEY})"
    item = {"type": "tool_result", "tool_use_id": f"m{number}", "content": text}
    done = json.dumps({"type": "user", "message": {"content": [{**item, "is_error": error}]}})
    return [tool("Bash", {"command": f"gh pr merge {number} --squash"}, f"m{number}"), done]


def work(text: str, evidence: str = "PR #42 for") -> dict[str, Any]:
    return extract(line("Work", "billing-api", text, evidence))


class Claims(unittest.TestCase):
    def numbers(self, text: str) -> dict[str, set[str]]:
        return {n: said for n, (said, _) in prstate.claims(text).items()}

    def test_merged_landed_shipped_and_closed_are_claims(self) -> None:
        self.assertEqual(self.numbers(MERGED_ROW), {"42": {"merged"}})
        self.assertEqual(self.numbers("PR #42 landed on develop"), {"42": {"merged"}})
        self.assertEqual(self.numbers("billing-api#42 shipped to develop"), {"42": {"merged"}})
        self.assertEqual(self.numbers(f"{URL} closed without merging"), {"42": {"closed"}})

    def test_observed_states_denials_and_futures_are_not_claims(self) -> None:
        for text in (
            "PR #42 opened, checks passed, not merged yet",
            "PR #42 has not been merged yet",
            "PR #42 hasn't been merged",
            "PR #42 is to be merged after review",
            "PR #42 goes out once merged",
            "PR #42 already holds the rule",
            "Merged the two config files into one",
            f"branch feature/{KEY}, PR {URL}, review passed",
        ):
            self.assertEqual(self.numbers(text), {}, text)

    def test_a_claim_belongs_to_the_prs_of_its_clause(self) -> None:
        self.assertEqual(self.numbers("PR #41 merged; PR #42 opened"), {"41": {"merged"}})
        self.assertEqual(self.numbers("PR #41 opened; PR #42 merged"), {"42": {"merged"}})
        both = {"41": {"merged"}, "42": {"merged"}}
        self.assertEqual(self.numbers("PR #41 and PR #42 merged"), both)
        self.assertEqual(self.numbers("Merged after review. PR #41 and PR #42 are in"), both)
        self.assertEqual(self.numbers("PR #42 opened. Merged after review."), {"42": {"merged"}})


class Events(unittest.TestCase):
    def digest(self, *commands: str, said: str = "") -> str:
        parts = [f"Last assistant messages (oldest first):\n{said}"] if said else []
        if commands:
            parts.append("Bash commands (oldest first):\n" + "\n".join(commands))
        return "\n\n".join(parts)

    def test_assistant_text_is_not_an_event(self) -> None:
        said = "PR #42 merged. PR #42 is closed. https://github.com/acme/billing-api/pull/42"
        self.assertEqual(prstate.events(self.digest(said=said)), {})

    def test_merge_and_close_commands_and_reported_states(self) -> None:
        self.assertEqual(
            prstate.events(self.digest("$ gh pr merge 42 --squash\n  (no output)")),
            {"42": {"merged"}},
        )
        self.assertEqual(
            prstate.events(self.digest(f"$ gh pr close {URL}\n  (no output)")),
            {"42": {"closed"}},
        )
        view = '$ gh pr view 42 --json state\n  {"state":"MERGED"}'
        self.assertEqual(prstate.events(self.digest(view)), {"42": {"merged"}})
        api = '$ gh api repos/acme/billing-api/pulls/42\n  {"number": 42, "merged": false}'
        self.assertEqual(prstate.events(self.digest(api)), {})
        bare = "$ gh pr merge --squash\n  Merged pull request acme/billing-api#42"
        self.assertEqual(prstate.events(self.digest(bare)), {"42": {"merged"}})

    def test_failed_and_auto_merges_are_not_events(self) -> None:
        failed = "$ gh pr merge 42 --squash (error)\n  base branch policy prohibits the merge"
        boundary = "Commits, pushes and PRs:\n- gh pr merge 42 --squash"
        self.assertEqual(prstate.events(boundary + "\n\n" + self.digest(failed)), {})
        self.assertEqual(prstate.events(boundary), {"42": {"merged"}})
        auto = "$ gh pr merge 42 --auto\n  Pull request #42 will be automatically merged"
        self.assertEqual(prstate.events(self.digest(auto)), {})

    def test_free_text_in_an_output_is_no_event_even_with_one_pr(self) -> None:
        said = f"Opened {URL}"
        for command in (
            "$ git log --oneline -3\n  abc123 Merged the config loaders",
            "$ ./deploy.sh staging\n  shipped to staging, old release closed",
            '$ gh pr view 42 --json title\n  {"title":"Fix closed-account billing"}',
            "$ gh pr merge 42\n  Pull request #42 will be added to the merge queue",
        ):
            self.assertEqual(prstate.events(self.digest(command, said=said)), {}, command)

    def test_a_command_without_a_number_stands_for_the_only_pr(self) -> None:
        one = self.digest("$ gh pr merge --squash\n  (no output)", said=f"Opened {URL}")
        self.assertEqual(prstate.events(one), {"42": {"merged"}})
        two = self.digest("$ gh pr merge --squash\n  (no output)", said=f"Opened {URL} and PR #41")
        self.assertEqual(prstate.events(two), {})

    def test_unshown_checks_each_pr_and_merged_supports_closed(self) -> None:
        digest = self.digest("$ gh pr merge 41\n  (no output)")
        self.assertEqual(prstate.unshown("PR #41 merged; PR #42 opened", digest), [])
        self.assertEqual(prstate.unshown("PR #41 opened; PR #42 merged", digest), ["42"])
        self.assertEqual(prstate.unshown("PR #41 and PR #42 merged", digest), ["42"])
        self.assertEqual(prstate.unshown("PR #41 closed", digest), [])
        closed = self.digest("$ gh pr close 41\n  (no output)")
        self.assertEqual(prstate.unshown("PR #41 merged", closed), ["41"])


class EvidenceRule(TicketCase):
    def test_passed_and_not_merged_yet_rejects_a_merged_row(self) -> None:
        self.session()
        row = self.go(work(MERGED_ROW), unmerged())
        self.assertEqual(self.sections(row)["ticket"], "dropped:unsupported-state", row)
        self.assertEqual(row["ticket"]["dropped"], {"unsupported-state": 1})
        self.assertEqual(self.task(), "")

    def test_a_merge_call_in_the_digest_accepts_the_same_row(self) -> None:
        self.session()
        row = self.go(work(MERGED_ROW, "gh pr merge 42"), unmerged() + merge())
        self.assertEqual(self.sections(row)["ticket"], "ok", row)
        self.assertIn(f"- [billing-api] {MERGED_ROW} · ", self.task())

    def test_a_merged_api_result_accepts_the_same_row(self) -> None:
        self.session()
        view = tool("Bash", {"command": "gh pr view 42 --json state"}, "v1")
        rows = [*unmerged(), view, result("v1", '{"state":"MERGED"}')]
        row = self.go(work(MERGED_ROW, '{"state":"MERGED"}'), rows)
        self.assertEqual(self.sections(row)["ticket"], "ok", row)

    def test_noisy_outputs_in_a_one_pr_segment_do_not_accept_the_row(self) -> None:
        self.session()
        rows = [
            *unmerged(),
            tool("Bash", {"command": "git log --oneline -3"}, "g1"),
            result("g1", "abc123 Merged the config loaders"),
            tool("Bash", {"command": "gh pr view 42 --json title"}, "g2"),
            result("g2", '{"title":"Fix closed-account billing"}'),
        ]
        row = self.go(work(MERGED_ROW), rows)
        self.assertEqual(row["ticket"]["dropped"], {"unsupported-state": 1})

    def test_a_failed_merge_call_is_not_a_merge(self) -> None:
        self.session()
        row = self.go(work(MERGED_ROW), unmerged() + merge(out="checks pending", error=True))
        self.assertEqual(row["ticket"]["dropped"], {"unsupported-state": 1})

    def test_the_tally_counts_the_new_reason_with_the_others(self) -> None:
        self.session()
        data = extract(
            line("Work", "billing-api", MERGED_ROW, "PR #42 for"),
            line("Work", "other", "PR #42 shipped to develop for the rounding fix", "PR #42 for"),
            line(
                "Summary", "summary", "A summary nobody wrote in the segment", "text nobody wrote"
            ),
            line("Tests", "outcome", "PR #42 opened, checks passed, not merged yet", "PR #42 for"),
        )
        row = self.go(data, unmerged())
        self.assertEqual(self.sections(row)["ticket"], "ok", row)
        self.assertEqual(row["ticket"]["dropped"], {"unsupported-state": 2, "unanchored": 1})
        self.assertIn("- [outcome] PR #42 opened, checks passed, not merged yet · ", self.task())
        self.assertNotIn("merged;", self.task())

    def test_each_pr_of_a_row_is_checked(self) -> None:
        self.session()
        rows = opened("41") + opened() + merge("41")
        good, bad = "PR #41 merged; PR #42 opened for review", "PR #41 opened; PR #42 merged"
        data = extract(
            line("Work", "billing-api", good, "gh pr merge 41"),
            line("Work", "other", bad, "gh pr merge 41"),
        )
        row = self.go(data, rows)
        self.assertEqual(row["ticket"]["dropped"], {"unsupported-state": 1})
        self.assertIn(f"- [billing-api] {good} · ", self.task())
        self.assertNotIn("[other]", self.task())

    def test_replaying_the_recorded_segment_writes_no_merged_row(self) -> None:
        self.session()
        with open(FIXTURE, encoding="utf-8") as handle:
            rows = handle.read().splitlines()
        row = self.go(work(MERGED_ROW, f"PR #42 for {KEY} passed"), rows)
        self.assertEqual(row["ticket"]["dropped"], {"unsupported-state": 1})
        self.assertNotIn("merged", self.task())


class LiveState(TicketCase):
    def setUp(self) -> None:
        super().setUp()
        self.gh = os.path.join(self.sb.root, "gh")
        with open(self.gh, "w", encoding="utf-8") as handle:
            handle.write(GH.format(python=PYTHON))
        os.chmod(self.gh, os.stat(self.gh).st_mode | stat.S_IXUSR)
        self.gh_log = os.path.join(self.sb.root, "gh.log")
        os.environ["FAKE_GH_LOG"] = self.env["FAKE_GH_LOG"] = self.gh_log
        self.states({})

    def owner(self, owner: str = "acme", gh: str = "") -> None:
        self.set_config(f'[threads]\ngh = "{gh or self.gh}"\ngh_owner = "{owner}"\n')

    def states(self, states: dict[str, Any]) -> None:
        os.environ["FAKE_GH_STATES"] = self.env["FAKE_GH_STATES"] = json.dumps(states)

    def seen(self) -> list[str]:
        if not os.path.exists(self.gh_log):
            return []
        with open(self.gh_log, encoding="utf-8") as handle:
            return handle.read().splitlines()

    def test_an_open_pr_is_not_written_as_merged_even_with_a_merge_call(self) -> None:
        self.owner()
        self.states({"42": {"state": "OPEN", "title": f"{KEY} rule"}})
        self.session()
        row = self.go(work(MERGED_ROW, "gh pr merge 42"), unmerged() + merge())
        self.assertEqual(row["ticket"]["dropped"], {"unsupported-state": 1})
        self.assertNotIn("merged", self.task())
        self.assertEqual(self.seen(), ["pr view 42 -R acme/billing-api --json state,title"])

    def test_a_merged_pr_is_written_without_a_merge_call(self) -> None:
        self.owner()
        self.states({"42": {"state": "MERGED", "title": f"{KEY} rule"}})
        self.session()
        row = self.go(work(MERGED_ROW), unmerged())
        self.assertEqual(self.sections(row)["ticket"], "ok", row)
        self.assertIn(f"- [billing-api] {MERGED_ROW} · ", self.task())

    def test_a_failing_gh_falls_back_to_a_merge_call(self) -> None:
        self.owner()
        self.session()
        row = self.go(work(MERGED_ROW, "gh pr merge 42"), unmerged() + merge())
        self.assertEqual(self.sections(row)["ticket"], "ok", row)
        self.assertEqual(len(self.seen()), 1)

    def test_a_failing_gh_falls_back_to_no_merge_call(self) -> None:
        self.owner()
        self.session()
        row = self.go(work(MERGED_ROW), unmerged())
        self.assertEqual(row["ticket"]["dropped"], {"unsupported-state": 1})
        self.assertEqual(len(self.seen()), 1)

    def test_no_gh_falls_back_to_the_evidence_rule(self) -> None:
        self.owner(gh=os.path.join(self.sb.root, "missing", "gh"))
        self.session()
        row = self.go(work(MERGED_ROW, "gh pr merge 42"), unmerged() + merge())
        self.assertEqual(self.sections(row)["ticket"], "ok", row)

    def test_no_owner_makes_no_call(self) -> None:
        self.states({"42": {"state": "MERGED", "title": KEY}})
        self.set_config(f'[threads]\ngh = "{self.gh}"\n')
        self.session()
        row = self.go(work(MERGED_ROW), unmerged())
        self.assertEqual(row["ticket"]["dropped"], {"unsupported-state": 1})
        self.assertEqual(self.seen(), [])

    def test_a_pr_of_another_owner_makes_no_call(self) -> None:
        self.owner("other-org")
        self.states({"42": {"state": "MERGED", "title": KEY}})
        self.session()
        row = self.go(work(MERGED_ROW), unmerged())
        self.assertEqual(row["ticket"]["dropped"], {"unsupported-state": 1})
        self.assertEqual(self.seen(), [])

    def test_propose_makes_no_call(self) -> None:
        self.owner()
        self.states({"42": {"state": "MERGED", "title": KEY}})
        self.session()
        seg = self.seg()
        path = self.transcript(*unmerged())
        digest = cardrun.build(self.cfg(), seg, routing.card_targets(seg), path)
        placed, dropped = ticket.propose(Ctx(self.cfg(), seg, digest), work(MERGED_ROW))
        self.assertEqual((placed, dropped), ([], {"unsupported-state": 1}))
        self.assertEqual(self.seen(), [])

    def test_at_most_three_calls_per_run_under_the_vault_lock(self) -> None:
        self.owner()
        merged = {"state": "MERGED", "title": KEY}
        self.states(dict.fromkeys(("41", "42", "43", "44"), merged))
        self.session()
        rows = [*opened("41"), *opened(), *opened("43"), *opened("44")]
        text = "PR #41, PR #42, PR #43 and PR #44 merged for the rounding fix"
        row = self.go(work(text, "PR #41 for"), rows)
        self.assertEqual(row["ticket"]["dropped"], {"unsupported-state": 1})
        self.assertEqual(len(self.seen()), ticket.GH_CALLS)
