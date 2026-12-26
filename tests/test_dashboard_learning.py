"""The self-learning parts of the dashboard: procedures, learned this week, write safety."""

import datetime
import json
import os
import re
import time
import unittest

from juno import config
from juno.cmd import dashboard as cmd
from juno.core import dashboard_learning as learning
from juno.core import procfmt, skillfmt
from tests.test_dashboard import DashCase, tree_hash

DAY = 86400.0
STEPS = ["Run `make deploy-staging`", "Run `./scripts/smoke.sh`"]


def proc(title: str, updated: str, verified: str = "user") -> str:
    return procfmt.procedure_text(
        title, updated, "abcd1234", STEPS, [], [], "session", verified
    )  # fmt: skip


class LearnCase(DashCase):
    def setUp(self) -> None:
        super().setUp()
        self.now = time.time()  # the curator plan reads the wall clock

    def day(self, ago: float) -> str:
        return datetime.date.fromtimestamp(self.now - ago * DAY).isoformat()

    def populate(self) -> None:
        texts = {
            "deploy-staging": proc("Deploy staging", self.day(2), "test"),
            "release-tag": proc("Tag a release", self.day(5)),
            "qa-round": proc("QA round", self.day(40)),
            "old-flow": proc("Old", self.day(200)).replace("---\n", "---\nstatus: archived\n", 1),
            "secret-one": proc("Secret", self.day(1)).replace(
                "---\n", "---\nvisibility: private\n", 1
            ),
        }
        for slug, text in texts.items():
            self.write(f"procedures/{slug}.md", text)

        def run(slug: str, ago: float, outcome: str) -> dict:
            return {
                "sid": f"s{ago}",
                "t": self.now - ago * DAY,
                "outcome": outcome,
                "how": "fired",
                "sha": skillfmt.sha(texts[slug]),
            }

        runs = {
            "deploy-staging": [run("deploy-staging", a, "ok") for a in (4, 3, 2, 1)],
            "release-tag": [run("release-tag", a, o) for a, o in ((3, "ok"), (2, "failed"))]
            + [run("release-tag", 1, "failed")],
        }
        meta = {"first": self.now - 120 * DAY, "missing": {"deploy-staging": ["flyctl"]}}
        self.state_file("procedures.json", json.dumps({"runs": runs, "meta": meta}))
        self.state_file("skills.json", json.dumps({"skills": {"deploy-staging": {"sha": "x"}}}))

    def write_log(self) -> None:
        def row(i: int, ago: float, verb: str, rel: str, **extra: object) -> dict:
            return {"id": f"w-{i}", "t": self.now - ago * DAY, "verb": verb, "file": rel, **extra}

        card = {"actor": "job:card", "run": "card-0af90127"}
        auto = {"actor": "auto", "auto_kind": "procedures"}
        rows = [
            row(1, 5, "procedure", "procedures/release-tag.md", created=True),
            row(2, 2, "procedure", "procedures/deploy-staging.md", created=True, **card),
            row(3, 1, "procedure", "procedures/deploy-staging.md", **card),
            row(4, 1, "knowledge", "knowledge/a.md", **card),
            row(5, 1, "procedure", "procedures/qa-round.md"),  # a pin: not learning
            row(6, 1, "procedure", "procedures/gone.md", created=True, run="card-ffffffff"),
            {"id": "u-1", "t": self.now - 0.5 * DAY, "verb": "undo", "of": "w-6"},
            row(7, 0.2, "procedure", "procedures/old-flow.md", run="auto-5c1d9e02", **auto),
            row(9, 0.3, "procedure", "procedures/replayed.md", actor="auto", run="auto-00000000"),
            row(8, 9, "procedure", "procedures/older.md", created=True),
        ]
        self.state_file("writes.jsonl", "".join(json.dumps(r) + "\n" for r in rows))


class Collect(LearnCase):
    def test_nothing_recorded_is_zero_not_unavailable(self) -> None:
        got = self.data()["learning"]
        self.assertEqual(got["procedures"]["items"], [])
        self.assertEqual(got["safety"], {"refused": 0, "unsaved_claims": 0})
        self.assertEqual((got["learned"]["procedures"], got["learned"]["run"]), (0, ""))
        ids = [r["id"] for r in self.data()["health"]["rows"]]
        self.assertIn("safety", ids)
        self.assertNotIn("procedures", ids)

    def test_procedures_review_first_and_private_left_out(self) -> None:
        self.populate()
        block = self.data()["learning"]["procedures"]
        self.assertEqual(
            [(r["slug"], r["state"]) for r in block["items"]],
            [("release-tag", "review"), ("deploy-staging", "active"), ("qa-round", "stale")],
        )
        self.assertEqual(
            (block["archived"], block["skills"], block["review"], block["stale"]), (1, 1, 1, 1)
        )
        rows = {r["slug"]: r for r in block["items"]}
        self.assertEqual((rows["deploy-staging"]["ok"], rows["release-tag"]["failed"]), (4, 2))
        self.assertIn(rows["qa-round"]["idle_days"], (39, 40))
        self.assertEqual(block["missing"], {"deploy-staging": ["flyctl"]})

    def test_rows_come_through_the_cmd_source(self) -> None:
        self.populate()
        slugs = [r["slug"] for r in cmd.procedure_rows(config.load(self.sb.env))]
        self.assertNotIn("secret-one", slugs)
        self.assertIn("old-flow", slugs)

    def test_learned_this_week(self) -> None:
        self.write_log()
        self.assertEqual(
            self.data()["learning"]["learned"],
            {
                "procedures": 2,
                "archived": 1,
                "run": "card-0af90127",
                "archive_run": "auto-5c1d9e02",
            },
        )

    def test_write_safety_counts_seven_days(self) -> None:
        rows = [{"t": self.now - a * DAY, "verb": "knowledge add", "code": "cap"} for a in (1, 9)]
        self.state_file("refusals.jsonl", "".join(json.dumps(r) + "\n" for r in rows) + "junk\n")
        self.state_file("refusals.jsonl.1", json.dumps({"t": self.now - 2 * DAY}) + "\n")
        claim = {"ev": "unsaved_claim", "t": self.now - 60}
        quoted = {"ev": "stop", "msg": '"unsaved_claim"', "t": self.now - 50}
        self.state_file("ledgers/s1.jsonl", json.dumps(claim) + "\n" + json.dumps(quoted) + "\n")
        old = self.state_file("ledgers/s0.jsonl", json.dumps(claim) + "\n")
        os.utime(old, (self.now - 9 * DAY, self.now - 9 * DAY))
        self.assertEqual(
            learning.safety(self.sb.state, self.now), {"refused": 2, "unsaved_claims": 1}
        )

    def test_a_broken_source_degrades_its_own_block(self) -> None:
        def boom() -> list:
            raise ValueError("bad vault")

        src = self.sources()
        src.procedures = boom
        from juno.core import dashboard_collect, dashboard_html

        data = dashboard_collect.collect(src, self.now)
        self.assertIn("ValueError", data["learning"]["procedures"]["unavailable"])
        self.assertEqual(data["learning"]["safety"]["refused"], 0)
        rows = {r["id"]: r["level"] for r in data["health"]["rows"]}
        self.assertEqual(rows["procedures"], "na")
        self.assertIn("<h1>", dashboard_html.render(data, src.t))


