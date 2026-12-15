"""Reply-language check: the Stop hook flags a reply that is not in `[language] reply` and the
next prompt asks for that language once. Only the reply is read; the ledger keeps no text."""

import os
import statistics
import time
import unittest
from typing import Any
from unittest import mock

from juno import config
from juno.adapters import ledgerio
from juno.cmd import doctor
from juno.core import dashboard_learning, replylang
from tests.support import timing
from tests.support.hooks import SID, HookCase
from tests.test_config import load_text

TR = (
    "Testleri çalıştırdım ve hepsi geçti. Sorun, oturum başladığında kuralın yalnızca bir kez "
    "gönderilmesiydi; uzun oturumlarda model bunu unutuyor. Şimdi Stop kancası yanıtı kontrol "
    "ediyor ve bir sonraki istemde kısa bir hatırlatma ekliyor. Yarın dokümanları da "
    "güncelleyeceğim, sonra PR açarız."
)
EN = (
    "I ran the tests and all of them passed. The problem was that the rule is only sent once "
    "when the session starts, so in long sessions the model forgets it. Now the Stop hook "
    "checks the reply and adds a short reminder on the next prompt. I will update the docs "
    "tomorrow and then we can open the PR."
)
TR_WITH_CODE = (
    "Değişiklik hazır. `src/core/check.py` dosyasını ekledim ve kancaya bağladım:\n\n"
    "```python\ndef handle(payload, cfg):\n"
    "    # this is the entry point of the hook and it returns the output for the model\n"
    "    return None\n```\n\n"
    "Şu yolu da güncelledim: /home/user/project/docs/spec.md ve "
    "https://example.invalid/docs/hooks sayfasına baktım. Commit mesajı taslağı:\n\n"
    "```\nAdd a reply-language check to the Stop hook\n\n"
    "- Record an event when the reply is not in the expected language\n"
    "- Inject one line on the next prompt so that the model can correct itself\n```\n\n"
    "> The PR body says that this is a mechanical check and that it never blocks the model.\n\n"
    "Onaylarsan commit edip PR açarım; testler de geçiyor, bir sorun görmedim."
)
TR_UNCLOSED_FENCE = (
    "Çıktının başı aşağıda, devamı çok uzun olduğu için kesildi; hata ilk satırlarda görünüyor "
    "ve bence sebep eksik bir ayar:\n\n```\nError: the configuration file could not be read "
    "because the path that was given does not exist on this machine and there is no default"
)
MIXED_TR = (
    "Bu PR'da Stop hook'una bir language check ekledim. The classifier strips code first. "
    "Sonra Türkçe harfleri ve küçük bir fonksiyon kelimesi listesini sayıyor; İngilizce "
    "kelimeler çoksa ve Türkçe kanıt azsa yanıtı işaretliyor. Kısa yanıtlar değerlendirilmiyor, "
    "karışık yanıtlar geçiyor. Bence bu yaklaşım yeterli, ama eşikleri birlikte gözden geçirelim."
)
EN_WITH_NAMES = (
    "I talked to Çağla and Gökhan about the rollout plan for İzmir. They want the migration to "
    "run on Thursday night, after the traffic drops, and they asked us to keep the old endpoint "
    "alive for one more week so that the mobile clients can update. I think that is reasonable, "
    "and I will prepare the checklist today."
)
TR_TABLE = (
    "Sonuçlar aşağıda, hepsi beklendiği gibi:\n\n| file | change |\n|---|---|\n"
    "| `src/core/check.py` | `new` |\n| `src/handlers/stop.py` | `edited` |\n\n"
    "Testlerin hepsi geçti, ruff ve mypy temiz. Şimdi dokümanları güncelleyip PR açıyorum; bir "
    "şey eklemek istersen söyle, birlikte bakarız."
)
TR_UNFENCED_DRAFT = (
    "İşte commit mesajı taslağı, kontrol eder misin:\n\nAdd a reply-language check to the Stop "
    "hook\n\nThe Stop hook now checks whether the reply is in the language the user reads. When "
    "it is not, it records an event and the next prompt gets one short line that asks for the "
    "expected language. This is all done without any model call and it is fast."
)
EN_REPORT = (
    "## Summary\n\n- Added `[x] y` key, default `auto`\n- Stop handler now records `ev_a` when "
    "the reply is off\n- Prompt hook injects one line after pinned rules\n- Doctor shows weekly "
    "count\n\n## Tests\n\n| suite | result |\n|---|---|\n| unit | 28 passed |\n\nAll gates "
    "green: lint clean, types clean. Branch pushed, review not opened yet. Next step is to write "
    "the description and request review."
)
NOTE_HEAD = "Juno: your previous reply was not in Turkish"
SYNTHETIC = "<task-notification>x</task-notification>"


