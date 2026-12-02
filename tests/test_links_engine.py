from tests.test_links import LinkCase

PROFILE = (
    "---\nrepo: ash\n---\n## Purpose\nPayments.\n\n"
    "Links: [[notes/runbook]] (the payment runbook), [[ideas/retry]] (retry plan)\n"
)
ENGINE = "- fact\n\nLinks: [[projects/ash]] (repo profile)\n"
REASONED = "# Refund rules\n\nLinks: [[projects/ash]] (refund rules for this repo)\n"


class EngineBacklinks(LinkCase):
    def seed(self) -> None:
        self.write("projects/ash.md", PROFILE)
        self.write("notes/runbook.md", "# Runbook\n")
        self.write("ideas/retry.md", "---\nstatus: planned\n---\n## Idea\nRetry refunds.\n")
        self.write("notes/refunds.md", REASONED)
        for i in range(6):
            self.write(f"knowledge/k{i}.md", f"---\ntitle: Fact {i}\n---\n{ENGINE}")
        self.retired()
        self.switch(True)

    def test_engine_backlinks_do_not_crowd_out_reasoned_links(self) -> None:
        self.seed()
        block = self.linked(self.pack("repo", "ash"))
        for kept in ("notes/runbook.md", "ideas/retry.md", "notes/refunds.md"):
            self.assertIn(kept, block)
        self.assertEqual(len(block.splitlines()), 5)
        self.assertEqual(block.count("knowledge/"), 2)

    def test_engine_backlinks_still_fill_a_block_with_room(self) -> None:
        self.seed()
        for rel in ("notes/runbook", "notes/refunds", "ideas/retry"):
            self.write(f"{rel}.md", "# x\n")
        self.write("projects/ash.md", "---\nrepo: ash\n---\n## Purpose\nPayments.\n")
        block = self.linked(self.pack("repo", "ash"))
        self.assertEqual(block.count("knowledge/"), 5)

    def test_a_reasoned_link_beats_an_engine_one_in_the_same_file(self) -> None:
        self.seed()
        self.write(
            "knowledge/k5.md",
            "---\ntitle: Fact 5\n---\nLinks: [[projects/ash]] (repo profile), "
            "[[projects/ash]] (why this fact matters here)\n",
        )
        self.assertIn("knowledge/k5.md", self.linked(self.pack("repo", "ash")))
