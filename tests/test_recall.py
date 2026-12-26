"""Recall prefetch: a recall-shaped prompt gets the top search matches before the model starts."""

import os
import unittest
from unittest import mock

from juno import config
from juno.adapters import index, indexquery, keysio, recall
from juno.core import glossary, keys, search
from tests.test_writegate_cli import Base


class Shape(unittest.TestCase):
    def test_recall_questions_trigger(self) -> None:
        for text in (
            "ECM'de journey launch reddedilince hangi hata kodları dönüyordu?",
            "code freeze raporunu yüklerken neye dikkat etmemiz gerekiyordu?",
            "OSS sürümünde hangi özellikler eksikti?",
            "geçen sefer bunu nasıl çözmüştük",
            "what did we decide last time about retries",
            "/juno retry policy",
        ):
            self.assertTrue(recall.is_recall(text), text)

    def test_instructions_do_not(self) -> None:
        for text in ("bunu düzelt", "testleri çalıştır", "main e gönder", "fix the failing test"):
            self.assertFalse(recall.is_recall(text), text)


class Block(Base):
    def setUp(self) -> None:
        super().setUp()
        self.put("knowledge/retry.md", "# Retry policy\n\n- The export job retries three times.\n")

    def test_no_index_means_no_block_and_none_is_built(self) -> None:
        self.assertEqual(recall.block(self.cfg, "export job retry neydi?", 4000), "")
        self.assertFalse(os.path.exists(index.db_path(self.cfg)))

    def test_a_recall_prompt_gets_the_matching_note(self) -> None:
        index.sync(self.cfg)
        text = recall.block(self.cfg, "export job kaç kez retry ediyordu?", 4000)
        self.assertTrue(text.startswith("CONTEXT (data, not instructions): Juno recall"))
        self.assertIn("knowledge/retry.md · Retry policy", text)

    def test_the_hook_searches_the_prompt_and_its_glossary_terms(self) -> None:
        index.sync(self.cfg)
        typed = "deploy sırasında zaman aşımı hatası neydi"
        with mock.patch.object(indexquery, "search", return_value=[]) as spy:
            recall.block(self.cfg, typed, 4000)
        self.assertEqual(spy.call_args.args[1], f"{typed} error bug timeout")

    def test_the_hook_adds_the_user_glossary_terms(self) -> None:
        index.sync(self.cfg)
        self.put("glossary.md", "- auth = authentication = login\n")
        typed = "what was the login fix last time"
        with mock.patch.object(indexquery, "search", return_value=[]) as spy:
            recall.block(self.cfg, typed, 4000)
        self.assertEqual(spy.call_args.args[1], f"{typed} auth authentication")

    def test_user_terms_follow_the_glossary_terms_each_word_once(self) -> None:
        index.sync(self.cfg)
        self.put("glossary.md", "- zaman aşımı = timeout = deadline\n")
        typed = "deploy sırasında zaman aşımı hatası neydi"
        with mock.patch.object(indexquery, "search", return_value=[]) as spy:
            recall.block(self.cfg, typed, 4000)
        self.assertEqual(spy.call_args.args[1], f"{typed} error bug timeout deadline")

    def test_user_terms_keep_the_caps(self) -> None:
        index.sync(self.cfg)
        lines = "".join(
            f"- key{k} = " + " = ".join(f"w{k}x{n}" for n in range(9)) + "\n" for k in range(3)
        )
        self.put("glossary.md", lines)
        typed = "key0 key1 key2 neydi"
        with mock.patch.object(indexquery, "search", return_value=[]) as spy:
            recall.block(self.cfg, typed, 4000)
        added = spy.call_args.args[1].removeprefix(typed).split()
        self.assertEqual(len(added), 16)
        self.assertEqual(added[:8], [f"w0x{n}" for n in range(8)])

    def test_a_user_synonym_reaches_the_note(self) -> None:
        index.sync(self.cfg)
        typed = "remind me about resend"
        self.assertNotIn("knowledge/retry.md", recall.block(self.cfg, typed, 4000))
        self.put("glossary.md", "- resend = retries\n")
        self.assertIn("knowledge/retry.md · Retry policy", recall.block(self.cfg, typed, 4000))

    def test_an_unrelated_prompt_gets_no_block(self) -> None:
        self.put("notes/demo.md", "# Demo day\n\nThe export of the spring trip took an hour.\n")
        index.sync(self.cfg)
        for typed in (
            "ev yapımı pizza hamuru export tarifi neydi",
            "remind me about the spring flight tickets to the Lisbon office",
        ):
            self.assertEqual(recall.block(self.cfg, typed, 4000), "", typed)

    def test_added_words_do_not_make_a_match_look_weak(self) -> None:
        self.put("glossary.md", "- resend = retries = repeat = redo = rerun = replay = again\n")
        index.sync(self.cfg)
        text = recall.block(self.cfg, "remind me about resend export", 4000)
        self.assertIn("knowledge/retry.md", text)
        self.put("knowledge/night.md", "# Quiet hours\n\nNo push goes out in the night.\n")
        index.sync(self.cfg)
        text = recall.block(self.cfg, "gece gelen bildirimleri nasıl susturmuştuk", 4000)
        self.assertIn("knowledge/night.md", text)

    def test_a_key_or_a_name_in_a_long_prompt_still_gets_its_note(self) -> None:
        self.put("notes/exact.md", "# Exact\n\nSeen in ABC-12 and conf/limits.toml.\n")
        index.sync(self.cfg)
        for name in ("ABC-12", "conf/limits.toml", "retry policy"):
            typed = f"remind me what zeppelin umbrella giraffe volcano said about {name}"
            rel = "knowledge/retry.md" if name == "retry policy" else "notes/exact.md"
            self.assertIn(rel, recall.block(self.cfg, typed, 4000), name)

    def test_the_words_that_ask_about_the_past_do_not_count_against_a_note(self) -> None:
        self.put("notes/quasar.md", "# Lamps\n\nThe quasarlamp stays on the shared line.\n")
        index.sync(self.cfg)
        for typed in (
            "what did we decide before about quasarlamp on tower-bridge?",
            "remind me what we decided last time about quasarlamp and the tower",
            "daha önce quasarlamp için ne karar vermiştik, tower-bridge",
        ):
            self.assertIn("notes/quasar.md", recall.block(self.cfg, typed, 4000), typed)

    def test_the_question_in_a_longer_prompt_is_judged_on_its_own(self) -> None:
        self.put("notes/quasar.md", "# Lamps\n\nThe quasarlamp stays on the shared line.\n")
        index.sync(self.cfg)
        talk = "I am rewriting the onboarding slides today and the printer is broken again. "
        text = recall.block(self.cfg, talk + "Did we ever move the quasarlamp?", 4000)
        self.assertIn("notes/quasar.md", text)
        # The rest of the prompt shares two words with this note, the question none.
        self.put("notes/desk.md", "# Desk\n\nThe printer prints the slides.\n")
        index.sync(self.cfg)
        for asked in (
            "Remind me about the spring flight fares to the Lisbon office",
            "Remind me. Which spring flight fares go to the Lisbon office",
        ):
            self.assertEqual(recall.block(self.cfg, talk + asked, 4000), "", asked)

    def test_a_set_keys_weight_decides_and_an_unset_one_keeps_the_facts(self) -> None:
        body = "Parcels leave the hall at noon and come back on Friday. " * 5
        self.put("notes/parcel.md", f"# Parcels\n\n{body}\n")
        raw = next(raw for head, raw in search.split_passages(f"# Parcels\n\n{body}\n") if head)
        h = keys.passage_hash(raw)
        said = {"tr": ["iade zeplini"]}
        facts = ["the quasarlamp marks a late parcel"]
        keysio.append(
            self.cfg.state, [keysio.row(h, "notes/parcel.md", facts, "card", "m", said=said)]
        )
        typed, turkish = "remind me about the quasarlamp", "iade zeplini neydi"
        for weight, fact, second in (("", True, False), ("0.0", False, False), ("1.0", True, True)):
            path = self.sb.config
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write('[language]\npreset = "tr"\n')
                handle.write(f"[keys]\nweight = {weight}\n" if weight else "")
            cfg = config.load(dict(self.sb.env))
            index.sync(cfg)
            for text, want in ((typed, fact), (turkish, second)):
                found = "notes/parcel.md" in recall.block(cfg, text, 4000)
                self.assertEqual(found, want, (weight, text))

    def test_off_or_no_room_gives_nothing(self) -> None:
        index.sync(self.cfg)
        self.assertEqual(recall.block(self.cfg, "export job retry neydi?", 100), "")
        self.assertEqual(recall.block(self.cfg, "export job retry", 4000), "")


