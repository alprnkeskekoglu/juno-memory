"""#70: doctor counts every thread close, auto vs user; warns near the cap; a requeued thread is
never closed on age alone."""

import time
import unittest

from juno.core import doctor_threads, doctor_vault

NOW = time.time()


def close(actor: str = "", days: float = 1) -> dict[str, object]:
    row: dict[str, object] = {"verb": "thread-close", "id": "w", "t": NOW - days * 86400}
    if actor:
        row["actor"] = actor
    return row


class Closes(unittest.TestCase):
    def test_auto_and_user_closes_from_writes(self) -> None:
        writes = [close("auto"), close("auto"), close(), close(days=9), {"verb": "note", "t": NOW}]
        self.assertEqual(doctor_threads.thread_closes(writes, NOW), (2, 1))

    def test_the_learning_line_counts_them(self) -> None:
        pending = {"rules": 0, "threads": 0, "backlog": 0}
        (check, *_) = doctor_vault.learning_checks([], pending, NOW, [close("auto"), close()])
        self.assertIn("2 closed (1 auto, 1 user)", check[2])

    def test_the_issue_numbers_16_auto_and_2_user(self) -> None:
        pending = {"rules": 0, "threads": 0, "backlog": 0}
        writes = [close("job:autosettle")] * 16 + [close()] * 2
        (check, *_) = doctor_vault.learning_checks([], pending, NOW, writes)
        self.assertIn("18 closed (16 auto, 2 user)", check[2])

    def test_extraction_closes_add_to_auto_and_are_not_counted_twice(self) -> None:
        pending = {"rules": 0, "threads": 0, "backlog": 0}
        run = {"t": NOW, "threads": {"opened": [], "closed": ["- [app] x"]}}
        (check, *_) = doctor_vault.learning_checks([run], pending, NOW, [close("a"), close()])
        self.assertIn("3 closed (2 auto, 1 user)", check[2])


class NearCap(unittest.TestCase):
    def lines(self, n: int) -> str:
        today = time.strftime("%Y-%m-%d")
        return "# Threads\n\n" + "".join(
            f"- [app] question {i} · since {today}\n" for i in range(n)
        )

    def warns(self, n: int) -> list[str]:
        checks = doctor_vault.thread_checks(self.lines(n), 14, 0, NOW)
        return [c[2] for c in checks if c[0] == "WARN" and "near its cap" in c[2]]

    def test_27_of_30_warns(self) -> None:
        self.assertEqual(len(self.warns(27)), 1)

    def test_26_is_quiet(self) -> None:
        self.assertEqual(self.warns(26), [])


class AgeAlone(unittest.TestCase):
    def test_a_requeued_age_only_item_is_not_auto_closed(self) -> None:
        from juno.adapters import autosettle

        item = {"line": "- [app] x · since 2020-01-01", "signals": ["open for 900 days"]}
        item["requeued"] = True
        self.assertIsNone(autosettle.thread(None, item))  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
