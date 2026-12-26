import json
import os
import unittest
from typing import Any
from unittest import mock

from juno.adapters import indexquery
from juno.core import glossary, trstem
from tests.support import SandboxCase, trbench


class Candidates(unittest.TestCase):
    def test_stem_rules(self) -> None:
        self.assertIn("devir", trstem.candidates("devri"))
        self.assertIn("kitap", trstem.candidates("kitabi"))
        self.assertIn("karar", trstem.candidates("kararlari"))
        self.assertIn("agiz", trstem.candidates("agzi"))
        self.assertIn("burun", trstem.candidates("burnu"))
        self.assertIn("ogul", trstem.candidates("oglu"))

    def test_the_ending_daki_gives_the_noun(self) -> None:
        for word, stem in [
            ("depodaki", "depo"),
            ("dosyalardaki", "dosya"),
            ("sepetteki", "sepet"),
            ("masasindaki", "masa"),
            ("serverdaki", "server"),
        ]:
            self.assertIn(stem, trstem.candidates(word), word)
        self.assertEqual(trstem.candidates("evdeki"), [])

    def test_the_ending_iyor_gives_the_verb(self) -> None:
        for word, stem in [
            ("yaziliyor", "yazil"),
            ("cokuyordu", "cok"),
            ("tutuyoruz", "tut"),
            ("okuyorlarmis", "oku"),
            ("bekliyormus", "bekl"),
            ("tasiyorduk", "tasi"),
        ]:
            self.assertIn(stem, trstem.candidates(word), word)
        for word in ("mayor", "surveyor", "yor"):
            self.assertNotIn("may", trstem.candidates(word))
            self.assertNotIn("survey", trstem.candidates(word))

    def test_a_short_verb_matches_its_own_forms_only(self) -> None:
        # `ver*` finds "verify" and `veri` is the noun data.
        terms = [trstem.stem_term(stem) for stem in trstem.candidates("veriyor")]
        self.assertIn('"verdi"', terms)
        self.assertIn('"vermek"', terms)
        self.assertNotIn('"veri"', terms)
        self.assertFalse([t for t in terms if t.endswith("*")])
        self.assertIn('"yazil"*', [trstem.stem_term(s) for s in trstem.candidates("yaziliyor")])
        self.assertIn("bekle", trstem.candidates("bekliyor"))

    def test_short_stems_are_never_prefixes(self) -> None:
        self.assertEqual(trstem.candidates("evler"), [])
        self.assertFalse([c for c in trstem.candidates("elde") if len(c) >= 4])
        self.assertTrue(all(len(c) >= trstem.STEM_MIN for c in trstem.candidates("evde")))
        self.assertEqual(trstem.stem_term("evd"), '"evd"')
        self.assertEqual(trstem.stem_term("devir"), '"devir"*')

    def test_no_vowel_drop_before_a_consonant_suffix_or_a_stop_cluster(self) -> None:
        self.assertNotIn("kitapilar", trstem.candidates("kitaplar"))
        self.assertFalse([c for c in trstem.candidates("evde") if len(c) >= 4])


