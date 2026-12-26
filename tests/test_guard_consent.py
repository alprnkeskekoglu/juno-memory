"""What accepts a guard or a script (#128, #133): the offered option, or a typed message with a word
that accepts, the thing's name and nothing else. Everything else is a no."""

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


def agreed(*texts: str, thing: guardconsent.Thing, preset: str = "multi") -> bool:
    said = [Said(text, float(n)) for n, text in enumerate(texts, 1)]
    return bool(guardconsent.agreed(said, thing, preset))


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
        def chosen(text: str, label: bool = True) -> bool:
            return bool(guardconsent.agreed([Said(text, 1.0, label)], self.THING, "multi"))

        for text in (f"{R} · Accept the guard", f"{G} · accept the guard (Recommended)"):
            self.assertTrue(chosen(text), text)
        for text in (f"accept {R}", f"{R} · Accept", "r999999 · Accept the guard"):
            self.assertFalse(chosen(text), text)
        self.assertTrue(chosen(f"accept {R}", label=False))  # typed in the `Other` field

    def test_a_later_no_takes_it_back(self) -> None:
        yes = f"accept {G}"
        for later in (
            "stop, not yet", "hayır, vazgeçtim", "no wait, don't", "cancel that", "👎", "hold on",
            "bekle", "etkinleştirme, istemiyorum", "I changed my mind", f"{G} · Not now",
            f"what does {G} do?", f"not {G}, only r999999",
        ):  # fmt: skip
            self.assertFalse(agreed(yes, later, thing=self.THING), later)
            self.assertTrue(agreed(yes, later, yes, thing=self.THING), later)
            self.assertTrue(agreed(later, yes, thing=self.THING), later)
        for later in ("run the tests", "reject r999999", "r999999 · Not now", "teşekkürler"):
            self.assertTrue(agreed(yes, later, thing=self.THING), later)

    def test_words_and_answers_stand_in_the_order_of_time(self) -> None:
        seg = Segment("s")
        for rec in (
            {"ev": "prompt", "pid": "a", "text": "one", "t": 1.0},
            {"ev": "ask", "tid": "t", "clean": True, "t": 1.5},
            {"ev": "answer", "tid": "t", "text": "two", "label": True, "t": 2.0},
            {"ev": "answer", "tid": "t", "k": 1, "text": "typed", "t": 2.5},
            {"ev": "prompt", "pid": "b", "text": "three", "t": 3.0},
        ):
            seg.apply(rec)
        found = [(s.text, s.label) for s in guardconsent.in_order(seg)]
        want = [("one", False), ("two", True), ("typed", False), ("three", False)]
        self.assertEqual(found, want)
        self.assertEqual([s.text for s in guardconsent.in_order(seg, 2.0)], ["typed", "three"])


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
        thing = guardconsent.script("page", ["deploy"], alone=1.0)
        self.assertFalse(agreed("accept the script", thing=thing))
        self.assertTrue(agreed("accept the page script", thing=thing))
        self.assertTrue(agreed("hello", "accept the script", thing=thing))  # said after it closed

    def test_a_later_no_takes_it_back(self) -> None:
        thing = guardconsent.script("page", ["deploy"])
        for later, stays in (
            ("stop, not yet", False), ("what does the script do?", False), ("not page", False),
            ("don't deploy yet", False), ("no, not the deploy script", True),
            ("open the page now", True), ("show me the deploy script", True),
        ):  # fmt: skip
            self.assertEqual(agreed("accept the page script", later, thing=thing), stays, later)


if __name__ == "__main__":
    unittest.main()