class Page(LearnCase):
    def test_empty_state_is_the_tile_and_no_card(self) -> None:
        page = self.page()
        self.assertIn("No procedures yet: /juno:learn saves one", page)
        self.assertNotIn('class="prows"', page)
        self.assertNotIn("<h2>Procedures<", page)
        self.assertNotIn("Recall over time", page)
        self.assertRegex(page, r"<h2>Procedures learned<")
        self.assertEqual(page.count('<article class="tile">'), 3)

    def test_procedures_card_and_health_rows(self) -> None:
        self.populate()
        self.write_log()
        self.state_file("refusals.jsonl", json.dumps({"t": self.now - 60, "code": "cap"}) + "\n")
        before = tree_hash(self.sb.vault), sorted(os.listdir(self.sb.state))
        data = self.data()
        page = self.page(data)
        after = tree_hash(self.sb.vault), sorted(set(os.listdir(self.sb.state)) - {"dashboard"})
        self.assertEqual(after, before)  # read-only with procedures present
        rows = re.findall(r'<li class="prow (\w+)"><b>([\w-]+)</b>', page)
        self.assertEqual(
            rows, [("review", "release-tag"), ("active", "deploy-staging"), ("stale", "qa-round")]
        )
        for text in (
            "1 as skills · 1 in review",
            "1 archived",
            "fix or archive",
            "active · skill · tested · missing here: flyctl",
            "4 ok · 0 failed",
            "1 ok · 2 failed",
            "Learned this week: 2",
            '<code class="cmd">juno undo --run card-0af90127</code>',
            '<code class="cmd">juno undo --run auto-5c1d9e02</code>',
            "1 active · 1 in review · 1 stale · commands missing on this machine: flyctl",
            "1 refused writes · 0 unsaved-claim notices",
            '<code class="cmd">juno procedures list</code>',
        ):
            self.assertIn(text, page)
        self.assertRegex(page, r"stale \((39|40) days\)")
        self.assertNotIn("old-flow", page.split("juno undo")[0])
        self.assertNotIn("secret-one", page)
        levels = {r["id"]: r["level"] for r in data["health"]["rows"]}
        self.assertEqual((levels["procedures"], levels["safety"]), ("yellow", "green"))
        self.assertEqual(data["health"]["verdict"]["level"], "warn")

    def test_recall_with_data_keeps_its_tile_and_card(self) -> None:
        data = self.data()
        data["experiments"]["recall"].update(
            with_evidence=30,
            pack_hits=26,
            recall=0.5,
            pack_recall=0.87,
            wilson_lower=0.33,
            pack_wilson_lower=0.7,
        )
        page = self.page(data)
        self.assertEqual(page.count('<article class="tile">'), 4)
        self.assertLess(page.index("<h2>Recall<"), page.index("<h2>Procedures learned<"))

    def test_idle_experiments_are_one_line_and_usage_is_behind_a_toggle(self) -> None:
        page = self.page()
        self.assertIn(
            "None running · 6 registered: linked, self, next, aa-items, knowledge, pitfalls", page
        )
        self.assertNotIn('class="arms"', page)
        self.assertNotIn("Needs 60 per side", page)
        more = page.split('<details class="more">', 1)[1].split("</details>", 1)[0]
        self.assertIn("Claude Code usage per day", more)
        self.assertIn("5-hour and weekly quota usage is not recorded.", more)
        self.assertNotIn('<details class="more" open', page)

    def test_hostile_slugs_are_escaped(self) -> None:
        evil = '"><img src=x onerror=1>'
        data = self.data()
        row = {"slug": evil, "state": "review", "verified": evil, "missing": [evil], "ok": 1}
        data["learning"]["procedures"] = learning.procedures(lambda: [row])
        data["learning"]["learned"].update(procedures=1, run=evil)
        self.assertNotIn("<img", self.page(data))


class Turkish(LearnCase):
    preset = "tr"

    def test_tr_strings(self) -> None:
        self.populate()
        page = self.page()
        for text in ("<h2>Prosedürler<", "incelemede", "düzelt ya da arşivle", "Yazım güvenliği"):
            self.assertIn(text, page)


if __name__ == "__main__":
    unittest.main()
