"""Random orders of every way a pitfall line changes (#119): what denies was accepted by the user
for this very lesson, is listed as active, and `guard off` stops it."""

import contextlib
import io
import random
import unittest

from juno.adapters import guardio, store, writelog
from juno.core import dupcand, extract_place, guards, patterns, pitfallfmt
from tests.support.guardcase import PATTERN, TEXT, WRONG, GuardCase, activate, pitfall
from tests.support.write import WriteCase

SAID = "hello there, this is the first typed prompt"
FORMS = {r"--alpha=\S*\*": "tool --alpha=x*", r"--beta=\S*\*": "tool --beta=x*"}
WORDS = (
    "kettle granite violin harbor lantern meadow orchid pepper quartz saddle thimble umbrella "
    "walnut zephyr anchor basil copper dagger ember falcon glacier hammock indigo jasmine"
).split()
Fields = pitfallfmt.Fields


class Vault(WriteCase, GuardCase):
    def rows(self) -> list[guards.Row]:
        return guards.rows(guardio.pitfalls_text(self.cfg), guardio.load(self.cfg), "multi")

    def active(self) -> set[tuple[str, str]]:
        return {(r.text, r.pattern) for r in self.rows() if r.status == guards.ACTIVE}

    def lines(self) -> list[tuple[int, Fields]]:
        found = enumerate(self.get("pitfalls.md").splitlines(), 1)
        return [(n, f) for n, line in found if (f := pitfallfmt.parse(line))]

    def number(self, text: str) -> int:
        return next(n for n, f in self.lines() if f.text == text)

    def ok(self, *argv: str) -> str:
        code, out = self.juno(*argv, "--evidence", SAID)
        self.assertEqual(code, 0, out)
        return out

    def at(self, *texts: str) -> list[str]:
        where = ",".join(str(self.number(t)) for t in texts)
        return [f"pitfalls.md:{where}", *(x for t in texts for x in ("--was", t[:40]))]