class Classifier(unittest.TestCase):
    def test_pure_turkish_passes(self) -> None:
        self.assertIs(replylang.drifted(TR, "tr"), False)

    def test_pure_english_is_flagged(self) -> None:
        self.assertIs(replylang.drifted(EN, "tr"), True)

    def test_turkish_with_english_code_paths_links_quotes_and_a_fenced_draft_passes(self) -> None:
        self.assertIs(replylang.drifted(TR_WITH_CODE, "tr"), False)
        self.assertFalse(replylang.drifted(TR_UNCLOSED_FENCE, "tr"))
        self.assertNotIn("configuration", replylang.words(TR_UNCLOSED_FENCE))
        self.assertIs(replylang.drifted(TR_TABLE, "tr"), False)

    def test_an_unfenced_draft_framed_in_turkish_passes(self) -> None:
        self.assertIs(replylang.drifted(TR_UNFENCED_DRAFT, "tr"), False)

    def test_short_messages_are_not_judged(self) -> None:
        self.assertIsNone(replylang.drifted("Done, the tests pass now.", "tr"))
        self.assertIsNone(replylang.drifted("Tamam, bakıyorum.", "tr"))
        only_code = "Here:\n```\n" + EN + "\n```\n"
        self.assertIsNone(replylang.drifted(only_code, "tr"))

    def test_mixed_but_mostly_turkish_passes(self) -> None:
        self.assertIs(replylang.drifted(MIXED_TR, "tr"), False)
        half = TR + " " + EN
        self.assertIs(replylang.drifted(half, "tr"), False)

    def test_a_terse_english_report_is_flagged(self) -> None:
        self.assertIs(replylang.drifted(EN_REPORT, "tr"), True)

    def test_a_draft_word_inside_code_does_not_excuse_english(self) -> None:
        opener = "Tamam, şimdi bakıyorum, `taslak` hazır. "
        self.assertIs(replylang.drifted(opener + EN, "tr"), True)

    def test_english_with_a_few_turkish_names_is_flagged(self) -> None:
        self.assertIs(replylang.drifted(EN_WITH_NAMES, "tr"), True)

    def test_english_with_one_turkish_opener_is_flagged(self) -> None:
        self.assertIs(replylang.drifted("Tamam, şimdi bakıyorum. " + EN, "tr"), True)
        drafted = "Tamam, şimdi bakıyorum, taslak da hazır. " + EN
        self.assertIs(replylang.drifted(drafted, "tr"), False)

    def test_a_quoted_turkish_line_does_not_save_an_english_reply(self) -> None:
        self.assertIs(replylang.drifted("> Bunu Türkçe yazmalıydın.\n\n" + EN, "tr"), True)

    def test_identifiers_and_mentions_are_not_prose(self) -> None:
        words = replylang.words("@alice runUserHook snake_case --force v1.2 e-posta deploy'u")
        self.assertEqual(words, ["e-posta", "deploy'u"])

    def test_unknown_language_is_not_judged(self) -> None:
        self.assertIsNone(replylang.drifted(EN, "de"))


class Setting(unittest.TestCase):
    def test_auto_follows_the_preset(self) -> None:
        self.assertEqual(load_text("").get_str("language", "reply"), "auto")
        self.assertEqual(load_text('[language]\npreset = "tr"\n').reply_language(), "tr")
        self.assertEqual(load_text('[language]\npreset = "none"\n').reply_language(), "")
        self.assertEqual(load_text('[language]\npreset = "multi"\n').reply_language(), "")
        self.assertEqual(load_text("").reply_language(), "")

    def test_an_explicit_language_or_off_wins(self) -> None:
        for preset in ("none", "multi", "tr"):
            on = load_text(f'[language]\npreset = "{preset}"\nreply = "tr"\n')
            self.assertEqual(on.reply_language(), "tr", preset)
            off = load_text(f'[language]\npreset = "{preset}"\nreply = "off"\n')
            self.assertEqual(off.reply_language(), "", preset)

    def test_an_unknown_value_warns_and_means_auto(self) -> None:
        cfg = load_text('[language]\npreset = "tr"\nreply = "klingon"\n')
        self.assertEqual(cfg.get_str("language", "reply"), "auto")
        self.assertEqual(cfg.reply_language(), "tr")
        self.assertEqual(len(cfg.warnings), 1)


