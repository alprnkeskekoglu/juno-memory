"""A pasted log or one long line must not hold up the prompt hook, which has three seconds (#122)."""

import json
import time
import unittest

from juno import config
from juno.adapters import index, indexquery, recall, retrieve
from juno.core import coverage, question, search
from tests.test_question import SearchCase

SIZE = 100_000
LIMIT = 2.0  # seconds; each takes well under 0.3 s, the open patterns took 10 to 70 s
ROWS = [{"id": n, "name": f"item{n}", "tags": ["a", "b"]} for n in range(3000)]


def fill(piece: str) -> str:
    return (piece * (SIZE // len(piece) + 1))[:SIZE]


TEXTS = {
    "json": fill(json.dumps(ROWS, separators=(",", ":"))),
    "one token": fill("abcdefgh"),
    "underscores": fill("_"),
    "double quotes": fill('"'),
    "apostrophes": fill("'"),
    "endings": fill("a'da "),
    "slashes": fill("/"),
    "path": fill("a/"),
    "dots": fill("."),
    "dotted": fill("a."),
    "hyphens": fill("a-"),
    "keys": fill("AB-1"),
    "Turkish": fill("sunucu taşıma işi ne zaman yapılacak, Edirne'deki depo nasıl açılıyor? "),
}


class LongText(SearchCase):
    def quick(self, name: str, started: float) -> None:
        self.assertLess(time.perf_counter() - started, LIMIT, name)

    def test_the_patterns_take_linear_time(self) -> None:
        patterns = (question.PATH_RE, question.KEY_RE, search.URL_RE, search.TERM_RE)
        for name, text in TEXTS.items():
            started = time.perf_counter()
            for pattern in (*patterns, coverage.HYPHENED_RE):
                for _ in pattern.finditer(text):
                    pass
            question.tails(text, "tr")
            self.quick(name, started)

    def test_search_and_recall_answer_in_time(self) -> None:
        self.put("notes/lamp.md", "# Lamp\n\nThe quasarlamp stays on.\n")
        cfg = config.load(dict(self.sb.env))
        db, _ = index.sync(cfg)
        for name, text in TEXTS.items():
            started = time.perf_counter()
            indexquery.search(db, text, preset="tr")
            retrieve.ask(cfg, db, [text], 5)
            recall.block(cfg, "what did we decide about " + text, 4000)
            self.quick(name, started)

    def test_the_question_before_a_long_paste_is_still_searched(self) -> None:
        self.put("notes/lamp.md", "# Lamp\n\nThe quasarlamp stays on.\n")
        self.assertEqual(self.paths("quasarlamp " + TEXTS["one token"]), ["notes/lamp.md"])


if __name__ == "__main__":
    unittest.main()
