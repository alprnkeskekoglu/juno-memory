import json

from juno.adapters import writelog
from tests.support.write import WriteCase

OTHER = "aaaa1111-0000-0000-0000-000000000000"


class Writes(WriteCase):
    def record(self, wid: str, sid: str, t: float, rel: str, new: str, **extra: object) -> None:
        writelog.append(
            self.cfg,
            {
                "id": wid,
                "sid": sid,
                "t": t,
                "verb": "knowledge",
                "file": rel,
                "hunks": [[0, [], [new]]],
                **extra,
            },
        )

    def seed(self) -> None:
        self.put("knowledge/open.md", "---\ntitle: o\n---\nbody\n")
        self.put("notes/secret.md", "---\nvisibility: private\n---\nbody\n")
        self.record("w-00000001", OTHER, 1000.0, "knowledge/open.md", "- older fact here")
        self.record("w-00000002", self.sid, 2000.0, "knowledge/open.md", "- open fact " + "x" * 120)
        self.record("w-00000003", self.sid, 3000.0, "notes/secret.md", "- private words")
        writelog.append(
            self.cfg,
            {"id": "w-00000004", "sid": self.sid, "t": 4000.0, "verb": "undo", "file": "x.md"}
            | {"of": "w-00000002"},
        )

    def test_lists_newest_first_with_ids_and_hides_private_notes(self) -> None:
        self.seed()
        code, out = self.juno("writes")
        self.assertEqual(code, 0)
        ids = [line.split()[0] for line in out.splitlines()[1:]]
        self.assertEqual(ids, ["w-00000004", "w-00000003", "w-00000002", "w-00000001"])
        self.assertIn("juno undo <id>", out)
        self.assertNotIn("secret", out)
        self.assertNotIn("private words", out)
        self.assertIn("(private note)", out)
        self.assertIn("w-00000002", [x for x in out.splitlines() if "(undone)" in x][0])
        self.assertIn("...", out)

    def test_session_and_last_pick_one_session(self) -> None:
        self.seed()
        for argv in (("--session", self.sid), ("--session", self.sid[:8]), ("--last",)):
            rows = json.loads(self.juno("writes", *argv, "--json")[1])["writes"]
            self.assertEqual([r["id"] for r in rows], ["w-00000004", "w-00000003", "w-00000002"])
        rows = json.loads(self.juno("writes", "--session", OTHER, "--json")[1])["writes"]
        self.assertEqual([r["id"] for r in rows], ["w-00000001"])

    def test_json_hides_private_path_and_text(self) -> None:
        self.seed()
        rows = json.loads(self.juno("writes", "--json")[1])["writes"]
        private = next(r for r in rows if r["id"] == "w-00000003")
        self.assertEqual((private["file"], private["text"]), ("(private note)", ""))
        self.assertEqual(rows[0]["verb"], "undo")

    def test_empty_log_and_bad_arguments(self) -> None:
        self.assertEqual(self.juno("writes"), (0, "no writes recorded\n"))
        self.assertEqual(self.juno("writes", "--limit", "0")[0], 2)
        with self.assertRaises(SystemExit):
            self.juno("writes", "--last", "--session", "x")

    def test_limit_caps_the_rows(self) -> None:
        self.seed()
        rows = json.loads(self.juno("writes", "--limit", "2", "--json")[1])["writes"]
        self.assertEqual(len(rows), 2)
