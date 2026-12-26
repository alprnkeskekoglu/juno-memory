"""Issue #117: a move that stops half way never leaves a line in no file, and says how to undo."""

import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
from unittest import mock

from juno.adapters import (
    autosettle,
    forgotten,
    fs,
    gate,
    ledgerio,
    moveio,
    overflowio,
    queues,
    writelog,
)
from juno.core import candidates
from tests.test_overflow_subjects import MADE, REL, SCRIPT, Base, about_script, fact, knowledge
from tests.test_overflow_subjects import profile as profile_of

OTHER = fact("The `other.sh` job")
MINE = "knowledge/demo-mine.md"


class Killed(BaseException):
    """The process is gone: nothing after it runs."""


class Stops(Base):
    def setUp(self) -> None:
        super().setUp()
        self.lines = about_script(4)
        self.put(MINE, knowledge(self.lines[1], triggers="quirk"))
        self.put(REL, profile_of(*self.lines, OTHER))
        self.put("knowledge/demo-other-sh.md", knowledge(extra=MADE, triggers="other.sh"))
        self.set_config("[autonomy]\noverflow_apply = true\n")
        self.item = self.plan()
        self.assertEqual({g["into"] for g in self.item["groups"]} & {"grow"}, {"grow"})
        self.before = self.snapshot()

    def live(self) -> str:
        """All the text a session can still be shown."""
        files = self.snapshot()
        return b"\n".join(files[k] for k in files if k.startswith(("projects", "know"))).decode()

    def assert_nothing_lost(self) -> None:
        text = self.live()
        for line in (*self.lines, OTHER):
            self.assertIn(line, text)

    @contextmanager
    def failing(
        self, module: Any, name: str, at: int, error: BaseException, once: bool
    ) -> Iterator[list[int]]:
        real: Callable[..., Any] = getattr(module, name)
        calls = [0]

        def call(*args: Any, **kwargs: Any) -> Any:
            calls[0] += 1
            if calls[0] == at or (calls[0] > at and not once):
                raise error
            return real(*args, **kwargs)

        with mock.patch.object(module, name, call):
            yield calls

    def settle(self) -> str:
        """One automatic pass; returns its run id when it has something to undo."""
        seg = ledgerio.fold(self.cfg, self.sid)
        done = autosettle.run_pass(self.cfg, seg)
        return done.run if done else ""

    def steps(self) -> Iterator[tuple[Any, str, int]]:
        for module, name, count in ((gate, "commit", 4), (writelog, "append", 4)):
            for at in range(1, count + 1):
                yield module, name, at

    def test_a_write_that_fails_takes_everything_back(self) -> None:
        for module, name, at in self.steps():
            with self.subTest(step=f"{name} {at}"):
                full = OSError(28, "No space left on device")
                with self.failing(module, name, at, full, True) as calls:
                    code, out = self.accept(self.item)
                self.assertGreaterEqual(calls[0], at)
                self.assertEqual(code, 2, out)
                self.assertIn("nothing was moved", out)
                self.assertEqual(self.snapshot(), self.before)
                self.assertEqual(self.pending()["status"], "pending")
        self.assertEqual(self.accept(self.item)[0], 0)
        self.assert_nothing_lost()

    def test_a_pass_that_cannot_write_at_all_names_its_run(self) -> None:
        for at in range(2, 5):
            with self.subTest(step=at):
                full = OSError(28, "No space left on device")
                with self.failing(gate, "commit", at, full, False):
                    run = self.settle()
                self.assert_nothing_lost()
                if self.snapshot() == self.before:
                    continue
                self.assertRegex(run, r"\S")
                self.ok("undo", "--run", run)
                self.assertEqual(self.snapshot(), self.before)

    def test_a_killed_process_leaves_every_line_and_an_undo(self) -> None:
        for module, name, at in self.steps():
            with self.subTest(step=f"{name} {at}"), mock.patch.object(moveio, "take_back"):
                rows = len(writelog.read(self.cfg))
                with self.failing(module, name, at, Killed(), False), self.assertRaises(Killed):
                    self.settle()
                self.assert_nothing_lost()
                new = [r for r in writelog.read(self.cfg)[rows:] if r["verb"] != "undo"]
                if new:
                    self.ok("undo", "--run", str(new[0]["run"]))
                logged = {r["file"] for r in new}
                for rel, data in self.snapshot().items():
                    if name == "append" and rel not in logged and data != self.before.get(rel):
                        self.drop(rel)  # the write no row tells of: every line is still there
                    elif forgotten.header_only(rel, data.decode()):
                        self.drop(rel)
                self.assertEqual(self.snapshot(), self.before)

    def drop(self, rel: str) -> None:
        if rel in self.before:
            fs.atomic_write(self.vp(rel), self.before[rel])
        else:
            os.unlink(self.vp(rel))

    def test_the_next_run_clears_up_after_a_killed_one(self) -> None:
        with (
            mock.patch.object(moveio, "take_back"),
            self.failing(gate, "commit", 4, Killed(), False),
            self.assertRaises(Killed),
        ):
            self.settle()
        self.assertIn(self.lines[0], self.get(REL))
        self.assertIn(self.lines[0], self.get(SCRIPT))
        overflowio.propose(self.cfg, "weekly")
        self.settle()
        self.assert_nothing_lost()
        for line in (*self.lines, OTHER):
            self.assertNotIn(line, self.get(REL))
            self.assertEqual(self.live().count(line), 1)

    def test_the_undo_of_a_killed_move_takes_all_its_targets(self) -> None:
        with (
            mock.patch.object(moveio, "take_back"),
            self.failing(gate, "commit", 4, Killed(), False),
            self.assertRaises(Killed),
        ):
            self.accept(self.item)
        rows = writelog.read(self.cfg)
        self.assertEqual(len({r["link"] for r in rows}), 1)
        self.ok("undo", str(rows[0]["link"]))
        self.assertEqual(self.snapshot(), self.before)

    def test_the_verb_moves_or_leaves_all(self) -> None:
        at = self.get(REL).splitlines().index(OTHER) + 1
        argv = ("knowledge", "move", f"{REL}:{at}", "--topic", "jobs", "--triggers", "other.sh")
        argv += ("--was", OTHER[2:30], "--evidence", "this is the first typed prompt")
        for step in (1, 2):
            with self.failing(gate, "commit", step, OSError(28, "No space left"), True):
                self.assertIn("nothing was moved", self.juno(*argv)[1])
            self.assertEqual(self.snapshot(), self.before)
        wid = re.findall(r"w-[0-9a-f]{8}", self.ok(*argv))[0]
        self.assertEqual(self.live().count(OTHER), 1)
        self.ok("undo", wid)
        self.assertEqual(self.snapshot(), self.before)

    def test_the_item_stays_pending_after_a_stop(self) -> None:
        with self.failing(gate, "commit", 3, OSError(28, "No space left"), True):
            self.assertEqual(self.settle(), "")
        [item] = [i for i in queues.pending(self.cfg, queues.RULES) if candidates.is_overflow(i)]
        self.assertEqual(item["groups"], self.item["groups"])