class TurkishSearch(SandboxCase):
    PRESET = "none"

    def setUp(self) -> None:
        super().setUp()
        self.assertEqual(self.sb.cli("init", *self.sb.install_args())[0], 0)
        with open(self.sb.config, "a", encoding="utf-8") as handle:
            handle.write(f'\n[language]\npreset = "{self.PRESET}"\n')
        self.write("notes/devir.md", "# Devir\n\nsprint devir notu\n")
        self.write("notes/kitap.md", "# Kitap\n\nokunacak kitap listesi\n")
        self.write("notes/karar.md", "# Karar\n\nmimari karar kaydi\n")
        self.write("notes/agiz.md", "# Agiz\n\nagiz kokusu notu\n")
        self.write("notes/ev.md", "# Ev\n\nevaluation evening evrak ev\n")
        self.write("notes/mix.md", "# Mix\n\nholdout deployment\n")

    def write(self, rel: str, text: str) -> None:
        path = os.path.join(self.sb.vault, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def search(self, *argv: str) -> dict[str, Any]:
        code, out = self.sb.cli("search", *argv, "--json")
        self.assertEqual(code, 0)
        data: dict[str, Any] = json.loads(out)
        return data

    def paths(self, data: dict[str, Any]) -> list[str]:
        return [r["relpath"] for r in data["results"]]

    def test_inflected_queries_find_the_stem_through_the_fallback(self) -> None:
        for query, rel, stem in [
            ("devrini", "notes/devir.md", "devir"),
            ("kitabı", "notes/kitap.md", "kitap"),
            ("kararları", "notes/karar.md", "karar"),
            ("ağzı", "notes/agiz.md", "agiz"),
        ]:
            with self.subTest(query=query):
                data = self.search(query)
                self.assertIn(rel, self.paths(data))
                self.assertIn(stem, next(iter(data["stems"].values())))
                self.assertEqual(data.get("unmatched", []), [])

    def test_a_daki_form_finds_the_note_with_the_noun(self) -> None:
        self.write("notes/depo.md", "# Depo\n\nyedek kutular depo rafinda\n")
        for query in ("depodaki", "depodaki kutu", "depodaki anahtar"):
            self.assertIn("notes/depo.md", self.paths(self.search(query))[:5], query)

    def test_stem_is_announced_in_text(self) -> None:
        out = self.sb.cli("search", "devrini")[1]
        self.assertIn('(searched stems "devir" for "devrini")', out)
        self.assertIn("notes/devir.md", out)

    def test_short_stem_does_not_match_ev_prefixes(self) -> None:
        data = self.search("evde")
        self.assertEqual(data["results"], [])
        self.assertNotIn("stems", data)

    def test_swap_typo_is_still_handled_by_the_typo_fallback(self) -> None:
        data = self.search("devri")
        self.assertEqual(self.paths(data), ["notes/devir.md"])
        self.assertEqual(data["corrections"], {"devri": ["devir"]})
        self.assertNotIn("stems", data)

    def test_query_with_hits_is_unchanged(self) -> None:
        data = self.search("holdout deployment")
        self.assertEqual(self.paths(data), ["notes/mix.md"])
        self.assertNotIn("stems", data)
        db = os.path.join(self.sb.state, "index.sqlite3")
        for query in ("holdout deployment", "devir sprint", "kitap"):
            plain = indexquery.search(db, query, limit=5)
            wide = indexquery.search(db, query, limit=5, stems={}, unmatched=[])
            self.assertTrue(plain)
            self.assertEqual(plain, wide)

    def test_stems_also_widen_the_or_fallback(self) -> None:
        data = self.search("devir kitabı")
        self.assertEqual(sorted(self.paths(data)), ["notes/devir.md", "notes/kitap.md"])
        self.assertEqual(sorted(data["stems"]), ["kitabı"])
        self.assertNotIn("unmatched", data)

    def test_unmatched_terms_in_text_and_json(self) -> None:
        out = self.sb.cli("search", "devir zzzfoo")[1]
        self.assertIn("unmatched: zzzfoo", out)
        data = self.search("devir zzzfoo")
        self.assertEqual(self.paths(data), ["notes/devir.md"])
        self.assertEqual(data["unmatched"], ["zzzfoo"])

    def test_stem_and_typo_matched_terms_are_not_unmatched(self) -> None:
        data = self.search("devrini zzzfoo")
        self.assertEqual(data["unmatched"], ["zzzfoo"])
        typo = self.search("holdotu zzzfoo")
        self.assertEqual(typo["unmatched"], ["zzzfoo"])
        self.assertEqual(typo["corrections"], {"holdotu": ["holdout"]})

    def test_no_unmatched_key_when_all_terms_match(self) -> None:
        self.assertNotIn("unmatched", self.search("devir"))


class MultiPresetSearch(TurkishSearch):
    """The default preset: inflected Turkish queries still find their notes."""

    PRESET = "multi"

    def test_a_question_with_a_daki_form_finds_the_note(self) -> None:
        self.write("notes/depo.md", "# Depo\n\nyedek kutular depo rafinda\n")
        self.assertEqual(self.paths(self.search("depodaki anahtar nerede")), ["notes/depo.md"])

    def test_inflected_queries_find_the_stem_through_the_fallback(self) -> None:
        for query, rel in [
            ("devrini", "notes/devir.md"),
            ("kitabı", "notes/kitap.md"),
            ("kararları", "notes/karar.md"),
            ("ağzı", "notes/agiz.md"),
        ]:
            with self.subTest(query=query):
                self.assertIn(rel, self.paths(self.search(query)))

    def test_stems_also_widen_the_or_fallback(self) -> None:
        data = self.search("devir kitabı")
        self.assertEqual(sorted(self.paths(data)), ["notes/devir.md", "notes/kitap.md"])


class GlossarySearch(SandboxCase):
    """Under the Turkish presets a Turkish wording also searches the glossary's English words."""

    CARD = "handoffs/alert.md"

    def setUp(self) -> None:
        super().setUp()
        self.assertEqual(self.sb.cli("init", *self.sb.install_args())[0], 0)
        self.write(
            self.CARD,
            "# Handoffs\n\n## 2026-10-02 10:15 · - · silence a noisy job alert · 0a1b2c01\n"
            "We silenced a noisy job alert for the export and snoozed it for a week.\n",
        )
        for n in range(4):
            self.write(f"notes/alarm-{n}.md", f"# Alarm {n}\n\nThe job alarm {n} fired twice.\n")
        self.write("notes/tr.md", "# Not\n\njob alarmını sessize aldık, sonra açtık\n")

    def preset(self, name: str) -> None:
        with open(self.sb.config, "a", encoding="utf-8") as handle:
            handle.write(f'\n[language]\npreset = "{name}"\n')

    def write(self, rel: str, text: str) -> None:
        path = os.path.join(self.sb.vault, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def search(self, *argv: str) -> dict[str, Any]:
        code, out = self.sb.cli("search", *argv, "--json")
        self.assertEqual(code, 0)
        data: dict[str, Any] = json.loads(out)
        return data

    def paths(self, data: dict[str, Any]) -> list[str]:
        return [r["relpath"] for r in data["results"]]

    def test_turkish_query_finds_the_english_card_in_the_top_3(self) -> None:
        self.preset("tr")
        data = self.search("job alarmını sessize aldık", "--limit", "3")
        self.assertIn(self.CARD, self.paths(data)[:3])
        self.assertEqual(data["english"], {"sessize": ["silence", "mute", "quiet"]})

    def test_the_added_terms_are_printed(self) -> None:
        self.preset("tr")
        out = self.sb.cli("search", "job alarmını sessize aldık")[1]
        self.assertIn('(added English "silence", "mute", "quiet" for "sessize")', out)
        self.assertIn(self.CARD, out)

    def test_preset_none_adds_no_terms(self) -> None:
        self.preset("none")
        data = self.search("job alarmını sessize aldık", "--limit", "3")
        self.assertNotIn("english", data)
        self.assertNotIn(self.CARD, self.paths(data))
        self.assertNotIn("added English", self.sb.cli("search", "job alarmını sessize aldık")[1])

    def test_english_query_results_are_unchanged(self) -> None:
        self.preset("tr")
        for query in ("silence noisy job alert snooze", "job alarm notes", "rotate the alert"):
            with self.subTest(query=query):
                data = self.search(query)
                with mock.patch.object(glossary, "for_search", return_value={}):
                    plain = self.search(query)
                data.pop("index")
                plain.pop("index")
                self.assertEqual(data, plain)
                self.assertNotIn("english", data)

    def test_turkish_hits_stay_when_english_terms_find_nothing(self) -> None:
        self.preset("tr")
        query = "job alarmını gölge"  # "shadow" is in no file
        data = self.search(query)
        self.assertEqual(data["english"], {"gölge": ["shadow"]})
        with mock.patch.object(glossary, "for_search", return_value={}):
            plain = self.search(query)
        self.assertEqual(data["results"], plain["results"])

    def test_turkish_hits_are_merged_not_replaced(self) -> None:
        self.preset("tr")
        found = self.paths(self.search("job alarmını sessize aldık", "--limit", "1"))
        self.assertEqual(found, ["notes/tr.md", self.CARD])

    def test_no_hits_still_says_no_results(self) -> None:
        self.preset("tr")
        out = self.sb.cli("search", "gölge zzqxv")[1]
        self.assertIn('(added English "shadow" for "gölge")', out)
        self.assertTrue(out.rstrip().endswith("no results"), out)

    def test_translated_words_are_not_listed_as_unmatched(self) -> None:
        self.preset("tr")
        self.write("notes/timeout.md", "# Timeout\n\nThe gateway timeout is 15 seconds.\n")
        data = self.search("ödeme zaman aşımı")
        self.assertIn("notes/timeout.md", self.paths(data))
        self.assertEqual(data["unmatched"], ["ödeme"])

    def test_multi_expands_only_turkish_looking_wordings(self) -> None:
        self.preset("multi")
        self.assertIn(self.CARD, self.paths(self.search("job alarmını sessize aldık")))
        self.assertNotIn("english", self.search("silence noisy job alert"))


class UserGlossarySearch(SandboxCase):
    """The user's glossary.md (#105) next to the built-in one: both apply, each word once."""

    CARD = GlossarySearch.CARD
    HUSH = "notes/hush.md"
    preset = GlossarySearch.preset
    write = GlossarySearch.write
    search = GlossarySearch.search
    paths = GlossarySearch.paths

    def setUp(self) -> None:
        super().setUp()
        self.assertEqual(self.sb.cli("init", *self.sb.install_args())[0], 0)
        self.write(
            self.CARD,
            "# Handoffs\n\n## 2026-10-02 10:15 · - · silence a noisy job alert · 0a1b2c01\n"
            "We silenced a noisy job alert for the export and snoozed it for a week.\n",
        )
        self.write("notes/tr.md", "# Not\n\njob alarmını sessize aldık, sonra açtık\n")
        self.write(self.HUSH, "# Hush\n\nThe pager hush window is two hours.\n")
        self.write("glossary.md", "- sessize = silence = hush\n")

    def test_both_expansions_apply_each_word_once(self) -> None:
        self.preset("tr")
        data = self.search("job alarmını sessize aldık", "--limit", "3")
        self.assertEqual(data["english"], {"sessize": ["silence", "mute", "quiet"]})
        self.assertEqual(data["synonyms"], {"sessize": ["hush"]})
        self.assertIn(self.CARD, self.paths(data))
        self.assertIn(self.HUSH, self.paths(data))
        out = self.sb.cli("search", "job alarmını sessize aldık")[1]
        self.assertIn('(added English "silence", "mute", "quiet" for "sessize")', out)
        self.assertIn('(added "hush" for "sessize")', out)

    def test_user_terms_apply_under_every_preset(self) -> None:
        for name in ("none", "multi"):
            with self.subTest(preset=name):
                self.preset(name)
                data = self.search("sessize")
                self.assertIn(self.HUSH, self.paths(data))
                self.assertIn("hush", data["synonyms"]["sessize"])

    def test_without_the_file_results_are_unchanged(self) -> None:
        self.preset("tr")
        os.unlink(os.path.join(self.sb.vault, "glossary.md"))
        data = self.search("job alarmını sessize aldık", "--limit", "3")
        self.assertNotIn("synonyms", data)
        self.assertNotIn(self.HUSH, self.paths(data))


class GlossaryBenchmark(SandboxCase):
    """Ten Turkish/English query pairs over the synthetic 600-file English vault."""

    def test_turkish_queries_find_eight_of_ten_targets_in_the_top_3(self) -> None:
        self.assertEqual(self.sb.cli("init", *self.sb.install_args())[0], 0)
        with open(self.sb.config, "a", encoding="utf-8") as handle:
            handle.write('\n[language]\npreset = "tr"\n')
        trbench.build(self.sb.vault)
        found = {"tr": 0, "en": 0}
        for rel, _, turkish, english in trbench.TARGETS:
            for kind, query in (("tr", turkish), ("en", english)):
                code, out = self.sb.cli("search", query, "--limit", "3", "--json")
                self.assertEqual(code, 0)
                top = [r["relpath"] for r in json.loads(out)["results"]][:3]
                found[kind] += rel in top
        self.assertGreaterEqual(found["tr"], 8, found)
        self.assertEqual(found["en"], 10, found)


if __name__ == "__main__":
    unittest.main()
