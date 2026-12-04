import unittest

from juno.core import doctor_scope

RULE = '- 2026-01-01 · {} · src: user abcd1234 · "q"\n'
TOPICS = {"kube": ["kubectl", "pod"], "mail": ["outgoing mail"], "release": ["deploy"]}
REPOS = ["alpha", "beta-api", "juno"]


def rules(*texts: str) -> str:
    return "".join(RULE.format(t) for t in texts)


class ScopeFor(unittest.TestCase):
    def test_one_repo_named(self) -> None:
        found = doctor_scope.scope_for("Run beta-api tests with make check", REPOS, TOPICS)
        self.assertEqual(found, "repo:beta-api")

    def test_two_repos_stay_global(self) -> None:
        self.assertIsNone(doctor_scope.scope_for("Keep alpha and beta-api in step", REPOS, TOPICS))

    def test_a_repo_name_inside_a_word_is_not_named(self) -> None:
        self.assertIsNone(doctor_scope.scope_for("Use alphabetical order", REPOS, TOPICS))

    def test_the_tool_itself_is_not_a_repo(self) -> None:
        self.assertIsNone(doctor_scope.scope_for("Keep Juno notes under ten lines", REPOS, {}))

    def test_a_topic_needs_two_triggers_or_a_phrase(self) -> None:
        self.assertEqual(
            doctor_scope.scope_for("Check the pod with kubectl first", REPOS, TOPICS), "topic:kube"
        )
        self.assertEqual(
            doctor_scope.scope_for("Sign every outgoing mail", REPOS, TOPICS), "topic:mail"
        )
        self.assertIsNone(
            doctor_scope.scope_for("Announce every deploy in the team room", REPOS, TOPICS)
        )


class Checks(unittest.TestCase):
    def test_lists_numbers_and_targets(self) -> None:
        text = rules("Answer briefly", "Run beta-api tests with make check")
        [(level, name, detail)] = doctor_scope.scope_checks(text, REPOS, TOPICS, False)
        self.assertEqual((level, name), ("INFO", "rules scope"))
        self.assertIn("rule 2 -> repo:beta-api", detail)
        self.assertIn("juno rule move --from global --to <scope>", detail)

    def test_warns_when_the_opening_is_tight(self) -> None:
        text = rules("Run beta-api tests with make check")
        self.assertEqual(doctor_scope.scope_checks(text, REPOS, TOPICS, True)[0][0], "WARN")

    def test_nothing_movable_says_nothing(self) -> None:
        self.assertEqual(
            doctor_scope.scope_checks(rules("Answer briefly"), REPOS, TOPICS, True), []
        )

    def test_pinned_rules_stay(self) -> None:
        text = rules("Run beta-api tests with make check").rstrip("\n") + " · pinned\n"
        self.assertEqual(doctor_scope.movable(text, REPOS, TOPICS), [])