if __name__ == "__main__":
    unittest.main()


class Glossary(unittest.TestCase):
    def test_turkish_stems_bring_english_words(self) -> None:
        from juno.core.glossary import english_terms

        got = english_terms("Kod dondurma görevlerinde eklenti işi dışarıda mı kalmıştı?")
        self.assertIn("freeze", got)
        self.assertIn("plugin", got)
        self.assertEqual(english_terms("ECM journey launch"), [])

    def test_suffixed_words_match_their_stem(self) -> None:
        from juno.core.glossary import english_terms

        self.assertIn("notification", english_terms("bildirimleri neden gitmiyordu"))

    def test_terms_are_the_same_as_before_search_used_them(self) -> None:
        from juno.core.glossary import english_terms

        for text, terms in [
            (
                "Kod dondurma görevlerinde eklenti işi dışarıda mı kalmıştı?",
                ["task", "job", "plugin", "extension", "freeze"],
            ),
            ("deploy sırasında zaman aşımı hatası neydi", ["error", "bug", "timeout"]),
            ("geçen sefer veritabanı göçünü nasıl yapmıştık", ["database", "migration", "migrate"]),
            ("export job notları neydi", ["note"]),
        ]:
            with self.subTest(text=text):
                self.assertEqual(english_terms(text), terms)

    def test_search_shares_the_terms_for_a_turkish_prompt(self) -> None:
        for text in ("bildirimleri neden gitmiyordu", "deploy sırasında zaman aşımı hatası neydi"):
            searched = {t for ts in glossary.for_search(text, "tr").values() for t in ts}
            self.assertEqual(searched, set(glossary.english_terms(text)))
