"""Fact keys in the conversation language, when it is not the vault's (#122)."""

import json
import re
from typing import Any

from juno import config
from juno.adapters import index, indexquery, keysbackfill, keysio
from juno.core import cardfmt, replylang
from juno.core import keys as keycore
from tests.support.cardcase import CardCase, card, with_extract
from tests.support.hooks import HookCase

FACTS = ["refunds above the limit need approval", "the payments lead approves refunds"]
SAID = [
    {"fact": FACTS[0], "tr": ["iade onayı", "para iadesi"]},
    {"fact": FACTS[1], "tr": ["iadeyi kim onaylıyor"]},
]
TURKISH = "iade yuvarlama hatasını src/money.py içinde düzelt"
LONG = "Billing runs nightly and writes one ledger row per refund. " * 5


class Spoken(HookCase):
    def test_a_set_language_wins_and_multi_reads_the_prompts(self) -> None:
        for setting, preset, texts, want in (
            ("tr", "none", ["fix it"], "tr"),
            ("tr", "none", ["fix the rounding of the refunds in the export"], ""),
            ("auto", "tr", ["fix the rounding", "and run the tests for that"], ""),
            ("auto", "tr", ["fix the rounding", "and run the tests", "bunu da düzelt"], "tr"),
            ("auto", "tr", [], "tr"),
            ("off", "tr", [], "tr"),
            ("auto", "multi", [], ""),
            ("auto", "multi", ["fix the rounding"], ""),
            ("auto", "multi", [TURKISH, "devam", "bunu da düzelt"], "tr"),
            ("auto", "multi", ["fix it now", "run the tests", "bunu da düzelt"], ""),
            ("auto", "none", [TURKISH], ""),
        ):
            self.assertEqual(replylang.spoken(setting, preset, texts), want, (setting, preset))


class Said(HookCase):
    def test_keys_are_kept_per_kept_fact_and_checked_one_by_one(self) -> None:
        raw = [
            {"fact": FACTS[0], "tr": ["iade onayı", "iade  onayı", "x", "a · b", "para iadesi"]},
            {"fact": "token ghp_" + "a" * 36, "tr": ["gizli anahtar"]},
            FACTS[1],
        ]
        facts, said = keycore.split_said(raw, "tr")
        self.assertEqual(facts, [FACTS[0], "token ghp_" + "a" * 36, FACTS[1]])
        kept, _, dropped = keycore.check_facts(facts)
        self.assertEqual((kept, dropped), (FACTS, 1))
        self.assertEqual(keycore.said_for(FACTS, said), ["iade onayı", "para iadesi"])

    def test_at_most_three_keys_per_fact_and_no_private_ones(self) -> None:
        many = [f"anahtar {c}" for c in "abcde"]
        self.assertEqual(keycore.check_said(many, keycore.SAID_MAX), many[:3])
        self.assertEqual(keycore.check_said(["ghp_" + "a" * 36, 7, "y" * 61], 3), [])
        self.assertEqual(keycore.check_said("text", 3), [])


class CardKeys(CardCase):
    def rows(self) -> list[dict[str, Any]]:
        return list(keysio.load_rows(keysio.keys_path(self.cfg().state)).values())

    def test_a_turkish_conversation_asks_for_and_stores_turkish_keys(self) -> None:
        self.dirty(TURKISH)
        row = self.run_card(with_extract(card(), {"keys": SAID}))
        self.assertEqual(self.sections(row)["keys"], "ok")
        self.assertIn("in Turkish", self.calls[0]["prompt"])
        (stored,) = self.rows()
        self.assertEqual(stored["facts"], FACTS)
        self.assertEqual(
            stored["said"], {"tr": ["iade onayı", "para iadesi", "iadeyi kim onaylıyor"]}
        )

    def test_an_english_conversation_writes_no_extra_keys(self) -> None:
        self.dirty()
        self.run_card(with_extract(card(), {"keys": SAID}))
        self.assertNotIn("Turkish", self.calls[0]["prompt"].split("---JUNO-EXTRACT---")[-1])
        self.assertIn('- "keys": 2-5 strings', self.calls[0]["prompt"])
        (stored,) = self.rows()
        self.assertEqual(stored["facts"], FACTS)
        self.assertNotIn("said", stored)

    def test_an_english_conversation_gets_none_under_a_turkish_setting_either(self) -> None:
        self.set_config('[language]\npreset = "tr"\nreply = "tr"\n')
        self.assertEqual(self.cfg().get_str("language", "preset"), "tr")
        self.dirty("please fix the rounding of the refunds and then run the tests for that")
        self.run_card(with_extract(card(), {"keys": SAID}))
        self.assertIn('- "keys": 2-5 strings', self.calls[0]["prompt"])
        (stored,) = self.rows()
        self.assertEqual((stored["facts"], stored["spoken"]), (FACTS, "en"))
        self.assertNotIn("said", stored)
        self.assertEqual(keysbackfill.status(self.cfg(), "tr")["unsaid"], 0)

    def test_plain_strings_still_store_the_facts_and_leave_the_rest_to_the_batch(self) -> None:
        self.dirty(TURKISH)
        self.run_card(with_extract(card(), {"keys": FACTS}))
        (stored,) = self.rows()
        self.assertEqual(stored["facts"], FACTS)
        self.assertNotIn("said", stored)


