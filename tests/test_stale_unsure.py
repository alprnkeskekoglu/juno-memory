"""#69: the dashboard and doctor read stale.json the same way; the cache age shows; the fixer's
unsure lines can be listed and repeated ones surface in doctor."""

import time
import unittest

from juno.core import dashboard_grade, dashboard_text, doctor_vault, stalerow


def run_row(ids: list[str], status: str = "ok", day: str = "2026-12-01") -> dict[str, object]:
    return {
        "t": 1.0,
        "day": day,
        "status": status,
        "unsure_lines": [
            {"file": "knowledge/a.md", "line": n, "text": f"line {i}", "id": i}
            for n, i in enumerate(ids, 1)
        ],
    }


class CurrentSince(unittest.TestCase):
    def test_signature_must_match(self) -> None:
        entry = {"stale": True, "since": "2026-01-01", "sig": [10, 20]}
        self.assertEqual(stalerow.current_since(entry, [10, 20]), "2026-01-01")
        self.assertIsNone(stalerow.current_since(entry, [11, 20]))
        self.assertIsNone(stalerow.current_since({"stale": True}, [10, 20]))
        self.assertIsNone(stalerow.current_since(dict(entry, stale=False), [10, 20]))


class Tile(unittest.TestCase):
    def grade(self, generated: float) -> tuple[str, str]:
        block = {"stale": 0, "total": 150, "scanned": 80, "generated": generated}
        row = dashboard_grade.grade_stale(block, dashboard_text.Text("none"))
        return row["level"], row["detail"]

    def test_the_tile_shows_the_check_date_and_coverage(self) -> None:
        old = time.time() - 24 * 86400
        level, detail = self.grade(old)
        day = time.strftime("%Y-%m-%d", time.localtime(old))
        self.assertIn(f"checked {day}, 80 / 150 scanned", detail)
        self.assertEqual(level, "yellow")

    def test_a_fresh_check_stays_green(self) -> None:
        self.assertEqual(self.grade(time.time() - 86400)[0], "green")


class DoctorAge(unittest.TestCase):
    def test_a_cache_over_14_days_is_a_warning(self) -> None:
        (check,) = doctor_vault.stale_cache_checks([], "2026-11-14", 24)
        self.assertEqual(check[0], "WARN")
        self.assertIn("24 days old", check[2])
        self.assertIn("juno stale", check[2])

    def test_a_recent_cache_passes(self) -> None:
        self.assertEqual(doctor_vault.stale_cache_checks([], "2026-12-01", 3)[0][0], "PASS")


class Unsure(unittest.TestCase):
    def test_render_lists_every_line_with_file_and_line(self) -> None:
        text = stalerow.render_unsure(run_row([f"id{n}" for n in range(16)]))
        self.assertIn("16 unsure lines", text)
        self.assertEqual(text.count("knowledge/a.md:"), 16)

    def test_repeated_lines_are_the_ones_unsure_twice(self) -> None:
        rows = [run_row(["a", "b"]), run_row(["b", "c"])]
        self.assertEqual([x["id"] for x in stalerow.repeated_unsure(rows)], ["b"])

    def test_a_dry_run_does_not_count(self) -> None:
        rows = [run_row(["a", "b"]), run_row(["a", "b"], status="dry-run")]
        self.assertEqual(stalerow.repeated_unsure(rows), [])

    def test_ids_survive_a_line_shift(self) -> None:
        self.assertEqual(
            stalerow.unsure_id("knowledge/a.md", "The  limit is 3"),
            stalerow.unsure_id("knowledge/a.md", "The limit is 3"),
        )


if __name__ == "__main__":
    unittest.main()
