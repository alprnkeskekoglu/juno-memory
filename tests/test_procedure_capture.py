import json
import unittest

from juno.adapters import learnio
from juno.core import extract
from tests.support import procflows
from tests.support.cardcase import CardCase, card, with_extract
from tests.support.write import WriteCase

DIGEST = (
    "Commands: git fetch origin develop ; run the gate before pushing ; "
    "node capture.mjs page.html out 30 ; ffmpeg -i out/%04d.png video.mp4\n"
)
GOOD_KNOWLEDGE = {
    "file": "projects/billing-api.md",
    "text": "Money rounding lives in src/money.py",
    "evidence": "src/money.py",
}
REQUEST = "make the render pipeline repeatable please"


def flow(steps: list[str], **over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "slug": "branch-sync",
        "title": "Sync a branch and run the gate",
        "steps": steps,
        "triggers": [],
        "repos": [],
    }
    base.update(over)
    return base


class Capture(CardCase):
    def learn(self, item: object) -> tuple[dict[str, object], dict[str, str]]:
        self.dirty()
        procflows.seen_before(self.cfg(), item)
        raw = json.dumps({"procedures": [item]})
        return learnio.apply(self.cfg(), self.seg(), raw, DIGEST, [])

    def test_prose_steps_copied_from_the_digest_are_written(self) -> None:
        result, sections = self.learn(
            flow(["git fetch origin develop", "run the gate before pushing"])
        )
        self.assertEqual(sections["procedures"], "ok")
        self.assertEqual(result["procedures"], {"written": ["branch-sync"], "dropped": None})
        self.assertIn("2. run the gate before pushing", self.read("procedures/branch-sync.md"))

    def test_a_step_not_in_the_digest_is_dropped_as_unanchored(self) -> None:
        steps = ["git fetch origin develop", "Deploy the service to staging"]
        result, sections = self.learn(flow(steps))
        self.assertEqual(sections["procedures"], "dropped:unanchored")
        self.assertEqual(result["procedures"], {"written": [], "dropped": "unanchored"})

    def test_a_step_with_a_file_name_from_the_digest_is_accepted(self) -> None:
        steps = ["node capture.mjs page.html out 30", "ffmpeg -i out/%04d.png video.mp4"]
        _, sections = self.learn(flow(steps, slug="render-video", title="Render a page to video"))
        self.assertEqual(sections["procedures"], "ok")
        self.assertIn(
            "1. node capture.mjs page.html out 30", self.read("procedures/render-video.md")
        )

    def test_invented_file_name_is_still_dropped(self) -> None:
        steps = ["node capture.mjs page.html out 30", "node invented.mjs"]
        _, sections = self.learn(flow(steps))
        self.assertEqual(sections["procedures"], "dropped:unanchored")


RUN = "RUN-202601010000"
# A release build whose generated id appears in 9 of its 10 steps, once inside a path.
RUN_FLOW = [
    "bash ./scripts/new-build.sh --channel beta",
    f"make package BUILD={RUN}",
    f"buildctl upload {RUN} --bucket artifacts",
    f"buildctl sign {RUN} --key release",
    f"buildctl verify {RUN} --strict",
    f"buildctl notes {RUN} --ticket ABC-7",
    f"buildctl promote {RUN} --to staging",
    f"buildctl smoke {RUN} --env staging",
    f"buildctl report {RUN} --out /tmp/{RUN}/report.json",
    f"buildctl promote {RUN} --to production",
]
RUN_DIGEST = "Commands: " + " ; ".join(RUN_FLOW) + "\n"


class RunIds(CardCase):
    """#92: an id repeated across steps is written as a placeholder, grounding unchanged."""

    def learn(
        self, steps: list[str], digest: str = "", commands: list[tuple[str, bool]] | None = None
    ) -> dict[str, str]:
        self.dirty()
        item = flow(steps, slug="nightly-run", title="Build, ship and promote a release")
        procflows.seen_before(self.cfg(), item)
        raw = json.dumps({"procedures": [item]})
        return learnio.apply(self.cfg(), self.seg(), raw, digest, [], commands=commands)[1]

    def steps(self) -> list[str]:
        text = self.read("procedures/nightly-run.md")
        return [line.split(". ", 1)[1] for line in text.splitlines() if line[:1].isdigit()]

    def test_a_repeated_run_id_becomes_run_id_and_nothing_else_changes(self) -> None:
        self.assertEqual(self.learn(RUN_FLOW, RUN_DIGEST)["procedures"], "ok")
        written = self.steps()
        self.assertEqual(written, [s.replace(RUN, "<run-id>") for s in RUN_FLOW])
        self.assertEqual(sum(s.count("<run-id>") for s in written), 10)
        self.assertIn("--out /tmp/<run-id>/report.json", written[8])
        self.assertNotIn("202601010000", self.read("procedures/nightly-run.md"))

    def test_a_script_path_and_a_ticket_used_once_stay_literal(self) -> None:
        self.learn(RUN_FLOW, RUN_DIGEST)
        written = self.steps()
        self.assertEqual(written[0], RUN_FLOW[0])
        self.assertIn("--ticket ABC-7", written[5])

    def test_a_repeated_ticket_key_becomes_ticket(self) -> None:
        steps = ["git checkout -b feature/ABC-42", "git commit -m 'ABC-42 fix rounding'"]
        self.assertEqual(self.learn(steps, "Commands: " + " ; ".join(steps))["procedures"], "ok")
        self.assertEqual(
            self.steps(),
            ["git checkout -b feature/<ticket>", "git commit -m '<ticket> fix rounding'"],
        )

    def test_versions_dates_and_standards_stay(self) -> None:
        steps = [
            "git commit -m 'Release v1.2.3 of 2026-01-01, nightly-20260101' --cleanup UTF-8",
            "git tag v1.2.3 -m 'nightly-20260101 of 2026-01-01' --cleanup UTF-8",
            "python3 tools/sum.py --algo SHA-256 --at 3.1415926",
            "python3 tools/sum.py --algo SHA-256 --at 3.1415926 --check",
        ]
        self.assertEqual(self.learn(steps, "Commands: " + " ; ".join(steps))["procedures"], "ok")
        self.assertEqual(self.steps(), steps)

    def test_grounding_judges_the_literal_steps(self) -> None:
        steps = [f"Open the report for {RUN}", f"Close the report for {RUN}"]
        ran = [(f"report open {RUN}", False), (f"report close {RUN}", False)]
        self.assertEqual(self.learn(steps, commands=ran)["procedures"], "ok")
        self.assertEqual(
            self.steps(), ["Open the report for <run-id>", "Close the report for <run-id>"]
        )
        failed = [ran[0], (ran[1][0], True)]
        self.assertEqual(self.learn(steps, commands=failed)["procedures"], "dropped:failed")
        other = [("report open RUN-202601019999", False)]
        self.assertEqual(self.learn(steps, commands=other)["procedures"], "dropped:unanchored")

    def test_a_check_naming_the_run_id_still_marks_the_flow_tested(self) -> None:
        steps = [f"Run pytest -k {RUN}", f"Report {RUN} done"]
        ran = [(f"pytest -k {RUN}", False), (f"report {RUN}", False)]
        self.learn(steps, commands=ran)
        self.assertIn("verified: test", self.read("procedures/nightly-run.md"))