class BatchKeys(HookCase):
    def setUp(self) -> None:
        super().setUp()
        self.set_config('[language]\npreset = "tr"\n')
        self.cfg = config.load(dict(self.env))
        self.sent: list[str] = []
        self.fail_at = 0
        self.failure: BaseException = KeyboardInterrupt()

    def passages(self, count: int) -> None:
        for i in range(count):
            self.write(f"notes/item{i:02}.md", f"# Note {i}\n\n{LONG} variant{i:02}x\n")

    def call(self, cfg: config.Config, prompt: str, budget: float, **kw: Any) -> tuple[str, float]:
        if self.fail_at and len(self.sent) + 1 == self.fail_at:
            raise self.failure
        self.sent.append(prompt)
        ids = re.findall(r"id=(\d+)>", prompt)
        if "in Turkish" in prompt:
            return json.dumps({i: ["iade kaydı", "gece faturası"] for i in ids}), 0.02
        found = re.findall(r"id=(\d+)>\n.*?(variant\d\dx)", prompt, re.S)
        return json.dumps({i: [f"{v} fact one", f"{v} fact two"] for i, v in found}), 0.02

    def fill(self, limit: int | None = None, usd: float = 2.0, lang: str = "tr") -> dict[str, Any]:
        return keysbackfill.backfill(self.cfg, limit, usd, self.call, lang)

    def said_prompts(self) -> list[str]:
        return [p for p in self.sent if "in Turkish" in p]

    def rows(self) -> list[dict[str, Any]]:
        return list(keysio.load_rows(keysio.keys_path(self.cfg.state)).values())

    def test_keyed_passages_get_the_second_language_once(self) -> None:
        self.passages(3)
        self.fill(lang="")
        self.assertEqual((len(self.sent), len(self.said_prompts())), (1, 0))
        out = self.fill()
        self.assertEqual((out["said"], out["calls"], out["keyed"]), (3, 1, 0))
        for row in self.rows():
            self.assertEqual(row["said"], {"tr": ["iade kaydı", "gece faturası"]})
            self.assertEqual(len(row["facts"]), 2)
        self.assertEqual(self.fill()["calls"], 0)
        self.assertEqual(len(self.sent), 2)

    def test_an_interrupted_run_never_sends_a_finished_passage_again(self) -> None:
        self.passages(45)
        self.fail_at = 5  # three batches of facts, one of Turkish keys, then the stop
        with self.assertRaises(KeyboardInterrupt):
            self.fill()
        self.assertEqual(sum("said" in r for r in self.rows()), 20)
        self.fail_at = 0
        out = self.fill()
        self.assertEqual((out["keyed"], out["said"], out["calls"]), (0, 25, 2))
        for prompts in (self.said_prompts(), [p for p in self.sent if "in Turkish" not in p]):
            names = [n for p in prompts for n in sorted(set(re.findall(r"variant\d\dx", p)))]
            self.assertEqual((len(names), len(set(names))), (45, 45))

    def test_a_model_failure_and_the_cap_stop_it_and_the_next_run_goes_on(self) -> None:
        self.passages(25)
        self.fail_at, self.failure = 4, cardfmt.Failed("timeout", 0.01)
        out = self.fill()
        self.assertEqual((out["said"], out["stopped"]), (20, "model: timeout"))
        self.fail_at = 0
        self.assertEqual((self.fill(limit=2)["said"], self.fill()["said"]), (2, 3))

    def test_an_answer_with_no_usable_key_is_not_asked_again(self) -> None:
        self.passages(1)
        self.fill(lang="")

        def bad(cfg: config.Config, prompt: str, budget: float, **kw: Any) -> tuple[str, float]:
            return json.dumps({"1": ["ghp_" + "a" * 36]}), 0.02

        out = keysbackfill.backfill(self.cfg, None, 2.0, bad, "tr")
        self.assertEqual((out["said"], out["said_none"]), (0, 1))
        self.assertEqual(self.rows()[0]["said"], {"tr": []})
        self.assertEqual(self.fill()["calls"], 0)

    def test_an_unreadable_answer_is_paid_once_and_asked_again_only_on_request(self) -> None:
        self.passages(2)
        self.fill(lang="")

        def garbage(cfg: config.Config, prompt: str, budget: float, **kw: Any) -> tuple[str, float]:
            return "no json at all", 0.02

        out = keysbackfill.backfill(self.cfg, None, 2.0, garbage, "tr")
        self.assertEqual((out["said"], out["said_none"], out["calls"]), (0, 2, 1))
        self.assertEqual(self.fill()["calls"], 0)
        again = keysbackfill.backfill(self.cfg, None, 2.0, self.call, "tr", retry_said=True)
        self.assertEqual((again["said"], again["calls"]), (2, 1))
        again = keysbackfill.backfill(self.cfg, None, 2.0, self.call, "tr", retry_said=True)
        self.assertEqual(again["calls"], 0)

    def test_the_estimate_shows_the_calls_of_both_languages_and_the_cap(self) -> None:
        self.passages(21)
        out = self.sb.cli("keys", "backfill", "--dry-run")[1]
        self.assertIn("21 of 21 passages pending in 2 calls", out)
        self.assertIn("21 without Turkish keys in 2 more", out)
        self.assertIn("stops at $2.00 for all of it (--max-usd)", out)
        self.assertIn("only with [keys] weight set above 0", out)
        data = json.loads(self.sb.cli("keys", "backfill", "--dry-run", "--json")[1])
        self.assertEqual((data["batches"], data["language_batches"]), (4, 2))
        self.set_config("[keys]\nweight = 1.0\n")
        out = self.sb.cli("keys", "backfill", "--dry-run")[1]
        self.assertIn("without Turkish keys", out)
        self.assertNotIn("weight", out)

    def test_the_verb_takes_the_language_from_the_config_or_the_option(self) -> None:
        self.passages(1)
        self.fill(lang="")
        code, out = self.sb.cli("keys", "status", "--json")
        self.assertEqual((code, json.loads(out)["said"], json.loads(out)["unsaid"]), (0, 0, 1))
        self.set_config('[language]\npreset = "multi"\n')
        out = self.sb.cli("keys", "backfill", "--dry-run", "--json")[1]
        self.assertEqual(json.loads(out)["batches"], 0)
        out = self.sb.cli("keys", "backfill", "--language", "tr", "--dry-run", "--json")[1]
        self.assertEqual((json.loads(out)["batches"], json.loads(out)["unsaid"]), (1, 1))

    def test_a_turkish_key_finds_the_passage_only_while_keys_are_weighted(self) -> None:
        self.passages(1)
        self.fill()
        db, _ = index.sync(self.cfg)
        # Not in the index before the user weighs the keys: recall matches on the facts anyway.
        self.assertEqual(indexquery.search(db, "faturası", keys_weight=2.0, preset="tr"), [])
        self.set_config("[keys]\nweight = 2.0\n")
        db, _ = index.sync(config.load(dict(self.env)))
        found = indexquery.search(db, "faturası", keys_weight=2.0, preset="tr")
        self.assertEqual([h["relpath"] for h in found], ["notes/item00.md"])
        self.assertNotIn("faturas", found[0]["snippet"])
        self.assertEqual(indexquery.search(db, "faturası", keys_weight=0.0, preset="tr"), [])
