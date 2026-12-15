"""The user's synonym glossary (#105): parsing, matching, the `juno glossary` verb and its
place outside the searched and injected content. Every term here is made up."""

import json
import os
import unittest
from unittest import mock

from juno.adapters import glossaryio, index
from juno.core import userglossary as ug
from juno.core import vaultfmt, vaultroute
from tests.support import REPO
from tests.test_writegate_cli import Base

QUOTE = "this is the first typed prompt"


def parse(text: str, preset: str = "none") -> ug.Glossary:
    return ug.parse(text, preset)


def expand(text: str, query: str, preset: str = "none", skip: tuple[str, ...] = ()) -> dict:
    return ug.expand(parse(text, preset), query, preset, skip)


class Parsing(unittest.TestCase):
    def test_list_lines_are_groups_and_other_text_is_ignored(self) -> None:
        found = parse(
            "# Glossary\n\nSome words about the file.\n<!-- - not = a = group -->\n<!--\n"
            "- inside = a = comment\n-->\n- auth = authentication = login\n\n"
            "* deploy = release\n"
        )
        self.assertEqual(
            [(ln.number, [t.text for t in ln.terms]) for ln in found.lines],
            [(8, ["auth", "authentication", "login"]), (10, ["deploy", "release"])],
        )

    def test_unparsed_and_single_term_lines_are_marked(self) -> None:
        found = parse(
            "- auth = = login\n- = alone\n- lonely\n- same = Same\n- " + "x" * 61 + " = y\n"
        )
        self.assertEqual(
            [ln.problem for ln in found.lines],
            [ug.UNPARSED, ug.UNPARSED, ug.SINGLE, ug.SINGLE, ug.UNPARSED],
        )
        self.assertEqual(found.index, {})
        self.assertEqual(ug.add("- lonely\n", ["Lonely", "alone"], "none")[0], "- lonely = alone\n")

    def test_the_template_file_has_no_group(self) -> None:
        with open(os.path.join(REPO, "vault-template", "glossary.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertEqual(len(text.splitlines()), 1)
        self.assertIn("- auth = authentication = login", text)
        self.assertEqual(parse(text).lines, ())


class Matching(unittest.TestCase):
    GROUP = "- auth = authentication = login\n"

    def test_a_term_adds_the_other_terms_of_its_group(self) -> None:
        self.assertEqual(expand(self.GROUP, "auth"), {"auth": ["authentication", "login"]})
        self.assertEqual(
            expand(self.GROUP, "the login page"), {"login": ["auth", "authentication"]}
        )

    def test_whole_words_only(self) -> None:
        self.assertEqual(expand(self.GROUP, "author authorization logins"), {})

    def test_folded_comparison(self) -> None:
        text = "- kimlik doğrulama = authentication\n"
        self.assertEqual(
            expand(text, "KİMLİK DOĞRULAMA hatası", "tr"),
            {"kimlik doğrulama": ["authentication"]},
        )
        self.assertEqual(
            expand(text, "kimlik dogrulama", "tr"), {"kimlik doğrulama": ["authentication"]}
        )
        self.assertEqual(expand(self.GROUP, "AUTH token"), {"auth": ["authentication", "login"]})

    def test_a_multi_word_term_matches_as_a_phrase(self) -> None:
        text = "- pull request = PR = merge request\n"
        self.assertEqual(expand(text, "pull the request"), {})
        self.assertEqual(
            expand(text, "open pull request"), {"pull request": ["PR", "merge request"]}
        )

    def test_short_terms_expand_only_as_two_letter_capitals(self) -> None:
        self.assertEqual(expand("- pr = pull request\n", "pr"), {})
        self.assertEqual(expand("- PR = pull request\n", "pr"), {"PR": ["pull request"]})
        self.assertEqual(expand("- x = extension\n", "x"), {})
        self.assertEqual(
            expand("- PR = pull request\n- pr = press release\n", "PR"), {"PR": ["pull request"]}
        )

    def test_a_query_of_one_group_adds_nothing(self) -> None:
        self.assertEqual(expand(self.GROUP, "auth authentication login"), {})
        self.assertEqual(expand(self.GROUP, "auth login"), {"auth": ["authentication"]})

    def test_words_another_expansion_added_are_skipped(self) -> None:
        self.assertEqual(expand(self.GROUP, "auth", skip=("Login",)), {"auth": ["authentication"]})

    def test_each_word_once_across_terms(self) -> None:
        text = "- auth = authentication\n- login = authentication = sign in\n"
        self.assertEqual(
            expand(text, "auth login"), {"auth": ["authentication"], "login": ["sign in"]}
        )

    def test_caps_per_term_and_per_query(self) -> None:
        many = " = ".join(f"word{n}" for n in range(12))
        found = expand(f"- alpha = {many}\n", "alpha")
        self.assertEqual(sum(len(t.split()) for t in found["alpha"]), ug.TERM_WORDS)
        lines = "".join(
            f"- key{k} = " + " = ".join(f"w{k}x{n}" for n in range(9)) + "\n" for k in range(4)
        )
        found = expand(lines, "key0 key1 key2 key3")
        self.assertEqual(sum(len(t.split()) for ts in found.values() for t in ts), ug.QUERY_WORDS)
        self.assertEqual(list(found), ["key0", "key1"])

    def test_no_file_or_no_term_adds_nothing(self) -> None:
        self.assertEqual(expand("", "auth"), {})
        self.assertEqual(expand(self.GROUP, "export job retry"), {})


class Writing(unittest.TestCase):
    def test_add_appends_or_merges(self) -> None:
        new, merged = ug.add("", ["auth", "login"], "none")
        self.assertEqual((new, merged), ("- auth = login\n", None))
        new, merged = ug.add("# G\n\n- release = ship\n", ["deploy", "release"], "none")
        self.assertEqual((new, merged), ("# G\n\n- release = ship = deploy\n", 3))

    def test_a_group_bridging_two_lines_folds_them_into_the_first(self) -> None:
        text = "- auth = login\n- note\n- release = ship\n"
        new, merged = ug.add(text, ["Login", "ship"], "none")
        self.assertEqual(new, "- auth = login = release = ship\n- note\n")
        self.assertEqual(merged, 1)

    def test_add_checks_the_group(self) -> None:
        for raw in ("auth", "auth = AUTH", "auth = ", "= = ", "a = " + "b" * 61):
            with self.subTest(raw=raw), self.assertRaises(ug.Refused):
                ug.group_terms(raw, "none")

    def test_add_respects_the_read_limit(self) -> None:
        text = "".join(f"- t{n}a = t{n}b\n" for n in range(ug.MAX_LINES))
        with self.assertRaises(ug.Refused):
            ug.add(text, ["new", "fresh"], "none")

    def test_remove_takes_a_group_line(self) -> None:
        text = "# G\n- auth = login\n- release = ship\n"
        self.assertEqual(ug.remove(text, 2, "none"), ("# G\n- release = ship\n", "- auth = login"))
        for number in (1, 4, 0):
            with self.subTest(number=number), self.assertRaises(ug.Refused):
                ug.remove(text, number, "none")


class Classification(unittest.TestCase):
    def test_glossary_md_is_never_content(self) -> None:
        self.assertEqual(vaultfmt.kind_of("glossary.md"), "glossary")
        self.assertIn("glossary", vaultfmt.NEVER_INJECTED_KINDS)
        self.assertEqual(vaultfmt.hidden_reason("glossary.md", "- a = b\n", None), "glossary")
        self.assertEqual(vaultfmt.kind_of("notes/glossary.md"), "note")
        self.assertIn("juno glossary add", vaultroute.hint_for("glossary"))


class Verb(Base):
    def test_add_merges_into_the_line_that_shares_a_term_and_undo_restores_it(self) -> None:
        before = "# Glossary\n\n- release = ship\n"
        self.put("glossary.md", before)
        out = self.ok("glossary", "add", "deploy = release", "--evidence", QUOTE)
        self.assertIn("merged into line 3 of glossary.md", out)
        self.assertEqual(self.get("glossary.md"), "# Glossary\n\n- release = ship = deploy\n")
        self.ok("undo", self.wid(out))
        self.assertEqual(self.get("glossary.md"), before)

    def test_add_to_the_template_file_keeps_its_comment(self) -> None:
        template = self.get("glossary.md")
        self.assertTrue(template.startswith("<!--"), template)
        out = self.ok("glossary", "add", "auth = authentication = login", "--evidence", QUOTE)
        self.assertEqual(self.get("glossary.md"), template + "- auth = authentication = login\n")
        self.ok("undo", self.wid(out))
        self.assertEqual(self.get("glossary.md"), template)

    def test_add_creates_the_file_and_undo_removes_it(self) -> None:
        os.unlink(self.vp("glossary.md"))
        out = self.ok("glossary", "add", "auth = login", "--evidence", QUOTE)
        self.assertEqual(self.get("glossary.md"), "- auth = login\n")
        self.ok("undo", self.wid(out))
        self.assertFalse(os.path.exists(self.vp("glossary.md")))

    def test_the_same_group_twice_writes_nothing(self) -> None:
        self.ok("glossary", "add", "auth = login", "--evidence", QUOTE)
        out = self.ok("glossary", "add", "login = Auth", "--evidence", QUOTE)
        self.assertIn("nothing written", out)

    def test_remove_and_undo(self) -> None:
        self.put("glossary.md", "- auth = login\n- release = ship\n")
        out = self.ok("glossary", "remove", "1", "--evidence", QUOTE)
        self.assertIn("removed - auth = login", out)
        self.assertEqual(self.get("glossary.md"), "- release = ship\n")
        self.ok("undo", self.wid(out))
        self.assertEqual(self.get("glossary.md"), "- auth = login\n- release = ship\n")

    def test_writes_need_anchored_evidence_and_pass_the_privacy_scan(self) -> None:
        self.refused("glossary", "add", "auth = login", "--evidence", "words nobody typed here")
        self.refused("glossary", "add", "support = help@example.com", "--evidence", QUOTE)
        self.refused("glossary", "remove", "1", "--evidence", "words nobody typed here")

    def test_list_prints_line_numbers_and_problems(self) -> None:
        self.put("glossary.md", "# G\n- auth = login\n- lonely\n- a = = b\n")
        out = self.ok("glossary", "list")
        self.assertIn("2: - auth = login", out)
        self.assertIn("3: - lonely (a single term)", out)
        self.assertIn("4: - a = = b (cannot be parsed)", out)
        data = json.loads(self.ok("glossary", "list", "--json"))
        self.assertEqual(data["groups"][0], {"line": 2, "terms": ["auth", "login"]})

    def test_list_without_a_file(self) -> None:
        os.unlink(self.vp("glossary.md"))
        self.assertIn("no synonym groups", self.ok("glossary", "list"))

    def test_read_limit_and_symlink(self) -> None:
        self.put("glossary.md", "".join(f"- t{n}a = t{n}b\n" for n in range(ug.MAX_LINES + 3)))
        text, over = glossaryio.read(self.cfg)
        self.assertTrue(over)
        self.assertEqual(len(text.splitlines()), ug.MAX_LINES)
        self.put("glossary.md", "- big = " + "x " * (ug.MAX_BYTES // 2) + "\n- tail = end\n")
        text, over = glossaryio.read(self.cfg)
        self.assertTrue(over)
        self.assertEqual(text, "")
        os.unlink(self.vp("glossary.md"))
        target = self.put("notes/elsewhere.md", "- auth = login\n")
        os.symlink(target, self.vp("glossary.md"))
        self.assertEqual(glossaryio.read(self.cfg), ("", False))


class Doctor(Base):
    def checks(self) -> list[tuple[str, str]]:
        _, out = self.juno("doctor", "--json", *self.sb.install_args())
        return [
            (c["status"], c["detail"]) for c in json.loads(out)["checks"] if c["name"] == "glossary"
        ]

    def test_silent_for_the_template_and_for_no_file(self) -> None:
        self.assertEqual(self.checks(), [])
        os.unlink(self.vp("glossary.md"))
        self.assertEqual(self.checks(), [])
        _, out = self.juno("doctor", "--json", *self.sb.install_args())
        self.assertNotIn("glossary", out)
        code, out = self.juno("migrate", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertNotIn("glossary", out)
        self.assertFalse(os.path.exists(self.vp("glossary.md")))

    def test_a_clean_file_passes(self) -> None:
        self.put("glossary.md", "- auth = login\n- deploy = release\n")
        self.assertEqual(self.checks(), [("PASS", "glossary.md: 2 synonym groups")])

    def test_findings(self) -> None:
        self.put("glossary.md", "- auth = login\n- a = = b\n- lonely\n- login = sign in\n")
        found = {d.split(":", 1)[1].split()[1]: d for _, d in self.checks()}
        self.assertIn("line 2", found["line"])
        self.assertIn("(line 3)", found["group"])
        self.assertIn('"login" (lines 1, 4)', found["term"])

    def test_over_the_read_limit(self) -> None:
        self.put("glossary.md", "".join(f"- t{n}a = t{n}b\n" for n in range(ug.MAX_LINES + 1)))
        ((status, detail),) = self.checks()
        self.assertEqual(status, "WARN")
        self.assertIn("over its read limit", detail)
        self.assertNotIn("juno ", detail)

    def test_privacy_still_scans_the_file(self) -> None:
        self.put("glossary.md", "- support = help@example.com\n")
        _, out = self.juno("doctor", "--json", *self.sb.install_args())
        privacy = [c["detail"] for c in json.loads(out)["checks"] if c["name"] == "privacy"]
        self.assertTrue(any("glossary.md: possible email" in d for d in privacy), privacy)

    def test_turkish_terms_raise_no_language_finding(self) -> None:
        self.put("glossary.md", "- kimlik doğrulama = authentication = giriş yapmak\n")
        _, out = self.juno("doctor", "--json", *self.sb.install_args())
        language = [c["detail"] for c in json.loads(out)["checks"] if c["name"] == "language"]
        self.assertFalse(any("glossary.md" in d for d in language), language)


class Search(Base):
    """`juno search` with a user glossary: one more wording, merged like the glossary one."""

    CARD = "knowledge/sso.md"

    def setUp(self) -> None:
        super().setUp()
        self.put(self.CARD, "# Single sign on\n\n- The authentication service renews tokens.\n")
        self.put("knowledge/both.md", "# Both\n\n- The authentication login screen is blue.\n")
        for n in range(3):
            self.put(f"notes/auth-{n}.md", f"# Auth {n}\n\nThe auth flag {n} is on.\n")

    def search(self, *argv: str) -> dict:
        code, out = self.juno("search", *argv, "--json")
        self.assertEqual(code, 0, out)
        data: dict = json.loads(out)
        data.pop("index")
        return data

    def paths(self, data: dict) -> list[str]:
        return [r["relpath"] for r in data["results"]]

    def test_a_card_with_only_one_synonym_is_found_and_terms_are_printed(self) -> None:
        self.put("glossary.md", "- auth = authentication = login\n")
        data = self.search("auth", "--limit", "5")
        self.assertIn(self.CARD, self.paths(data))
        self.assertIn("knowledge/both.md", self.paths(data))
        self.assertEqual(data["synonyms"], {"auth": ["authentication", "login"]})
        out = self.ok("search", "auth")
        self.assertIn('(added "authentication", "login" for "auth")', out)
        self.assertIn(self.CARD, out)

    def test_typed_hits_come_first_and_each_passage_once(self) -> None:
        self.put("glossary.md", "- auth = authentication = login\n")
        for limit in (1, 2, 3):
            with self.subTest(limit=limit):
                found = self.paths(self.search("auth", "--limit", str(limit)))
                self.assertTrue(found[0].startswith("notes/auth-"), found)
                self.assertEqual(len(found), len(set(found)))
                self.assertLessEqual(len(found), 2 * limit)

    def test_without_the_file_or_a_term_results_are_unchanged(self) -> None:
        os.unlink(self.vp("glossary.md"))
        plain = self.search("auth")
        unrelated = self.search("renews tokens")
        self.put("glossary.md", "- auth = authentication = login\n")
        self.assertEqual(self.search("renews tokens"), unrelated)
        self.assertNotIn("synonyms", plain)
        self.assertNotIn(self.CARD, self.paths(plain))

    def test_glossary_md_is_never_a_result(self) -> None:
        self.put("glossary.md", "- zebrafish = danio\n")
        for query in ("zebrafish", "danio", "zebrafish danio"):
            with self.subTest(query=query):
                self.assertNotIn("glossary.md", self.paths(self.search(query, "--archive")))
        self.assertIn("no results", self.ok("search", "danio"))

    def test_an_index_built_before_drops_the_file(self) -> None:
        self.put("glossary.md", "- zebrafish = danio\n")
        with mock.patch.object(index, "INDEXED_SKIP_KINDS", frozenset({"generated", "config"})):
            index.sync(self.cfg)
        self.assertNotIn("glossary.md", self.paths(self.search("zebrafish")))

    def test_the_synonym_is_not_listed_as_unmatched(self) -> None:
        self.put("glossary.md", "- signon = authentication\n")
        data = self.search("signon renews")
        self.assertIn(self.CARD, self.paths(data))
        self.assertNotIn("signon", data.get("unmatched", []))


if __name__ == "__main__":
    unittest.main()