class Hooks(HookCase):
    def setUp(self) -> None:
        super().setUp()
        self.set_config('[language]\npreset = "tr"\n')

    def cfg(self) -> config.Config:
        return config.load(dict(self.env))

    def stop(self, message: str, **extra: Any) -> str:
        payload = self.payload("Stop", last_assistant_message=message, **extra)
        return self.context(self.hook("stop", payload))

    def prompt(self, text: str = "devam et", pid: str = "p1") -> str:
        payload = self.payload("UserPromptSubmit", prompt=text, prompt_id=pid)
        return self.context(self.hook("user_prompt_submit", payload))

    def events(self, name: str) -> list[dict[str, Any]]:
        return [r for r in self.ledger() if r.get("ev") == name]

    def test_stop_records_the_drift_without_text(self) -> None:
        self.prompt("testleri çalıştır")
        out = self.stop(EN)
        self.assertNotIn(NOTE_HEAD, out)
        [drift] = self.events("lang_drift")
        self.assertEqual(set(drift), {"ev", "want", "t"})
        self.assertEqual(drift["want"], "tr")

    def test_a_private_segment_records_the_event_and_no_text_at_all(self) -> None:
        ledgerio.append(self.cfg(), SID, {"ev": "private"})
        self.stop(EN)
        self.assertEqual(len(self.events("lang_drift")), 1)
        with open(os.path.join(self.sb.state, "ledgers", SID + ".jsonl"), encoding="utf-8") as f:
            raw = f.read()
        self.assertNotIn("session starts", raw)
        self.assertEqual(self.events("stop"), [])

    def test_the_next_prompt_asks_for_turkish_once(self) -> None:
        self.prompt("testleri çalıştır", "p1")
        self.stop(EN)
        first = self.prompt("peki sonra?", "p2")
        self.assertIn(NOTE_HEAD, first)
        self.assertIn("Answer in Turkish", first)
        self.assertNotIn(NOTE_HEAD, self.prompt("tamam", "p3"))
        self.assertEqual(len(self.events("lang_note")), 1)

    def test_the_line_comes_right_after_the_pinned_rules(self) -> None:
        self.write(
            "rules/global.md",
            '- 2026-11-17 · Reply in Turkish · src: user abcd1234 · "q" · pinned\n',
        )
        self.stop(EN)
        text = self.prompt("peki sonra?", "p2")
        self.assertTrue(text.startswith("RULES (follow, pinned):\n- Reply in Turkish\n\n"), text)
        self.assertTrue(text.split("\n\n")[1].startswith(NOTE_HEAD), text)

    def test_a_turkish_reply_injects_nothing(self) -> None:
        self.stop(TR)
        self.assertEqual(self.events("lang_drift"), [])
        self.assertNotIn(NOTE_HEAD, self.prompt())

    def test_a_turkish_reply_after_a_drift_clears_it(self) -> None:
        self.stop(EN)
        self.stop(TR, stop_hook_active=True)
        self.assertEqual(len(self.events("lang_ok")), 1)
        self.assertNotIn(NOTE_HEAD, self.prompt())

    def test_a_synthetic_prompt_takes_the_line_and_clears_it(self) -> None:
        self.stop(EN)
        self.assertIn(NOTE_HEAD, self.prompt(SYNTHETIC, "s1"))
        self.stop(TR)
        self.assertNotIn(NOTE_HEAD, self.prompt("devam", "p2"))
        self.assertEqual(len(self.events("lang_note")), 1)

    def test_a_turn_that_asked_for_a_draft_is_not_checked(self) -> None:
        self.prompt("devam et")
        ledgerio.append(self.cfg(), SID, {"ev": "voice_ask", "reg": "voice"})
        self.stop(EN)
        self.assertEqual(self.events("lang_drift"), [])

    def test_subagents_are_not_checked(self) -> None:
        self.stop(EN, agent_id="ag1")
        self.assertEqual(self.events("lang_drift"), [])

    def test_off_checks_nothing(self) -> None:
        with open(self.sb.config, encoding="utf-8") as handle:
            text = handle.read().replace('preset = "tr"', 'preset = "tr"\nreply = "off"')
        with open(self.sb.config, "w", encoding="utf-8") as handle:
            handle.write(text)
        self.assertEqual(self.cfg().warnings, [])
        self.stop(EN)
        self.assertEqual(self.events("lang_drift"), [])

    def test_a_classifier_error_fails_open(self) -> None:
        with mock.patch.object(replylang, "drifted", side_effect=RuntimeError("boom")):
            self.stop(EN)
        self.assertEqual(len(self.events("stop")), 1)
        self.assertEqual(self.events("lang_drift"), [])
        self.assertIn("boom", self.errors())

    def test_doctor_counts_the_drifts_of_the_week(self) -> None:
        cfg = self.cfg()
        [(level, name, text)] = doctor.check_reply_language(cfg)
        self.assertEqual((level, name), ("PASS", "reply language"))
        self.stop(EN)
        self.stop(EN)
        old = {"ev": "lang_drift", "want": "tr", "t": time.time() - 8 * 86400}
        ledgerio.append(cfg, SID, old)
        self.assertEqual(dashboard_learning.ledger_events(cfg.state, time.time(), "lang_drift"), 2)
        [(level, _, text)] = doctor.check_reply_language(cfg)
        self.assertEqual(level, "INFO")
        self.assertTrue(text.startswith("2 replies in 7 days were not in Turkish"), text)


class DoctorOff(HookCase):
    def test_no_line_when_nothing_is_checked(self) -> None:
        self.assertEqual(doctor.check_reply_language(config.load(dict(self.env))), [])


class Speed(unittest.TestCase):
    @timing
    def test_a_4000_char_reply_takes_well_under_a_millisecond(self) -> None:
        for body in (
            EN + " ",
            EN + "\n\n| a | `b` |\n|---|---|\n| `x/y.py` | `z` |\n\n" + TR_WITH_CODE,
        ):
            message = (body * 40)[:4000]
            replylang.drifted(message, "tr")
            batches = []
            for _ in range(9):
                started = time.thread_time()
                for _ in range(20):
                    replylang.drifted(message, "tr")
                batches.append((time.thread_time() - started) * 1000 / 20)
            self.assertLess(statistics.median(batches), 1.0)


if __name__ == "__main__":
    unittest.main()
