"""The session start greeting: a pool the card run fills, one line per interactive start."""

import json
import os
import unittest
from typing import Any

from juno import config
from juno.adapters import greetingio, status
from juno.adapters.learnkinds import greetings
from juno.adapters.learnkinds.base import Ctx
from juno.core import greeting
from juno.core.ledger import Segment
from juno.handlers import session_start
from tests.support.hooks import HookCase

NOW = 1_796_773_000.0


class Core(unittest.TestCase):
    def test_clean_keeps_one_plain_line(self) -> None:
        self.assertEqual(greeting.clean("  selam\tdostum  😄 "), "selam dostum 😄")
        for bad in ("a\nb", "```x```", "see https://x.io", "<b>hi</b> there", "x", "y" * 200, 3):
            self.assertEqual(greeting.clean(bad), "", bad)
        self.assertEqual(greeting.clean("hi\x1b[31m there"), "hi [31m there")

    def test_dose_and_lang(self) -> None:
        self.assertEqual(greeting.dose_of("juno:juno-playful"), "playful")
        self.assertEqual(greeting.dose_of("juno-calm"), "calm")
        self.assertEqual(greeting.dose_of("Explanatory"), "")
        self.assertEqual(greeting.lang_of("multi", "tr_TR.UTF-8"), "tr")
        self.assertEqual(greeting.lang_of("multi", "en_US.UTF-8"), "en")
        self.assertEqual(greeting.lang_of("tr", ""), "tr")

    def test_pool_lines_come_first_and_never_twice(self) -> None:
        pool: list[dict[str, Any]] = [{"text": f"line number {i}", "t": NOW} for i in range(3)]
        shown: list[str] = []
        seen = []
        for _ in range(6):
            line, pool, shown = greeting.pick(pool, shown, NOW, "tr", "playful")
            seen.append(line)
        self.assertEqual(seen[:3], ["line number 0", "line number 1", "line number 2"])
        self.assertEqual(len(set(seen)), 6)  # templates after the pool, still no repeat

    def test_old_pool_lines_fall_back_to_templates(self) -> None:
        old = [{"text": "the dashboard is done", "t": NOW - 4 * 86400}]
        line, _, _ = greeting.pick(old, [], NOW, "en", "calm")
        self.assertNotEqual(line, "the dashboard is done")
        self.assertNotIn("😄", line)

    def test_calm_templates_have_no_emoji(self) -> None:
        for (_, plain), bands in greeting.TEMPLATES.items():
            for lines in bands.values():
                for line in lines:
                    self.assertTrue(greeting.clean(line), line)
                    if plain:
                        self.assertTrue(line.isascii() or all(ord(c) < 0x2000 for c in line), line)


class Hook(HookCase):
    TICKETS = False

    def cfg(self) -> config.Config:
        return config.load(dict(self.env))

    def style(self, name: str) -> None:
        path = os.path.join(self.cfg().claude_dir, "settings.json")
        data: dict[str, Any] = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        data["outputStyle"] = name
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)

    def start(self, source: str = "startup", sid: str = "") -> dict[str, Any]:
        fields: dict[str, Any] = {"source": source}
        if sid:
            fields["session_id"] = sid
        return self.hook("session_start", self.payload("SessionStart", **fields)) or {}

    def test_three_starts_in_a_row_show_three_lines(self) -> None:
        self.style("juno:juno-playful")
        greetingio.add(self.cfg(), ["first card line", "second card line"], "seg-1")
        lines = [self.start(sid=f"{i}" * 8 + "-x").get("systemMessage") for i in range(1, 4)]
        self.assertEqual(lines[:2], ["first card line", "second card line"])
        self.assertTrue(lines[2])
        self.assertEqual(len(set(lines)), 3)
        out = self.start()
        self.assertIn(session_start.GREETED + out["systemMessage"], self.context(out))

    def test_only_a_fresh_start_with_a_juno_style_greets(self) -> None:
        self.assertNotIn("systemMessage", self.start())  # no Juno output style
        self.style("juno:juno-normal")
        for source in ("resume", "compact", "clear"):
            self.assertNotIn("systemMessage", self.start(source))
        self.assertTrue(self.start().get("systemMessage"))
        self.set_config("[greeting]\nshow = false\n")
        self.assertNotIn("systemMessage", self.start())

    def test_with_the_band_the_greeting_goes_to_the_status_record(self) -> None:
        self.style("juno:juno-playful")
        path = os.path.join(self.cfg().claude_dir, "settings.json")
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        data["enabledPlugins"] = {"juno-ui@juno-local": True}
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        greetingio.add(self.cfg(), ["band line for you"], "seg-1")
        out = self.start()
        self.assertNotIn("systemMessage", out)
        record = status.read_status(self.cfg().state, self.payload("SessionStart")["session_id"])
        self.assertEqual(record.get("greeting"), "band line for you")
        self.hook("user_prompt_submit", self.payload("UserPromptSubmit", prompt="hello there"))
        record = status.read_status(self.cfg().state, self.payload("SessionStart")["session_id"])
        self.assertNotIn("greeting", record)

    def test_headless_runs_take_nothing(self) -> None:
        self.style("juno:juno-playful")
        greetingio.add(self.cfg(), ["kept for the user"], "seg-1")
        out = self.hook(
            "session_start", self.payload("SessionStart", source="startup"),
            env={"JUNO_TEST_INTERACTIVE": "", "CLAUDE_CODE_SESSION_ATTENDED": "0"},
        )  # fmt: skip
        self.assertIsNone(out)
        self.assertEqual(greetingio.load(self.cfg())["pool"][0]["text"], "kept for the user")

    def test_card_run_lines_are_cleaned_and_scanned(self) -> None:
        self.style("juno:juno-playful")
        cfg = self.cfg()
        ctx = Ctx(cfg, Segment(sid="abcdef12-x"), now=NOW)
        sections: dict[str, str] = {}
        data = {"greetings": ["selam, kahve hazır mı? ☕", "mail me at a.b@example.com", "a\nb"]}
        greetings.apply(ctx, data, sections)
        self.assertEqual(sections["greetings"], "ok")
        self.assertEqual(
            [r["text"] for r in greetingio.load(cfg)["pool"]], ["selam, kahve hazır mı? ☕"]
        )
        self.assertIn("greetings", " ".join(greetings.instructions(ctx)))
        self.style("Explanatory")
        self.assertEqual(greetings.instructions(ctx), [])

    def test_state_file_is_private(self) -> None:
        greetingio.add(self.cfg(), ["hello there"], "seg-1")
        self.assertEqual(os.stat(greetingio.path(self.cfg())).st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
