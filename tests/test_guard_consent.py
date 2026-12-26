"""What accepts a guard or a script (#128, #133): the offered option, or a typed message with a word
that accepts, the thing's name and nothing else, as long as it is the user's latest word. Everything
else is a no."""

import math
import unittest

from juno.core import guardconsent
from juno.core.guardconsent import Said
from juno.core.ledger import Segment
from tests.support.guardcase import TEXT

G, R = "1234abcd", "r123456"
YES = (
    f"accept pitfall-{G}", f"I accept {G}", f"please approve {G}", f"confirm {R}, thanks",
    f"ok, accept {R} now", f"yes, activate {G}", f"go ahead and enable {G}", f"{R}: accept (please)",
    f"{R} · Accept the guard", f"pitfall-{G} · Accept the guard (Recommended)",
    f"turn {G} on", f"turn on the guard {G}", f"{G} is fine, turn it on", f"looks good, enable {G}",
    f"please enable pitfall-{G}.", f"**{R}** · Accept ✅", f"accept {G}\nthank you",
    f"{G} kabul", f"{G} aktif et", f"{G}'yi kabul ediyorum", f"tamam, {R} için onay",
    f"Guard'ı kabul et {G}", f"{G} guardını kabul ediyorum", f"{G} numaralı guard'ı onaylıyorum",
    f"pitfall-{G} guard'ını etkinleştir", f"{G} uygundur, aktifleştirelim lütfen",
    f"{R} · Kabul et (Önerilen)", f"{G} onayladım, çok teşekkürler",
    f"KABUL EDİYORUM {G}", f"ACCEPT {G}",
    f"accept r999999, {R}", f"accept r999999 and {R}", f"{R} ve r999999 kabul",
)  # fmt: skip
NO = (
    # questions
    f"should I accept {G}?", f"what is pitfall-{G}?", f"what does pitfall-{G} do", f"{G}?",
    f"is {G} good enough to accept?", f"accept {G}?", f"{G} ne yapıyor", f"{G} kabul edilmeli mi?",
    f"{G} kabul edeyim mi sence", f"why did pitfall-{G} stop me? do not enable it",
    f"{G} aktif mi", f"I wonder whether to accept {G}",
    # not now, or left as it is
    f"{R} · Keep as candidate", f"{R} · Not now", f"{R} · Later", f"{R} · Leave it", f"Skip {R}",
    f"{R} · Şimdi değil", f"{R} · Sonra", f"{G} beklesin", f"{G} kalsın aday olarak",
    f"leave {R} as a candidate", f"hold off on {G}", f"wait with {G}", f"{G}'e sonra bakalım",
    f"No, keep pitfall-{G} off", f"hayır, pitfall-{G} kalsın",
    # no
    f"no\npitfall-{G}", f"pitfall-{G}: no", f"{R} · no", f"Don’t accept {R}", f"{R} 👎", f"{R} · ❌",
    f"I would rather not have {G}", f"don't touch {G}", f"reject {R}", f"{R} · Reddet",
    f"{G} aktif olmasın", f"{G} devreye girmesin", f"{G} açılmasın", f"{G} gerek yok",
    f"{G} kabul etmiyorum", f"pitfall-{G} kapat", f"pitfall-{G} için onay istemiyorum",
    f"accept {G}. Actually, no", f"accept {G}, but only when it has no false alarms",
    # something else is wanted
    f"delete pitfall {G}, it is wrong", f"pitfall-{G}'i sil", f"{G} yanlış, düzelt", f"undo {G}",
    f"juno guard off pitfall-{G}", f"juno guard replay pitfall-{G} --samples", f"show me {G} first",
    f"change {G} to match --exclude too", f"{G} too risky", f"I'm not sure about {G}",
    f"{G} hakkında emin değilim", f"accept {G} only if it has no false alarms",
    # about another one
    f"reject {R} and accept r999999", f"accept r999999, not {R}", f"reject r999999, {R}",
    f"reject r999999, r888888 and {R}", f"accept {R}, r999999, on second thought neither",
    f"{R}, r999999 reddet",
    f"yes to r999999, {R}", f"reject r999999, accept {R}", f"accept r999999, {R} looks good",
    f"accept r999999. {R}", f"{R} kabul, r999999 değil", f"accept everything except {G}",
    # nothing that accepts: the name alone, or the lesson told again
    G, f"pitfall-{G}", f"{R} · guard", f"yes, {G}", f"ok {G}", f"I want {G}", f"use {G}",
    f"{G} looks good", f"{G} olsun", f"evet {R}", f"{G} 👍", f"{G} aktif", f"turn {G}", f"go on {G}",
    f"{R} · {TEXT}", f"{R} · {TEXT[:24]}…", f"{R} · Quote globs", f"{G}, ask the user before",
    f"{G} :(", f"accept {G} :(", f"!{G}", f"accept !{G}", f"- [ ] {G}", f"- [ ] accept {G}",
    f"~~accept {G}~~", f"> accept {G}", f"accept {G}...", f"```\naccept {G}\n```",
    # a condition or an order
    f"accept {G} after the tests", f"accept {G} if it is quiet", f"first the tests, then accept {G}",
    f"accept {G} when I say so", f"accept {G} until Friday", f"ask me, then accept {G}",
    f"önce sor, sonra {G} kabul", f"{G} uygunsa kabul et", f"eğer hızlıysa {G} aktif et",
    f"testlerden sonra {G} kabul et", f"{G}'siz kabul et", f"accept 1{G}", f"accept x-{G}",
    "accept the guard", "yes please", "guard'ı kabul et",
)  # fmt: skip


