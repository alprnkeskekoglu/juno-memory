"""Vault review fixes (1.0.28): a card's link to a shared name lands as an exact path.

A real `claude -p` session writes a mid-session card whose Links line names the repo the way
protocol/handoffs.md shows it (`[[<repo>]] (why)`). The repo's profile and its handoff file share
that name, so the card must hold `[[projects/<repo>|<repo>]]`.
"""

from tests.e2e.test_phase2_cards import CardE2E
from tests.support import e2e


@e2e
class CardLinkToASharedName(CardE2E):
    def test_the_repo_link_on_a_card_is_written_as_its_profile_path(self) -> None:
        repo = self.repo()
        self.write("projects/alpha.md", "# alpha\n\n## Purpose\nThe alpha service.\n")
        self.write("handoffs/alpha.md", "# Handoffs · alpha\n")
        run = self.go(
            f"Read {repo}/notes.txt. Then write a Juno handoff card for this session now with the "
            'label e2e-link, Learned none, --links "[[alpha]] (the repo profile this work is on)", '
            "done 'read the alpha notes' and next 'nothing left'. Then reply with the word: done",
            cwd=repo,
            allow=["Bash", "Read"],
        )
        text = self.read_vault("handoffs/alpha.md")
        self.assertIn("e2e-link", text, run.raw[-3000:])
        self.assertIn("[[projects/alpha|alpha]] (the repo profile", text)
        self.assertNotIn("[[alpha]]", text)
