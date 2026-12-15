"""Reply-language check: the Stop hook flags a reply that is not in `[language] reply` and the
next prompt asks for that language once. Only the reply is read; the ledger keeps no text."""

import json
import os
import shutil
import statistics
import tempfile
import time
import unittest
from typing import Any
from unittest import mock

from juno import config
from juno.adapters import ledgerio, transcripttail
from juno.cmd import doctor
from juno.core import dashboard_learning, replylang
from juno.handlers import stop as stop_handler
from tests.support import slack, timing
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
EN_NOTES = (
    "Let me check the config file first and then I will run the tests.",
    "The loader is fine, so this must be in the hook that reads the payload.",
    "Found it: the path was empty when the session had no transcript yet.",
)
TR_FINAL = "Tamam, düzelttim ve testler geçti."
TR_NOTES = (
    "Önce ayar dosyasına bakıyorum, sonra testleri çalıştıracağım.",
    "Yükleyici sağlam görünüyor; sorun büyük ihtimalle kancanın okuduğu alanda.",
    "Buldum: oturumun henüz bir dökümü yokken yol boş geliyordu, bunu düzelttim.",
)


def user(text: str) -> dict[str, Any]:
    return {"type": "user", "message": {"role": "user", "content": text}}


def tool_result(text: str) -> dict[str, Any]:
    block = {"type": "tool_result", "tool_use_id": "t1", "content": text}
    return {"type": "user", "message": {"role": "user", "content": [block]}}


def said(text: str, **extra: Any) -> dict[str, Any]:
    block = {"type": "text", "text": text}
    return {"type": "assistant", "message": {"role": "assistant", "content": [block]}, **extra}


def lines(*entries: dict[str, Any]) -> list[str]:
    return [json.dumps(e, ensure_ascii=False) for e in entries]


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


class Turn(unittest.TestCase):
    def test_the_blocks_after_the_last_turn_start_in_order(self) -> None:
        tail = lines(
            user("ilk soru"),
            said("Old English answer from an earlier turn that must not count here."),
            user("şimdi şunu düzelt"),
            said(EN_NOTES[0]),
            tool_result("log output with many English words in it"),
            said("A subagent report in English.", isSidechain=True),
            said(EN_NOTES[1]),
            {"type": "user", "isMeta": True, "message": {"content": "meta"}},
            {"type": "user", "isSidechain": True, "message": {"content": "subagent prompt"}},
            said(EN_NOTES[2]),
        )
        self.assertEqual(replylang.turn_texts(tail), list(EN_NOTES))

    def test_an_injected_user_entry_starts_a_new_turn(self) -> None:
        for start in (user(SYNTHETIC), user("Subagent finished: report follows")):
            tail = lines(user("şunu düzelt"), *(said(n) for n in EN_NOTES), start, said(TR_FINAL))
            self.assertEqual(replylang.turn_texts(tail), [TR_FINAL])

    def test_no_turn_start_in_the_tail_is_none(self) -> None:
        self.assertIsNone(replylang.turn_texts(lines(said(EN_NOTES[0]), tool_result("x"))))
        self.assertIsNone(replylang.turn_texts([]))

    def test_short_english_notes_add_up_past_the_minimum(self) -> None:
        for note in (*EN_NOTES, TR_FINAL):
            self.assertIsNone(replylang.drifted(note, "tr"))
        self.assertIs(replylang.drifted(TR_FINAL, "tr", EN_NOTES), True)

    def test_a_long_turkish_summary_does_not_excuse_many_english_notes(self) -> None:
        notes = [
            "Let me look at the hook that reads the payload first.",
            "The config loader looks fine, so I will check the ledger next.",
            "Running the focused tests now to see what fails.",
            "Two failures, both in the prompt hook, as expected.",
            "I will fix the budget arithmetic and run them again.",
            "That passed; now the full suite, which takes about a minute.",
            "The suite is green, so I am moving on to the docs.",
            "Updating the spec row and the README table now.",
            "Lint flagged one import order in the test file, fixing it now.",
            "Everything is clean, I will commit and push the branch.",
        ]
        self.assertTrue(all(8 <= len(n.split()) <= 15 for n in notes))
        final = TR + " " + MIXED_TR + " " + TR
        self.assertIs(replylang.drifted(final, "tr"), False)
        self.assertIs(replylang.drifted(final, "tr", notes), True)

    def test_a_turkish_turn_with_one_short_english_line_passes(self) -> None:
        notes = (TR_NOTES[0], "Let me check the logs now.", *TR_NOTES[1:])
        self.assertIs(replylang.drifted(TR_FINAL, "tr", notes), False)

    def test_the_reply_is_not_counted_twice(self) -> None:
        self.assertEqual(replylang.turn_blocks(EN, [EN]), [EN])

    def test_a_fence_left_open_in_one_block_ends_with_it(self) -> None:
        opened = "Çıktı:\n```\nsome log"
        self.assertIs(replylang.drifted(TR_FINAL, "tr", (opened, *EN_NOTES)), True)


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

    def transcript(self, *entries: dict[str, Any]) -> str:
        path = os.path.join(self.sb.root, "transcript.jsonl")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines(*entries)) + "\n")
        return path

    def test_short_english_interim_notes_with_a_turkish_final_reply_are_flagged(self) -> None:
        path = self.transcript(user("şunu düzelt"), *(said(n) for n in EN_NOTES), said(TR_FINAL))
        self.stop(TR_FINAL, transcript_path=path)
        [drift] = self.events("lang_drift")
        self.assertEqual(set(drift), {"ev", "want", "t"})
        with open(os.path.join(self.sb.state, "ledgers", SID + ".jsonl"), encoding="utf-8") as f:
            self.assertNotIn("loader", f.read())

    def test_a_turkish_turn_with_one_english_line_is_not_flagged(self) -> None:
        notes = (TR_NOTES[0], "Let me check the logs now.", *TR_NOTES[1:])
        path = self.transcript(user("şunu düzelt"), *(said(n) for n in notes))
        self.stop(TR_FINAL, transcript_path=path)
        self.assertEqual(self.events("lang_drift"), [])

    def test_without_a_transcript_only_the_reply_counts(self) -> None:
        missing = os.path.join(self.sb.root, "missing.jsonl")
        self.stop(TR_FINAL, transcript_path=missing)
        self.assertEqual(self.events("lang_drift"), [])
        self.stop(EN, transcript_path=missing)
        self.assertEqual(len(self.events("lang_drift")), 1)
        self.assertEqual(self.errors(), "")

    def test_a_later_stop_never_judges_the_earlier_turn_again(self) -> None:
        entries = [user("şunu düzelt"), *(said(n) for n in EN_NOTES), said(TR_FINAL)]
        path = self.transcript(*entries)
        self.stop(TR_FINAL, transcript_path=path)
        self.assertEqual(len(self.events("lang_drift")), 1)
        reply = "Alt ajan raporunu okudum; " + TR
        path = self.transcript(*entries, user("Subagent finished: report follows"), said(reply))
        self.stop(reply, transcript_path=path)
        self.assertEqual(len(self.events("lang_drift")), 1)
        self.assertEqual(len(self.events("lang_ok")), 1)

    def test_a_tail_without_a_typed_prompt_falls_back_to_the_reply(self) -> None:
        path = self.transcript(*(said(n) for n in EN_NOTES))
        self.stop(TR_FINAL, transcript_path=path)
        self.assertEqual(self.events("lang_drift"), [])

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