class Model(Vault):
    """`roots`: the lessons a line comes from, as far as Juno's own verbs say so. `yes`: what the
    user accepted, as (lesson, pattern)."""

    def runTest(self) -> None:
        pass

    def start(self, seed: int) -> None:
        self.random, self.calls, self.made = random.Random(seed), 0, 0
        self.roots: dict[str, set[str]] = {}
        self.yes: set[tuple[str, str]] = set()
        self.log: list[str] = []

    def text(self) -> str:
        self.made += 1
        return " ".join(f"{word}{self.made}x" for word in self.random.sample(WORDS, 5))

    def pattern(self) -> str:
        return self.random.choice([*FORMS, ""])

    def verb(self, *argv: str) -> bool:
        code, out = self.juno(*argv)
        self.log.append(f"  {' '.join(argv)} -> {code} {out.strip()[:100]}")
        return code == 0

    def add(self) -> None:
        text, pattern = self.text(), self.pattern()
        guard = [f"--guard={pattern}"] if pattern else []
        if self.verb("pitfall", "--evidence", SAID, *guard, text):
            self.roots[text] = {text}

    def accept(self) -> None:
        rows = [r for r in self.rows() if r.status == guards.CANDIDATE]
        if rows:
            row = self.random.choice(rows)
            guardio.activate(self.cfg, row, {"failed": 6, "succeeded": 0})
            self.yes |= {(root, row.pattern) for root in self.roots[row.text]}
            self.log.append(f"  accept {row.text} {row.pattern}")

    def off(self) -> None:
        if rows := self.rows():
            row = self.random.choice(rows)
            self.verb("guard", "off", row.name)
            self.yes -= {(root, row.pattern) for root in self.roots[row.text]}
            self.assertNotIn((row.text, row.pattern), self.active(), "off did not stop it")

    def forget(self) -> None:
        if lines := self.lines():
            _, old = self.random.choice(lines)
            self.verb("forget", *self.at(old.text), "--evidence", SAID)

    def fix(self) -> None:
        if lines := self.lines():
            _, old = self.random.choice(lines)
            new = old._replace(guard=self.pattern())
            if self.random.random() < 0.5:
                new = old._replace(text=self.text())
            line = pitfallfmt.render(new)
            if self.verb("fix", *self.at(old.text), "--evidence", SAID, line):
                self.roots.setdefault(new.text, set()).update(self.roots[old.text])

    def merge(self) -> None:
        if len(lines := self.lines()) > 1:
            (_, one), (_, two) = sorted(self.random.sample(lines, 2))
            text = self.random.choice([self.text(), one.text, two.text])
            guard = self.random.choice([one.guard, two.guard])
            line = pitfallfmt.render(one._replace(text=text, guard=guard))
            where = self.at(one.text, two.text)
            if self.verb("fix", "--merge", *where, "--evidence", SAID, line):
                brought = [x for x in (one, two) if x.guard == guard]
                self.roots.setdefault(text, set()).update(*(self.roots[x.text] for x in brought))

    def session_end(self) -> None:
        text, guard = self.text(), self.random.choice(list(FORMS))
        item = {"text": text, "evidence": "some words of evidence", "triggers": ["--alpha"]}
        shown: dict[str, int] = {}
        if (lines := self.lines()) and self.random.random() < 0.6:
            number, old = self.random.choice(lines)
            shown = {dupcand.line_id("p", old.text): number - 1}
            item["same_as"] = dupcand.line_id("p", old.text)
        before = store.read_text(self.vp("pitfalls.md"))
        new, _, _ = extract_place.apply_pitfalls(
            before, [item], "some words of evidence", "1234abcd", "2026-01-02", shown, (),
            patterns.search, lambda raw: guard,
        )  # fmt: skip
        self.roots.setdefault(text, {text})
        if new:
            self.put("pitfalls.md", new)
            guardio.follow(self.cfg, before, new)

    def undo(self) -> None:
        records = writelog.read(self.cfg)
        gone = writelog.undone(records)
        ids = [
            str(r["id"])
            for r in records
            if r["verb"] != "undo" and not r.get("link") and r["id"] not in gone
        ]
        if ids:
            self.verb("undo", self.random.choice(ids[-3:]))

    def by_hand(self) -> None:
        """No verb sees it, so a line with a new text is a new lesson."""
        lines = [f for _, f in self.lines()]
        kind = self.random.choice(["text", "guard", "delete", "new"])
        at = self.random.randrange(len(lines)) if lines else 0
        text = self.text()
        self.roots[text] = {text}
        if kind == "new" or not lines:
            lines.append(Fields(text, "-", "e; segment 1234abcd", "2026-01-02", self.pattern()))
        elif kind == "text":
            lines[at] = lines[at]._replace(text=text)
        elif kind == "guard":
            lines[at] = lines[at]._replace(guard=self.pattern())
        else:
            del lines[at]
        self.log.append(f"  by hand: {kind} {text}")
        self.put("pitfalls.md", "# Pitfalls\n\n" + "".join(map(self.line, lines)))

    @staticmethod
    def line(fields: Fields) -> str:
        return pitfallfmt.render(fields) + "\n"

    def check(self) -> None:
        texts = [r.text for r in self.rows()]
        denying = set()
        for pattern, form in FORMS.items():
            self.calls += 1
            why = self.denied(f"{form} {self.calls}", session_id=f"s-{self.calls}")
            denying |= {(text, pattern) for text in texts if text in why}
        self.assertEqual(denying, self.active(), "what denies and what is listed differ")
        for text, pattern in denying:
            accepted = {root for root in self.roots[text] if (root, pattern) in self.yes}
            self.assertTrue(accepted, f"{text} {pattern} denies and was never accepted")


SEEDS = 40
STEPS = {
    "add": 4, "accept": 3, "off": 1, "forget": 2, "fix": 3, "merge": 1, "session_end": 2,
    "undo": 2, "by_hand": 2,
}  # fmt: skip


class Orders(unittest.TestCase):
    def test_what_denies_was_accepted_is_listed_and_can_be_stopped(self) -> None:
        denied = 0
        for seed in range(SEEDS):
            case = Model()
            case.setUp()
            try:
                case.start(seed)
                for _ in range(14):
                    (step,) = case.random.choices([*STEPS], [*STEPS.values()])
                    case.log.append(step)
                    with contextlib.redirect_stderr(io.StringIO()):
                        getattr(case, step)()
                        case.check()
                    denied += bool(case.active())
            except AssertionError as error:
                self.fail(f"seed {seed}: {error}\n" + "\n".join(case.log))
            finally:
                case.doCleanups()
        self.assertGreater(denied, 100)  # the orders do reach an active guard


