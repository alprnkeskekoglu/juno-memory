"""Session start budget (1.0.26): a deferred repo pack, the short core.md, schema 10 to 11.

Real `claude -p` sessions: SessionStart and the prompt's UserPromptSubmit run in one process, so
a pack deferred at start must arrive with that prompt. The short core.md names the verbs with
their key flags and points to protocol/ for the rest; the model must still write a knowledge
line and a mid-session card from it.
"""

import os

from juno.core import migrate
from tests.e2e import harness
from tests.e2e.test_phase2_cards import CardE2E
from tests.e2e.test_phase2_hooks import RULE, Case
from tests.support import REPO, e2e


def fixture(name: str) -> str:
    with open(os.path.join(REPO, "tests", "fixtures", name), encoding="utf-8") as handle:
        return handle.read()


def crowd_rules(case: Case) -> None:
    """Global rules long enough that the repo pack cannot fit beside them at SessionStart."""
    text = "".join(
        RULE.format(f"Rule {n}: keep answers plain and never pad a reply with filler " * 3)
        for n in range(24)
    )
    case.write("rules/global.md", text)


@e2e
class DeferredPackArrivesWithThePrompt(Case):
    def test_a_pack_with_no_room_at_start_comes_with_the_first_prompt(self) -> None:
        repo = self.repo()
        gotcha = self.token("DEFER")
        crowd_rules(self)
        filler = "".join(
            f"- Step {n}: the alpha build needs the cache warmed before the integration suite\n"
            for n in range(30)
        )
        self.write("projects/alpha.md", f"# alpha\n\n## Gotchas\n{filler}- marker {gotcha}\n")
        run = self.go(
            "Your Juno context has a marker for the repo alpha that starts with JUNO-DEFER. "
            "Reply with that marker only.",
            cwd=repo,
        )
        start = self.contexts(run, "SessionStart")[0]
        self.assertNotIn(gotcha, start)
        self.assertIn("Its full pack follows with the next prompt.", start)
        prompt = [c for c in self.contexts(run, "UserPromptSubmit") if gotcha in c]
        self.assertEqual(len(prompt), 1, run.raw[:2000])
        self.assertIn("=== Juno pack: repo alpha ===", prompt[0])
        self.assertIn(gotcha, run.result)
        modes = [(e["key"], e["mode"]) for e in self.ledger() if e["ev"] == "pack"]
        self.assertEqual(modes, [("repo:alpha", "pointer"), ("repo:alpha", "full")])


@e2e
class ShortCoreKnowledgeVerb(Case):
    def test_the_model_writes_knowledge_from_the_short_core(self) -> None:
        # Letters only: a long digit run is an id to the privacy scan, which then refuses.
        token = self.token("PORT").translate(str.maketrans("0123456789", "ghijklmnop"))
        fact = f"the alpha health check answers on port 7311 with marker {token}"
        run = self.go(
            f"Save this as Juno knowledge under the topic e2e-facts: {fact}. Use my words in this "
            "message as the evidence. Then reply with the single word: saved",
            cwd=self.work,
            allow=["Bash", "Read"],
        )
        path = os.path.join(self.sb.vault, "knowledge", "e2e-facts.md")
        self.assertTrue(os.path.exists(path), run.raw[-3000:])
        with open(path, encoding="utf-8") as handle:
            self.assertIn(token, handle.read())


@e2e
class ShortCoreMidSessionCard(CardE2E):
    def test_the_model_writes_a_card_from_the_protocol_file(self) -> None:
        repo = self.repo()
        run = self.go(
            f"Read {repo}/notes.txt. Then write a Juno handoff card for this session now, with "
            "the label e2e-card and Learned none: done is 'read the alpha notes', next is "
            "'nothing left'. Then reply with the single word: done",
            cwd=repo,
            allow=["Bash", "Read"],
        )
        cards = [c for c in self.cards("alpha") if c.get("label") == "e2e-card"]
        self.assertEqual(len(cards), 1, run.raw[-3000:])
        self.assertTrue(cards[0]["valid"], cards[0])
        self.assertFalse(cards[0]["auto"], cards[0])


@e2e
class MigrateTenToEleven(CardE2E):
    def test_schema_ten_vault_migrates_and_the_card_run_still_writes_a_card(self) -> None:
        self.write("core.md", fixture("core_schema10.md"))
        self.write("protocol/handoffs.md", fixture("handoffs_schema10.md"))
        toml = os.path.join(self.sb.vault, "juno-brain.toml")
        with open(toml, encoding="utf-8") as handle:
            text = handle.read()
        with open(toml, "w", encoding="utf-8") as handle:
            handle.write(migrate.write_schema(text, 10))
        done = harness.shim(self.sb, "migrate")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("schema 10 -> 11", done.stdout)
        core = self.read_vault("core.md")
        self.assertIn(migrate.SLIM_WRITING, core)
        self.assertIn(migrate.SLIM_CARDS, core)
        self.assertIn("- Format:", self.read_vault("protocol/handoffs.md"))
        repo = self.repo()
        self.go(
            f"Use the Write tool to write the text hello into {repo}/out.txt, then reply with the "
            "single word: done",
            cwd=repo,
        )
        (row,) = self.wait_runs(1)
        self.assertEqual((row["status"], row["error"]), ("ok", None), row)
        (card,) = self.cards("alpha")
        self.assert_card(card, self.session_id())


@e2e
class SelfBlockGrowsIntoSpareRoom(Case):
    def test_a_line_past_the_usual_twelve_reaches_the_model(self) -> None:
        marker = self.token("SELF")
        quote = "I would rather keep the review comments short and concrete"
        rows = []
        for day in range(20, 0, -1):
            text = f"Prefers short review comments, point {day}"
            if day == 5:  # sixteenth newest: past the usual 12 lines
                text += f" and marker {marker}"
            rows.append(f'- {text} · 2026-11-{day:02d} · src: user abcd1234 · "{quote}"\n')
        self.write("self/values.md", "# Values\n\n" + "".join(rows))
        with open(self.sb.config, "a", encoding="utf-8") as handle:
            handle.write("\n[self]\ninject = true\n")
        run = self.go(
            "Your Juno context has a working-style line with a marker that starts with JUNO-SELF. "
            "Reply with that marker only."
        )
        start = self.contexts(run, "SessionStart")[0]
        self.assertIn(marker, start)
        self.assertIn(marker, run.result)
