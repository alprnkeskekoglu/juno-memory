import fcntl
import os
import time
import unittest

from juno.adapters import ledgerio, prune, queues
from tests.support.write import WriteCase
from tests.test_ledger import write_ledger

OLD = 20 * 86400
SID = "e6113328-a090-4f85-980d-917b3105121a"


class PruneCards(WriteCase):
    def cards(self, name: str) -> str:
        return os.path.join(self.sb.state, "cards", name)

    def make(self, name: str, age: float = OLD) -> str:
        path = self.cards(name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{}")
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))
        return path

    def test_queue_locks_are_never_unlinked(self) -> None:
        paths = [
            self.make(q.name + ".lock") for q in (queues.RULES, queues.THREADS, queues.BACKLOG)
        ]
        prune.prune_state(self.cfg)
        self.assertTrue(all(os.path.exists(p) for p in paths))

    def test_a_held_segment_lock_survives_and_a_free_old_one_goes(self) -> None:
        held = self.make(f"{SID}.lock")
        free = self.make("ffffffff-0000-4000-8000-000000000000.lock")
        job = self.make(f"{SID}.job.json")
        fresh = self.make("aaaaaaaa-0000-4000-8000-000000000000.job.json", age=60)
        fd = os.open(held, os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            prune.prune_state(self.cfg)
        finally:
            os.close(fd)
        self.assertTrue(os.path.exists(held))
        self.assertFalse(os.path.exists(free))
        self.assertFalse(os.path.exists(job))
        self.assertTrue(os.path.exists(fresh))


class PruneTempFiles(WriteCase):
    def test_old_juno_tmp_files_in_state_dirs_go_and_fresh_ones_stay(self) -> None:
        found = {}
        for sub in ("", "ledgers", "status", "cards"):
            for tag, age in (("old", 2 * 86400), ("new", 60)):
                path = os.path.join(self.sb.state, sub, f".juno-tmp-{tag}")
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write("x")
                stamp = time.time() - age
                os.utime(path, (stamp, stamp))
                found[sub, tag] = path
        prune.prune_state(self.cfg)
        for (sub, tag), path in found.items():
            self.assertEqual(os.path.exists(path), tag == "new", (sub, tag))


class PruneLedgers(WriteCase):
    def exists(self, sid: str) -> bool:
        return ledgerio.exists(self.cfg, sid)

    def test_old_ledger_with_nothing_owed_goes(self) -> None:
        write_ledger(self.sb.state, "ffffffff-0000-4000-8000-000000000000", 0, age=OLD)
        prune.prune_state(self.cfg)
        self.assertFalse(self.exists("ffffffff-0000-4000-8000-000000000000"))

    def test_old_ledger_whose_card_is_owed_survives_until_the_grace_ends(self) -> None:
        sid = "ffffffff-0000-4000-8000-000000000000"
        write_ledger(self.sb.state, sid, 3, age=OLD)
        prune.prune_state(self.cfg)
        self.assertTrue(self.exists(sid))
        write_ledger(self.sb.state, sid, 3, age=(prune.STUB_GRACE_DAYS + 1) * 86400)
        prune.prune_state(self.cfg)
        self.assertFalse(self.exists(sid))

    def test_ledger_with_a_card_is_pruned_when_old(self) -> None:
        sid = "ffffffff-0000-4000-8000-000000000000"
        path = write_ledger(self.sb.state, sid, 3, age=OLD)
        ledgerio.append(self.cfg, sid, {"ev": "card", "path": "handoffs/x.md"})
        os.utime(path, (time.time() - OLD, time.time() - OLD))
        prune.prune_state(self.cfg)
        self.assertFalse(self.exists(sid))

    def test_kept_session_survives_even_when_nothing_is_owed(self) -> None:
        sid = "ffffffff-0000-4000-8000-000000000000"
        write_ledger(self.sb.state, sid, 0, age=OLD)
        prune.prune_state(self.cfg, keep={sid})
        self.assertTrue(self.exists(sid))


if __name__ == "__main__":
    unittest.main()