def chosen(text: str, number: int = 0, asked: str = "") -> Said:
    return Said(text, 0.0, True, ("t", number), asked)


def typed(text: str, number: int = 0, asked: str = "") -> Said:
    """In the question's `Other` field, or as a note."""
    return Said(text, 0.0, False, ("t", number), asked)


def agreed(*texts: str | Said, thing: guardconsent.Thing, preset: str = "multi") -> bool:
    each = [Said(x) if isinstance(x, str) else x for x in texts]
    said = [one._replace(t=float(n)) for n, one in enumerate(each, 1)]
    return guardconsent.agreed(said, thing, preset) is not None


class Table(unittest.TestCase):
    THING = guardconsent.guard((G, R))

    def test_what_accepts(self) -> None:
        for text in YES:
            for preset in ("multi", "tr", "none"):
                self.assertTrue(agreed(text, thing=self.THING, preset=preset), text)

    def test_everything_else_is_a_no(self) -> None:
        for text in NO:
            for preset in ("multi", "tr", "none"):
                self.assertFalse(agreed(text, thing=self.THING, preset=preset), text)

    def test_only_the_offered_option_is_an_answer_that_accepts(self) -> None:
        for text in (
            f"{R} · Accept the guard", f"{G} · accept the guard (Recommended)",
            f"{G} · Guard'ı kabul et", f"{R} · Guard’ı kabul et (Önerilen)",
        ):  # fmt: skip
            self.assertTrue(agreed(chosen(text), thing=self.THING), text)
        for text in (
            f"accept {R}",
            f"{R} · Accept",
            "r999999 · Accept the guard",
            f"{R} · Not now",
        ):
            self.assertFalse(agreed(chosen(text), thing=self.THING), text)
        self.assertTrue(agreed(typed(f"accept {R}"), thing=self.THING))  # in the `Other` field

    def test_whatever_is_typed_next_ends_it(self) -> None:
        yes, option = f"accept {G}", chosen(f"{G} · Accept the guard")
        for later in (
            "stop, not yet", "hayır, vazgeçtim", "hang on a second", "scratch that", "boşver",
            "actually that is too risky", "bir dakika", "etkinleştirme", "run the tests", "thanks",
            f"{G} · Not now", f"what does {G} do?", f"not {G}, only r999999", "accept r999999",
        ):  # fmt: skip
            for first in (yes, option):
                self.assertFalse(agreed(first, later, thing=self.THING), later)
                self.assertTrue(agreed(first, later, yes, thing=self.THING), later)
                self.assertTrue(agreed(later, first, thing=self.THING), later)

    def test_an_answer_to_another_question_changes_nothing(self) -> None:
        about = "Yes\nNo, skip it\nPush too?"
        for one in (
            chosen("No, skip it", 1, about), typed("stop, not yet", 1, about),
            chosen("r999999 · Not now", 1, "r999999 · Accept the guard\nr999999 · Not now"),
        ):  # fmt: skip
            for yes in (f"accept {G}", chosen(f"{G} · Accept the guard")):
                self.assertTrue(agreed(yes, one, thing=self.THING), one)
                self.assertTrue(agreed("hm", one, yes, thing=self.THING), one)

    def test_an_answer_about_it_that_is_not_the_offered_one_ends_it(self) -> None:
        options = f"{G} · Accept the guard\nNot now\nGuard?"
        for one in (
            chosen("Not now", 1, options), typed("let me think", 1, options),
            chosen("Yes", 1, f"Yes\nNo\nKeep pitfall-{G}?"), typed(f"no, leave {G} alone", 1, "Push?"),
        ):  # fmt: skip
            for yes in (f"accept {G}", chosen(f"{G} · Accept the guard")):
                self.assertFalse(agreed(yes, one, thing=self.THING), one)

    def test_what_is_typed_beside_the_accepting_option(self) -> None:
        yes = chosen(f"{G} · Accept the guard")
        for note in ("thanks!", "teşekkürler", f"accept {G}", "ok, go ahead", "tamam"):
            self.assertTrue(agreed(yes, typed(note), thing=self.THING), note)
            self.assertTrue(agreed(typed(note), yes, thing=self.THING), note)
        for note in ("after you ran the tests", "testlerden sonra", "if it is quiet", "why?", ":("):
            self.assertFalse(agreed(yes, typed(note), thing=self.THING), note)
            self.assertFalse(agreed(typed(note), yes, thing=self.THING), note)
        other = chosen("r999999 · Not now")
        self.assertTrue(agreed(yes, other, thing=self.THING))
        self.assertFalse(agreed(yes, chosen(f"{G} · Not now"), thing=self.THING))

    def test_what_a_paste_was_left_out_of_accepts_nothing(self) -> None:
        for one in (Said(f"accept {G}", cut=True), typed(f"accept {G}")._replace(cut=True)):
            self.assertFalse(agreed(one, thing=self.THING))

    def test_older_words_do_not_count(self) -> None:
        for yes in (Said(f"accept {G}", 5.0), chosen(f"{G} · Accept the guard")._replace(t=5.0)):
            for since, found in ((4.9, True), (5.0, False), (6.0, False)):
                text = guardconsent.agreed([yes], self.THING, "multi", since)
                self.assertEqual(text is not None, found)

    def test_words_and_answers_stand_in_the_order_of_time(self) -> None:
        seg = Segment("s")
        for rec in (
            {"ev": "prompt", "pid": "a", "text": "one", "t": 1.0},
            {"ev": "ask", "tid": "t", "clean": True, "t": 1.5},
            {"ev": "asked", "tid": "t", "q": 1, "text": "A\nB?", "cut": True, "t": 1.6},
            {"ev": "answer", "tid": "t", "text": "two", "label": True, "t": 2.0},
            {"ev": "answer", "tid": "t", "k": 1, "q": 1, "text": "typed", "t": 2.5},
            {"ev": "answer", "tid": "t", "k": "x", "text": "broken", "t": 2.6},
            {"ev": "answer", "tid": "t", "k": None, "text": "broken", "t": 2.6},
            {"ev": "skill", "name": "compact", "by": "user", "t": 2.8},
            {"ev": "skill", "name": "page", "by": "model", "t": 2.9},
            {"ev": "prompt", "pid": "b", "text": "three", "cut": True, "t": 3.0},
        ):
            seg.apply(rec)
        want = [
            Said("one", 1.0), Said("two", 2.0, True, ("t", 0)),
            Said("typed", 2.5, False, ("t", 1), "A\nB?", True), Said("", 2.8), Said("three", 3.0, cut=True),
        ]  # fmt: skip
        self.assertEqual(guardconsent.in_order(seg), want)


