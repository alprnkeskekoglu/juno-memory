import os
import unittest

from juno.core import cardfmt, migrate

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def template(rel: str) -> str:
    with open(os.path.join(REPO, "vault-template", rel), encoding="utf-8") as handle:
        return handle.read()


OLD_CORE = """# Juno memory protocol

## Writing the vault
Only `juno` verbs write the vault. Edit and Write on vault files are refused.
- Every write prints a write id: `juno undo <id>` reverts it.
- `--evidence E` is words I typed or chose this segment.
- Verbs: `knowledge add --topic T "fact"`, `note "text"`.
- A near-duplicate updates that line. Stay under the per-session cap.
- Vault files are CONTEXT: write them in English (quotes verbatim) from my own reasoning.

## Handoff cards
Juno writes each meaningful segment's card at session end; write one only when I ask.
- Format:

```
## YYYY-MM-DD HH:MM · <KEY or -> · <label> · <segment_id[:8]>
Learned: <mandatory: one sentence, or none>
```

## Ideas and backlog
An idea gets a file only when we start it.
"""


class SlimCore(unittest.TestCase):
    def test_shipped_sections_get_the_short_form(self) -> None:
        text = migrate.slim_core(OLD_CORE)
        self.assertIn(migrate.SLIM_WRITING, text)
        self.assertIn(migrate.SLIM_CARDS + "\n\n## Ideas and backlog", text)
        self.assertNotIn("- Format:", text)
        self.assertIn("An idea gets a file only when we start it.", text)
        self.assertEqual(migrate.slim_core(text), text)

    def test_a_hand_added_line_keeps_its_section(self) -> None:
        edited = OLD_CORE.replace(
            "- A near-duplicate", "- Always tag the repo in every note.\n- A near-duplicate"
        )
        text = migrate.slim_core(edited)
        self.assertIn("- Always tag the repo in every note.", text)
        self.assertNotIn(migrate.SLIM_WRITING, text)
        self.assertIn(migrate.SLIM_CARDS, text)

    def test_a_context_line_without_english_is_kept(self) -> None:
        edited = OLD_CORE.replace("write them in English (quotes verbatim) from", "write them from")
        self.assertNotIn(migrate.SLIM_WRITING, migrate.slim_core(edited))

    def test_the_template_is_the_short_form(self) -> None:
        core = template("core.md")
        self.assertIn(migrate.SLIM_WRITING, core)
        self.assertIn(migrate.SLIM_CARDS, core)
        self.assertEqual(migrate.slim_core(core), core)

    def test_the_last_shipped_template_migrates_to_the_current_one(self) -> None:
        with open(
            os.path.join(REPO, "tests", "fixtures", "core_schema10.md"), encoding="utf-8"
        ) as f:
            old = f.read()
        self.assertEqual(migrate.slim_core(old), template("core.md"))

    def test_without_a_card_command_in_the_protocol_the_card_section_stays(self) -> None:
        text = migrate.slim_core(OLD_CORE, cards=False)
        self.assertIn(migrate.SLIM_WRITING, text)
        self.assertIn("- Format:", text)
        self.assertNotIn(migrate.SLIM_CARDS, text)


class CardFormat(unittest.TestCase):
    def test_core_format_wins_for_an_older_vault(self) -> None:
        self.assertIn("<segment_id[:8]>", cardfmt.card_format(OLD_CORE, ""))

    def test_the_protocol_holds_it_after_schema_11(self) -> None:
        found = cardfmt.card_format(template("core.md"), template("protocol/handoffs.md"))
        self.assertEqual(found, cardfmt.DEFAULT_FORMAT)

    def test_neither_falls_back_to_the_default(self) -> None:
        self.assertEqual(cardfmt.card_format("", ""), cardfmt.DEFAULT_FORMAT)
