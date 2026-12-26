"""State files of guards and scripts with values of a wrong type: nothing is active or accepted
because of one, and no command and no hook fails (#119, #133)."""

import json
import os
import time
import unittest

from juno.adapters import guardio, guardpropose, ledgerio, procscripts
from tests.support.guardcase import GuardCase, activate, pitfall
from tests.support.hooks import SID

WRONG_VALUES = (
    None, True, -5, 7, 1e300, float("nan"), float("inf"), "x", "", [], ["a"], [["a", {}]], {},
    {"a": []}, [[1, 2, 3]], [[float("nan"), None]], [[1e300, None]], [[True, "x"]],
)  # fmt: skip


class Guards(GuardCase):
    def setUp(self) -> None:
        super().setUp()
        self.pitfalls(pitfall(error="no matches found"))
        self.name = activate(self.cfg())
        with open(guardio.path(self.cfg()), encoding="utf-8") as handle:
            self.record = json.load(handle)["guards"][self.name]

    def store(self, data: object) -> None:
        with open(guardio.path(self.cfg()), "w", encoding="utf-8") as handle:
            json.dump(data, handle)

    def survives(self, what: str) -> None:
        sid = f"s{len(what)}-{abs(hash(what))}"
        self.denied(session_id=sid)
        for argv in (("list",), ("list", "--json"), ("measure", self.name), ("replay", self.name)):
            self.assertEqual(self.sb.cli("guard", *argv)[0], 0, f"{what} {argv}")
        guardio.sync(self.cfg(), time.time())

    def test_no_field_of_a_record_breaks_the_list_or_the_hook(self) -> None:
        for field in self.record:
            for value in WRONG_VALUES:
                self.store({"v": 1, "guards": {self.name: {**self.record, field: value}}})
                self.survives(f"{field}={value!r}")

    def test_a_guard_with_a_broken_hash_denies_nothing(self) -> None:
        self.assertTrue(self.denied(session_id="before"))
        for field in ("sha", "text", "status"):
            self.store(
                {"v": 1, "guards": {self.name: {**self.record, field: [self.record[field]]}}}
            )
            self.assertEqual(self.denied(session_id=f"with-{field}"), "", field)

    def test_one_broken_record_does_not_stop_the_others(self) -> None:
        broken = {**self.record, "sha": {}}
        self.store({"v": 1, "guards": {"pitfall-00000000": broken, self.name: self.record}})
        self.assertTrue(self.denied())

    def test_no_shape_of_the_file_breaks_them(self) -> None:
        for data in (*WRONG_VALUES, *({"v": 1, "guards": v} for v in WRONG_VALUES)):
            self.store(data)
            self.assertEqual(self.denied(session_id="shape"), "")
            self.assertEqual(self.sb.cli("guard", "list")[0], 0)

    def test_the_count_of_errors_reads_what_is_usable(self) -> None:
        cfg, now = self.cfg(), time.time()
        ledgerio.append(cfg, SID, {"ev": "fail", "err": "abc"})
        seg = ledgerio.fold(cfg, SID)
        entry = {"t": now, "by": {"other": 2}}
        shapes: list[object] = [*WRONG_VALUES, *({"v": 1, "errors": v} for v in WRONG_VALUES)]
        shapes += [{"v": 1, "errors": {"abc": v}} for v in WRONG_VALUES]
        shapes += [{"v": 1, "errors": {"abc": {**entry, "t": v}}} for v in WRONG_VALUES]
        shapes += [{"v": 1, "errors": {"abc": {**entry, "by": v}}} for v in WRONG_VALUES]
        for value in WRONG_VALUES:
            shapes.append({"v": 1, "errors": {"abc": {**entry, "by": {seg.seg8: value}}}})
        for data in shapes:
            with open(guardpropose.path(cfg), "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            found = guardpropose.sightings(cfg, seg, now)
            self.assertGreaterEqual(found["abc"], 1, data)

    def test_accepted_scripts_are_strings(self) -> None:
        cfg = self.cfg()
        path = procscripts.accepted_path(cfg)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        for value in WRONG_VALUES:
            for data in (value, {"page": value}, {"page": [value, "good"]}):
                with open(path, "w", encoding="utf-8") as handle:
                    json.dump(data, handle)
                found = procscripts.accepted(cfg).get("page", [])
                self.assertTrue(all(isinstance(sha, str) for sha in found), data)
        self.assertIn("good", procscripts.accepted(cfg)["page"])


del GuardCase

if __name__ == "__main__":
    unittest.main()
