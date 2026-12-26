"""#133: text beside the steps, or a step that speaks of others, keeps steps out of a script."""

import unittest

from juno.core import procscript, stepref

LAST = ["Size: `wc -c a`", "Sum: `shasum a`", "Lines: `wc -l a`"]


def spans(steps: list[str]) -> list[tuple[int, int]]:
    return [(w.first, w.last) for w in procscript.windows(steps)]


def listed(steps: list[str]) -> str:
    return "\n".join(f"{n}. {step}" for n, step in enumerate(steps, 1))


class Beside(unittest.TestCase):
    """Text of the steps section that belongs to no step."""

    def of(self, inner: str, head: str = "## Steps\n\n") -> stepref.Steps:
        return stepref.steps_of(f"{head}{inner}\n\n## Pitfalls\n- x\n" if head else inner + "\n")

    def test_the_plain_list_has_a_script(self) -> None:
        for head in ("## Steps\n\n", ""):
            steps = self.of(listed(LAST), head)
            self.assertEqual((steps.why, spans(steps)), ("", [(1, 3)]))
        self.assertEqual(spans(self.of("# Publish the page\n\n" + listed(LAST), "")), [(1, 3)])

    def test_text_that_belongs_to_no_step_means_there_is_none(self) -> None:
        plain, said = listed(LAST), "Only on a Friday, else stop."
        for more in (
            f"{said}\n\n{plain}", f"{said}\n{plain}", f"  {said}\n{plain}", f"{plain}\n\n{said}",
            f"{plain}\n\n- {said}", f"{plain}\n- {said}", f"{plain}\n### {said}", f"{plain}\n<!-- x -->",
            f"{plain}\n> {said}", f"{plain}\n4) {said}", f"{plain}\n```\nx\n```", f"# {said}\n{plain}",
            plain.replace("\n2.", f"\n\n{said}\n\n2."), plain.replace("\n2.", "\n### Later\n2."),
        ):  # fmt: skip
            for head in ("## Steps\n\n", "\n") if not more.startswith("# ") else ("## Steps\n\n",):
                steps = self.of(more, head)
                self.assertEqual(len(steps), 3, more)
                self.assertIn("belongs to no step", steps.why, more)
                self.assertEqual(procscript.windows(steps), [], more)

    def test_a_line_that_belongs_to_a_step_keeps_only_that_one_out(self) -> None:
        for more in ("\nthen look at it", "\n   Look at it", "\n\n   - a note"):
            steps = self.of(listed([*LAST, "Read it" + more]))
            self.assertEqual((steps.why, spans(steps)), ("", [(1, 3)]), more)

    def test_the_line_of_links_says_nothing_about_the_steps(self) -> None:
        links = "\n\nLinks: [[page]] (where it is shown), [[tool]]"
        self.assertEqual(spans(self.of(listed(LAST) + links)), [(1, 3)])
        for more in (links + " and stop", links + ", [[x]] (skip step 2)", "\n\nSee [[page]]"):
            self.assertEqual(spans(self.of(listed(LAST) + more)), [], more)


class Speaks(unittest.TestCase):
    """A step before or after the others that says something about them."""

    def test_a_number_ends_every_script_with_that_step(self) -> None:
        for text in (
            "Skip step 4 when it has no images", "Skip steps 3-5", "do step 5 only when asked",
            "Skip steps 1, 3 and 4", "leave out steps 2 to 3", "Skip step #4", "STEP 4 waits",
            "ad\u0131m 4 gerekmez", "4. ad\u0131m\u0131 atla", "3-5. ad\u0131mlar\u0131 atla", "4 numaral\u0131 ad\u0131m bekler",
            "3 ve 4. ad\u0131mlar\u0131 atla", "ADIM 3'\u00fc atla", "4'\u00fcnc\u00fc ad\u0131m gerekmez",
        ):  # fmt: skip
            self.assertEqual(spans(["Open it", text, *LAST]), [], text)

    def test_a_number_elsewhere_ends_nothing(self) -> None:
        for text in ("Skip step 2 when it has no images", "ad\u0131m 2 gerekmez", "Wait 4 minutes"):
            self.assertEqual(spans([text, "Open it", *LAST]), [(3, 5)], text)
        self.assertEqual(spans(["Skip step 3", "x", *LAST, "Look"]), [])
        self.assertEqual(spans(["Skip step 3", "x", *LAST, "Files: `wc a`"]), [(4, 6)])

    def test_the_next_the_rest_and_the_others(self) -> None:
        for text in (
            "Do the next one only when asked", "Skip the following on a Friday", "Skip the rest",
            "Leave the remaining checks out", "All below is optional", "Skip the next two steps",
            "sonrakileri atla", "sonraki ad\u0131m\u0131 atla", "kalanlar\u0131 atla", "geri kalan\u0131 atla",
            "a\u015fa\u011f\u0131dakiler yaln\u0131z onayla", "gerisini atla",
        ):  # fmt: skip
            self.assertEqual(spans([text, *LAST]), [], text)
        for text in ("Do the next one only when asked", "gerisini atla"):
            self.assertEqual(spans([*LAST, text]), [(1, 3)], text)  # those stand before it
        for text in (
            "Skip the others when it is late", "Repeat the other steps", "Skip every step",
            "Undo the last step", "Skip the fourth step", "di\u011ferlerini atla", "\u00f6nceki ad\u0131m\u0131 tekrarla",
            "Do step four later", "her ad\u0131mda sor",
        ):  # fmt: skip
            self.assertEqual(spans([text, *LAST]), [], text)
            self.assertEqual(spans([*LAST, text]), [], text)

    def test_words_of_ordinary_steps(self) -> None:
        for text in (
            "Next, open the page", "Open the other file", "Run `make step`", "Stepwise, open it",
            "Edit `page.html` and ask for a look", "Push it: `git push origin main`",
            "Sayfay\u0131 a\u00e7 ve sonra bekle", "Bump the version to 4.2",
        ):  # fmt: skip
            self.assertEqual(spans([text, *LAST]), [(2, 4)], text)

    def test_the_reason_is_named(self) -> None:
        found = stepref.reasons(["Skip step 3", "Skip the rest", *LAST])
        self.assertEqual(found[1], "it speaks of step 3")
        self.assertEqual(found[2], "it speaks of other steps, which may be steps 3, 4, 5")


if __name__ == "__main__":
    unittest.main()
