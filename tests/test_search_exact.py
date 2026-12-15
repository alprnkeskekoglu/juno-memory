"""Dotted names and URLs in a query are searched as the words they are written as (#1235):
`config.toml`, `v1.2.3` and `foo.bar.baz` as FTS5 phrases first, a URL as its host and path
words, and recall without its cue words and stopwords."""

import json
import unittest
from typing import Any
from unittest import mock

from juno.adapters import index, indexquery, recall
from juno.core import search as core
from tests.test_writegate_cli import Base

DECOYS = {
    "config.toml": (
        "notes/configfile.md",
        {
            "notes/configfile.md": "# Provider keys\n\nconfig.toml holds the provider keys.\n",
            "notes/loader.md": "# Config loader\n\nThe loader reads its config from a toml file.\n",
            "notes/settings.md": "# Settings\n\nSettings: config comes from a toml file.\n",
        },
    ),
    "v1.2.3": (
        "notes/release.md",
        {
            "notes/release.md": "# Export fix\n\nRelease v1.2.3 shipped the export fix.\n",
            "notes/plan.md": "# Plan v1\n\nThe v1 plan has 3 phases; phase 2 starts in May.\n",
        },
    ),
    "foo.bar.baz": (
        "notes/module.md",
        {
            "notes/module.md": "# Handler\n\nThe handler lives in foo.bar.baz and loads late.\n",
            "notes/calls.md": "# Foo calls\n\nfoo calls bar, then bar calls baz.\n",
        },
    ),
}

FEED = "# Social feed\n\nWe read posts from x.com through the reader job.\n"
LINKS = "# Links\n\n" + "".join(
    f"- https://{site}.com/x/{n} x links\n" for n, site in enumerate(("a", "b", "c", "d", "e"))
)


class Terms(unittest.TestCase):
    def test_a_url_keeps_its_host_and_path_words(self) -> None:
        url = "https://www.x.com/jack/status/20?ref=a#top"
        self.assertEqual(core.query_tokens(f"how {url}"), ["how", "x", "jack", "status"])
        self.assertEqual(core.query_phrases(url), [["x", "com"]])

    def test_dotted_names_are_phrases_and_still_tokens(self) -> None:
        text = "see config.toml, v1.2.3 and foo.bar.baz."
        self.assertEqual(
            core.query_tokens(text),
            ["see", "config", "toml", "v1", "2", "3", "and", "foo", "bar", "baz"],
        )
        self.assertEqual(
            core.query_phrases(text), [["config", "toml"], ["v1", "2", "3"], ["foo", "bar", "baz"]]
        )
        self.assertEqual(core.query_phrases("plain words only"), [])

    def test_phrase_modes_require_the_phrase_then_rank_by_the_other_words(self) -> None:
        terms = core.query_terms("decide config.toml")
        self.assertEqual(
            core.phrase_modes(terms, {"decide": ["decided"]}),
            [
                '"config toml" AND ("decide" OR "decided")',
                '"config toml" AND ("config toml" OR "decide" OR "decided")',
            ],
        )
        self.assertEqual(core.phrase_modes(core.query_terms("config.toml"), {}), ['"config toml"'])
        self.assertEqual(core.phrase_modes(core.query_terms("decide config"), {}), [])

    def test_several_names_fall_back_to_any_one_of_them(self) -> None:
        terms = core.query_terms("change config.toml v1.2.3")
        self.assertEqual(
            core.phrase_modes(terms, {})[-1],
            '("config toml" OR "v1 2 3") AND ("config toml" OR "v1 2 3" OR "change")',
        )
        self.assertEqual(
            core.phrase_modes(core.query_terms("config.toml v1.2.3"), {}),
            ['"config toml" AND "v1 2 3"', '("config toml" OR "v1 2 3")'],
        )

    def test_url_words_are_required_together_or_beside_the_host(self) -> None:
        terms = core.query_terms("read https://x.com/jack")
        self.assertEqual((terms.words, terms.urls), (["read"], ["x", "jack"]))
        self.assertEqual(
            core.phrase_modes(terms, {}),
            ['"x com" AND "jack" AND "read"', '"x com" AND ("x com" OR "jack" OR "read")'],
        )
        no_host = core.query_terms("file:///srv/app.log")
        self.assertEqual(core.phrase_modes(no_host, {}), ['"srv" AND "app" AND "log"'])

    def test_one_letter_parts_make_no_phrase(self) -> None:
        self.assertEqual(core.query_phrases("e.g. a.b"), [])
        self.assertEqual(core.query_tokens("e.g."), ["e", "g"])

    def test_dropped_words_leave_names_and_urls_alone(self) -> None:
        terms = core.query_terms("what is the.plan https://x.com/status", drop={"what", "status"})
        self.assertEqual(terms.tokens, ["is", "the", "plan", "x", "status"])
        self.assertEqual(terms.phrases, [["the", "plan"], ["x", "com"]])