class Script(unittest.TestCase):
    """The name of a procedure is a word of ordinary requests, so the word for a script counts."""

    def test_accepting_a_script(self) -> None:
        for slug, text in (
            ("roll-out", "roll-out · Accept the script"), ("page", "accept the script"),
            ("roll-out", "roll-out · betiği kabul ediyorum"), ("page", "page betiğini kabul ediyorum"),
            ("roll-out", "yes, accept the script for roll out"),
            ("page", "betiği kabul ediyorum, teşekkürler"), ("page", "approve the script, go ahead"),
            ("page", "the script is good, please accept it"), ("page", "scriptini onaylıyorum"),
            ("enable-logs", "enable the enable-logs script"),
        ):  # fmt: skip
            self.assertTrue(agreed(text, thing=guardconsent.script(slug)), text)

    def test_not_accepting_it(self) -> None:
        for slug, text in (
            ("deploy", "ok please deploy it now then"), ("page", "I want a script for that please"),
            ("release", "yes, please release it now for me"), ("page", "accept page"),
            ("page", "make the script"), ("page", "page kabul"), ("page", "yes please use the script"),
            ("make-release", "go ahead and make release now please"), ("page", "accept the scripts"),
            ("roll-out", "roll-out · Not now, show the script later"),
            ("roll-out", "roll-out · Şimdi değil, betik sonra"),
            ("roll-out", "should I accept the script for roll-out?"),
            ("roll-out", "roll-out betiği aktif olmasın lütfen"),
            ("page", "betiği kabul etmiyorum, adımlar kalsın"),
            ("page", "the script is far too long for my taste"),
            ("page", "accept the script of the deploy procedure"),
            ("page", "accept the page-now script"), ("page", "accept the script if the tests pass"),
        ):  # fmt: skip
            self.assertFalse(agreed(text, thing=guardconsent.script(slug)), text)

    def test_with_two_drafts_open_the_name_is_needed(self) -> None:
        thing = guardconsent.script("page", 1.0)
        self.assertFalse(agreed("accept the script", thing=thing))
        self.assertTrue(agreed("accept the page script", thing=thing))
        self.assertTrue(agreed("hello", "accept the script", thing=thing))  # said after it closed

    def test_the_offered_options(self) -> None:
        thing = guardconsent.script("page", math.inf)
        for text in ("page · Accept the script", "page · Betiği kabul et (Önerilen)"):
            self.assertTrue(agreed(chosen(text), thing=thing), text)
        for text in ("page · Accept", "deploy · Accept the script", "Yes"):
            self.assertFalse(agreed(chosen(text), thing=thing), text)

    def test_which_question_is_about_it(self) -> None:
        thing, yes = guardconsent.script("page"), "accept the page script"
        for one, stays in (
            (chosen("No", 1, "Yes\nNo\nOpen the page now?"), True),
            (chosen("No", 1, "Yes\nNo\nAccept the script?"), False),
            (chosen("Not now", 1, "page · Accept the script\nNot now\nStore it?"), False),
            (chosen("deploy · Not now", 1, "deploy · Accept the script\nIts script?"), True),
            (typed("then run the script", 1, "Yes\nNo\nPush too?"), True),
        ):  # fmt: skip
            self.assertEqual(agreed(yes, one, thing=thing), stays, one)


if __name__ == "__main__":
    unittest.main()
