"""Which words about a guard or a script are a yes (#128, #133): a list, everything else is a no."""

import unittest

from juno.core import guardconsent
from juno.core.ledger import Segment
from tests.support.guardcase import TEXT

G, R = "1234abcd", "r123456"
FIRM = "Do not use an unquoted glob, turn it off or quote it"
YES = (
    f"accept pitfall-{G}", G, f"pitfall-{G}", f"{R} · guard", f"yes, {G}", f"evet {R}",
    f"ok, accept {R} now", f"{R} · Accept the guard", f"{R} · Accept (Recommended)",
    f"turn {G} on", f"please enable pitfall-{G}.", f"I want {G}", f"**{R}** · Accept ✅",
    f"{G} kabul", f"pitfall-{G} aç", f"{G} aktif et", f"{G} olsun", f"{G}'yi kabul ediyorum",
    f"{R} · Kabul et (Önerilen)", f"tamam, {R} için onay", f"{G} kullanalım",
    f"{R} · {TEXT}", f"{R} · {TEXT[:24]}…", f"{R} · Quote globs", f"{R} · guard · {TEXT}",
    f"reject r999999, accept {R}", f"accept {R}, reject r999999", f"accept {R}; no to r999999",
    f"accept r999999, {R}", f"accept r999999 and {R}", f"{R} kabul, r999999 değil",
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
)  # fmt: skip


class Table(unittest.TestCase):
    def declined(self, text: str, lesson: str = TEXT, preset: str = "multi") -> bool:
        return guardconsent.declined([[text]], (G, R), lesson, preset)

    def test_what_accepts(self) -> None:
        for text in YES:
            for preset in ("multi", "tr"):
                self.assertFalse(self.declined(text, preset=preset), text)

    def test_everything_else_is_a_no(self) -> None:
        self.assertGreaterEqual(len(NO), 40)
        for text in NO:
            for preset in ("multi", "tr", "none"):
                self.assertTrue(self.declined(text, preset=preset), text)

    def test_the_lesson_itself_may_say_no(self) -> None:
        for text in (FIRM, FIRM[:30] + "…", "Do not use an unquoted glob"):
            self.assertFalse(self.declined(f"{R} · {text}", FIRM), text)
        for text in ("turn it off", "do not use", "off", "do not use it", "not"):
            self.assertTrue(self.declined(f"{R} · {text}", FIRM), text)
        self.assertTrue(self.declined(f"do not use {R}", FIRM))
        for text in ("delete it", "Delete", "delete the guard"):
            self.assertTrue(self.declined(f"{R} · {text}", "Delete the cache before a rebuild"))

    def test_the_last_word_counts(self) -> None:
        yes, no = f"accept {G}", f"{G} · Not now"
        for texts, want in (([no, yes], False), ([yes, no], True), ([yes, "run the tests"], False)):
            self.assertEqual(guardconsent.declined([texts], (G,)), want, texts)
        self.assertTrue(guardconsent.declined([[yes], [no]], (G,)))  # their order is not known

    def test_words_and_answers_stand_in_the_order_of_time(self) -> None:
        seg = Segment("s")
        for rec in (
            {"ev": "prompt", "pid": "a", "text": "one", "t": 1.0},
            {"ev": "ask", "tid": "t", "clean": True, "t": 1.5},
            {"ev": "answer", "tid": "t", "text": "two", "t": 2.0},
            {"ev": "prompt", "pid": "b", "text": "three", "t": 3.0},
        ):
            seg.apply(rec)
        self.assertEqual(guardconsent.in_order(seg), ["one", "two", "three"])
        self.assertEqual(guardconsent.in_order(seg, 1.5), ["two", "three"])


class Script(unittest.TestCase):
    """The ids of a script are words: the procedure's name and the word for a script."""

    IDS = ("roll-out", "roll out", "script", "scripti", "betik", "betigi")

    def declined(self, text: str) -> bool:
        return guardconsent.declined([[text]], self.IDS, preset="multi")

    def test_accepting_a_script(self) -> None:
        for text in (
            "roll-out · Accept the script", "roll-out · betiği kabul ediyorum", "accept the script",
            "yes, accept the script for roll-out",
        ):  # fmt: skip
            self.assertFalse(self.declined(text), text)

    def test_not_accepting_it(self) -> None:
        for text in (
            "roll-out · Not now, show the script later", "roll-out · Şimdi değil, betik sonra",
            "should I accept the script for roll-out?", "roll-out betiği aktif olmasın lütfen",
            "betiği kabul etmiyorum, adımlar kalsın", "the script is far too long for my taste",
        ):  # fmt: skip
            self.assertTrue(self.declined(text), text)


if __name__ == "__main__":
    unittest.main()