class Rows(CardCase):
    def test_prose_around_the_object_is_tolerated_and_no_object_is_recorded(self) -> None:
        self.dirty()
        data = {"knowledge": [GOOD_KNOWLEDGE]}
        raw = json.dumps(data) + "\nHope this helps."
        row = self.run_card(with_extract(card(), raw))
        self.assertIsNone(row["extract_error"])
        self.assertEqual(self.sections(row)["knowledge"], "ok")
        self.redirty()
        row = self.run_card(with_extract(card(), "I found nothing to keep."))
        self.assertEqual(row["extract_error"], "extract block is not JSON (line 1 col 1)")
        self.assertEqual(self.sections(row)["procedures"], "dropped:" + row["extract_error"])
        self.assertNotIn("proposed", row)

    def test_row_records_how_many_items_were_proposed_per_kind(self) -> None:
        self.dirty()
        data = {"knowledge": [GOOD_KNOWLEDGE], "procedures": [{"slug": "x"}], "rules": "x"}
        row = self.run_card(with_extract(card(), data))
        proposed = row["proposed"]
        self.assertEqual((proposed["knowledge"], proposed["procedures"]), (1, 1))
        self.assertEqual((proposed["rules"], proposed["threads"], proposed["self"]), (0, 0, 0))


class Parse(unittest.TestCase):
    def test_object_followed_by_prose_is_accepted(self) -> None:
        raw = '{"procedures": [], "knowledge": []}\nThat is everything I found.'
        self.assertEqual(extract.parse_extract(raw), {"procedures": [], "knowledge": []})

    def test_fenced_object_with_prose_before_and_after(self) -> None:
        raw = 'Here you go:\n```json\n{"rules": []}\n```\nDone.'
        self.assertEqual(extract.parse_extract(raw), {"rules": []})

    def test_no_object_names_the_position(self) -> None:
        with self.assertRaises(ValueError) as caught:
            extract.parse_extract("nothing to keep\nat all")
        self.assertEqual(str(caught.exception), "extract block is not JSON (line 1 col 1)")

    def test_trailing_comma_fails_with_a_position(self) -> None:
        with self.assertRaises(ValueError) as caught:
            extract.parse_extract('{"rules": [],\n"knowledge": [],}')
        self.assertRegex(str(caught.exception), r"^extract block is not JSON \(line 2 col \d+\)$")

    def test_other_errors_keep_their_messages(self) -> None:
        with self.assertRaisesRegex(ValueError, "^no extract block$"):
            extract.parse_extract(None)
        with self.assertRaisesRegex(ValueError, "^extract block is not a JSON object$"):
            extract.parse_extract("[1, 2]")


class Verb(WriteCase):
    def args(self, evidence: str) -> tuple[str, ...]:
        return (
            "procedure", "--slug", "render-video", "--title", "Render a page to video",
            "--evidence", evidence, "node capture.mjs page.html out 30", "ffmpeg -i out video.mp4",
        )  # fmt: skip

    def test_typed_request_is_evidence_when_the_segment_has_no_repo(self) -> None:
        self.prompt(REQUEST, "pid00002")
        code, out = self.juno(*self.args(REQUEST))
        self.assertEqual(code, 0, out)
        self.assertIn(
            "1. node capture.mjs page.html out 30", self.get("procedures/render-video.md")
        )

    def test_a_short_word_is_refused(self) -> None:
        self.prompt(REQUEST, "pid00002")
        code, out = self.juno(*self.args("kaydet"))
        self.assertEqual(code, 2, out)
        self.assertTrue(out.startswith("Juno: refused:"), out)