class Tail(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="juno-tail-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, name: str, text: str) -> str:
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def test_a_cut_first_line_is_dropped(self) -> None:
        path = self.write("t.jsonl", "\n".join(lines(said("a" * 100), said("b"))) + "\n")
        got = transcripttail.tail_lines(path, len(lines(said("b"))[0]) + 10)
        self.assertEqual(got, lines(said("b")))

    def test_bad_paths_give_none(self) -> None:
        for path in (
            None,
            "relative.jsonl",
            os.path.join(self.dir, "x.txt"),
            self.dir + "/n.jsonl",
        ):
            self.assertIsNone(transcripttail.tail_lines(path))

    def big_transcript(self) -> str:
        """8 MB: one typed prompt at the head, then tool output and English notes."""
        filler = lines(tool_result("x" * 2000), said(EN_NOTES[0]))
        body = lines(user("şunu düzelt")) + filler * 3900
        return self.write("big.jsonl", "\n".join(body) + "\n")

    def test_the_tail_never_reaches_the_head_of_a_big_transcript(self) -> None:
        path = self.big_transcript()
        self.assertGreater(os.path.getsize(path), 8_000_000)
        tail = transcripttail.tail_lines(path)
        assert tail is not None
        self.assertLessEqual(sum(len(x) + 1 for x in tail), transcripttail.TAIL_BYTES)
        self.assertIsNone(replylang.turn_texts(tail))

    @timing
    def test_reading_the_turn_of_a_big_transcript_is_fast(self) -> None:
        """Both the usual turn and the worst case (no prompt in the tail, all of it parsed)."""
        worst = self.big_transcript()
        usual = shutil.copy(worst, os.path.join(self.dir, "usual.jsonl"))
        tail = lines(user("şunu düzelt"), *(said(n) for n in EN_NOTES))
        with open(usual, "a", encoding="utf-8") as handle:
            handle.write("\n".join(tail) + "\n")
        seg = mock.Mock(transcript=None)
        self.assertEqual(stop_handler.turn_before({"transcript_path": usual}, seg), list(EN_NOTES))
        for path in (usual, worst):
            samples = []
            for _ in range(9):
                started = time.thread_time()
                stop_handler.turn_before({"transcript_path": path}, seg)
                samples.append((time.thread_time() - started) * 1000)
            self.assertLess(statistics.median(samples), slack(5.0), path)


class Speed(unittest.TestCase):
    @timing
    def test_a_full_turkish_turn_of_many_blocks_stays_fast(self) -> None:
        """The worst case: nothing is wrong, so every block up to TURN_LIMIT is read."""
        notes = [TR_NOTES[0]] * 300
        self.assertIs(replylang.drifted(TR, "tr", notes), False)
        batches = []
        for _ in range(9):
            started = time.thread_time()
            for _ in range(10):
                replylang.drifted(TR, "tr", notes)
            batches.append((time.thread_time() - started) * 1000 / 10)
        self.assertLess(statistics.median(batches), slack(5.0))

    @timing
    def test_a_4000_char_reply_stays_fast(self) -> None:
        """About 0.3 ms CPU on an idle machine; the bounds leave room for a loaded one."""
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
            self.assertLess(statistics.median(batches), slack(2.0))


if __name__ == "__main__":
    unittest.main()