class Ranking(Base):
    def search(self, query: str) -> list[str]:
        code, out = self.juno("search", query, "--json")
        self.assertEqual(code, 0, out)
        data: dict[str, Any] = json.loads(out)
        return [r["relpath"] for r in data["results"]]

    def test_the_exact_dotted_name_ranks_first(self) -> None:
        for _, files in DECOYS.values():
            for rel, text in files.items():
                self.put(rel, text)
        for query, (exact, _) in DECOYS.items():
            with self.subTest(query=query):
                self.assertEqual(self.search(query)[:1], [exact])

    def test_two_names_in_one_query_put_both_exact_notes_first(self) -> None:
        for _, files in DECOYS.values():
            for rel, text in files.items():
                self.put(rel, text)
        got = self.search("config.toml v1.2.3")[:2]
        self.assertEqual(sorted(got), ["notes/configfile.md", "notes/release.md"])

    def test_a_url_finds_the_note_on_its_host(self) -> None:
        self.put("notes/feed.md", FEED)
        self.put("notes/links.md", LINKS)
        self.assertEqual(self.search("https://x.com/jack/status/20")[:1], ["notes/feed.md"])
        self.assertEqual(self.search("x.com")[:1], ["notes/feed.md"])
        # a link to another post on the same host is a mention of it too: both lead
        self.put("notes/saved.md", "# Saved\n\n- https://x.com/someone/status/1 for later\n")
        got = self.search("https://x.com/jack/status/20")[:2]
        self.assertEqual(sorted(got), ["notes/feed.md", "notes/saved.md"])

    def test_a_dotted_name_without_an_exact_mention_falls_back(self) -> None:
        self.put("notes/loader.md", DECOYS["config.toml"][1]["notes/loader.md"])
        self.assertEqual(self.search("config.toml"), ["notes/loader.md"])


class Wordings(Base):
    """A dotted name leaves the Turkish glossary wording (#101), the user glossary wording (#106)
    and the stem fallback as they were: the same terms as the query without it."""

    def test_glossary_wordings_and_stems_still_merge(self) -> None:
        self.set_config('[language]\npreset = "tr"\n')
        self.put("glossary.md", "- auth = authentication = login\n")
        self.put("notes/configfile.md", DECOYS["config.toml"][1]["notes/configfile.md"])
        self.put("notes/devir.md", "# Devir\n\nsprint devir notu\n")
        self.put("notes/login.md", "# Login\n\nThe login page keeps the session.\n")
        self.put("notes/mute.md", "# Alerts\n\nWe mute the alert at night.\n")

        def search(query: str) -> dict[str, Any]:
            code, out = self.juno("search", query, "--json", "--limit", "8")
            self.assertEqual(code, 0, out)
            data: dict[str, Any] = json.loads(out)
            return data

        data = search("sessize auth config.toml devrini")
        plain = search("sessize auth devrini")
        self.assertEqual(data["english"], {"sessize": ["silence", "mute", "quiet"]})
        self.assertEqual(data["synonyms"], {"auth": ["authentication", "login"]})
        self.assertIn("devir", data["stems"]["devrini"])
        for key in ("english", "synonyms", "stems"):
            self.assertEqual(data[key], plain[key], key)
        paths = [r["relpath"] for r in data["results"]]
        self.assertEqual(paths[0], "notes/configfile.md")
        for rel in ("notes/devir.md", "notes/login.md", "notes/mute.md"):
            self.assertIn(rel, paths)


class Recall(Base):
    def setUp(self) -> None:
        super().setUp()
        for _, files in DECOYS.values():
            for rel, text in files.items():
                self.put(rel, text)
        self.put("notes/feed.md", FEED)
        self.put("notes/links.md", LINKS)
        self.put("notes/howto.md", "# How we work\n\nHow did we work? We did read and we did.\n")
        index.sync(self.cfg)

    def top(self, typed: str) -> str:
        return recall.block(self.cfg, typed, 4000)

    def test_a_url_prompt_finds_the_host_note(self) -> None:
        self.assertIn("notes/feed.md", self.top("how did we read https://x.com/jack/status/20"))

    def test_a_dotted_name_prompt_finds_its_note(self) -> None:
        self.assertIn("notes/configfile.md", self.top("what did we decide about config.toml"))

    def test_cue_words_and_stopwords_are_not_searched(self) -> None:
        with mock.patch.object(indexquery, "search", wraps=indexquery.search) as spy:
            self.assertEqual(self.top("what was that, last time?"), "")
        self.assertLessEqual({"what", "was", "that", "last", "time"}, spy.call_args.kwargs["drop"])

    def test_turkish_stopwords_and_cues_drop_folded(self) -> None:
        typed = "geçen sefer bunu için nasıl çözmüştük"
        drop = recall.dropped(self.cfg, typed, "multi")
        self.assertLessEqual({"gecen", "sefer", "bunu", "icin"}, drop)
        self.assertNotIn("cozmustuk", drop)
        self.assertEqual(core.query_terms(typed, "multi", drop).words, ["nasil", "çözmüştük"])


if __name__ == "__main__":
    unittest.main()