class Follow(Vault):
    OTHER = "Run the search from the project root, else the result list is empty"

    def accepted(self, *more: str) -> None:
        self.put("pitfalls.md", "\n".join(["# Pitfalls\n", pitfall(), *more]) + "\n")
        activate(self.cfg)
        self.assertEqual(self.active(), {(TEXT, PATTERN)})

    def wid(self, out: str) -> str:
        return next(w.strip("();,.") for w in out.split() if w.strip("(").startswith("w-"))

    def nothing_denies(self) -> None:
        self.assertEqual(self.active(), set())
        self.assertEqual(self.denied(WRONG, session_id="fresh"), "")

    def test_a_forgotten_lesson_hands_its_guard_to_no_new_one(self) -> None:
        self.accepted()
        self.ok("forget", *self.at(TEXT))
        self.ok("pitfall", f"--guard={PATTERN}", self.OTHER)
        self.nothing_denies()

    def test_nor_does_one_that_lost_its_guard(self) -> None:
        self.accepted()
        self.ok("fix", *self.at(TEXT), pitfall(guard=""))
        self.ok("pitfall", f"--guard={PATTERN}", self.OTHER)
        self.nothing_denies()

    def test_nor_a_merge_that_drops_it(self) -> None:
        third = "Stop the watcher before a rebuild"
        self.accepted(pitfall(third, guard=""))
        self.ok("fix", "--merge", *self.at(TEXT, third), pitfall(third + " or a search", guard=""))
        self.ok("pitfall", f"--guard={PATTERN}", self.OTHER)
        self.nothing_denies()

    def test_nor_an_undone_one(self) -> None:
        self.put("pitfalls.md", f"# Pitfalls\n\n{pitfall('Stop the watcher', guard='')}\n")
        wid = self.wid(self.ok("pitfall", f"--guard={PATTERN}", TEXT))
        activate(self.cfg)
        self.assertEqual(self.juno("undo", wid)[0], 0)
        self.assertEqual(guardio.load(self.cfg).popitem()[1]["status"], guards.CANDIDATE)
        self.ok("pitfall", f"--guard={PATTERN}", self.OTHER)
        self.nothing_denies()

    def test_a_reworded_lesson_keeps_it_through_fix_and_undo(self) -> None:
        self.accepted()
        old = guardio.load(self.cfg).popitem()[1]
        wid = self.wid(self.ok("fix", *self.at(TEXT), pitfall(TEXT + ", also in a loop")))
        self.assertEqual(self.active(), {(TEXT + ", also in a loop", PATTERN)})
        self.assertIn("also in a loop", self.denied(WRONG))
        (record,) = guardio.load(self.cfg).values()
        self.assertEqual(record["windows"], old["windows"])
        self.assertEqual(self.juno("undo", wid)[0], 0)
        self.assertEqual(self.active(), {(TEXT, PATTERN)})

    def test_only_the_case_changed(self) -> None:
        self.accepted()
        self.ok("fix", *self.at(TEXT), pitfall(TEXT.upper()))
        self.assertEqual(self.active(), {(TEXT.upper(), PATTERN)})
        self.put("pitfalls.md", pitfall() + "\n")  # by hand
        self.nothing_denies()

    def test_a_lesson_that_stood_there_before_takes_nothing_over(self) -> None:
        self.accepted(pitfall(self.OTHER, guard=""))
        line = pitfall(self.OTHER)
        self.ok("fix", "--merge", *self.at(TEXT, self.OTHER), line)
        self.nothing_denies()

    def test_a_guard_turned_off_stays_off_when_it_is_reworded(self) -> None:
        self.accepted()
        guardio.turn_off(self.cfg, self.rows()[0])
        self.ok("fix", *self.at(TEXT), pitfall(TEXT + " at all"))
        (row,) = self.rows()
        self.assertEqual((row.status, row.why), (guards.CANDIDATE, "turned off"))

    def test_a_file_that_is_hidden_for_a_while_ends_nothing(self) -> None:
        self.accepted()
        text = self.get("pitfalls.md")
        for other in ("---\nvisibility: private\n---\n" + text, None):
            self.put("pitfalls.md", other or "")
            guardio.sync(self.cfg, 5.0)
        self.put("pitfalls.md", text)
        self.assertEqual(self.active(), {(TEXT, PATTERN)})

    def test_a_line_too_long_for_the_hook_is_not_listed_as_active(self) -> None:
        self.accepted()
        line = pitfall().replace("segment", "x" * 1200 + " segment")
        self.put("pitfalls.md", line + "\n")
        (row,) = self.rows()
        self.assertEqual(row.status, guards.INVALID)
        self.assertIn("characters", row.why)
        self.nothing_denies()


if __name__ == "__main__":
    unittest.main()
