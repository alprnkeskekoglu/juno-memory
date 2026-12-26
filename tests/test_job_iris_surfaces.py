"""The iris-learn job against the rest of Juno: real undo, session injection and doctor."""

import json
import os
from typing import Any
from unittest import mock

from juno import config
from juno.adapters import index, recall
from juno.cmd import job
from juno.core import migrate
from tests.support.hooks import HookCase
from tests.support.write import WriteCase

VERIFY = '#!/bin/sh\ncase "$1" in ok*) exit 0 ;; *) exit 1 ;; esac\n'
MARK = "Zebracaptions"


def iris_config(root: str, config_path: str) -> None:
    verify = os.path.join(root, "verify.sh")
    with open(verify, "w", encoding="utf-8") as handle:
        handle.write(VERIFY)
    os.chmod(verify, 0o755)
    with open(config_path, "a", encoding="utf-8") as handle:
        handle.write(f'\n[iris]\nlearn = "daily"\nverify_cmd = ["{verify}"]\n')


def add(text: str, ref: str = "ok-1") -> dict[str, Any]:
    return {"op": "add", "topic": "channel-demo", "text": text, "ref": ref}


class Undo(WriteCase):
    def setUp(self) -> None:
        super().setUp()
        iris_config(self.sb.root, self.sb.config)
        job.apply_mode(self.job_cfg(), "daily")

    def job_cfg(self) -> config.Config:
        return config.load(dict(self.sb.env))

    def test_undo_run_restores_newest_first_and_the_created_file_goes(self) -> None:
        job.execute(self.job_cfg(), "r1", [add("Cold opens beat question hooks here")])
        job.execute(self.job_cfg(), "r2", [add("Kinetic captions held attention well")])
        code, out = self.juno("undo", "--run", "r2")
        self.assertEqual(code, 0, out)
        text = self.get("knowledge/channel-demo.md")
        self.assertNotIn("Kinetic captions", text)
        self.assertIn("Cold opens", text)
        code, out = self.juno("undo", "--run", "r1")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.get("knowledge/channel-demo.md"), "")

    def test_a_later_run_locks_the_run_that_created_the_file(self) -> None:
        job.execute(self.job_cfg(), "r1", [add("Cold opens beat question hooks here")])
        job.execute(self.job_cfg(), "r2", [add("Kinetic captions held attention well")])
        code, _ = self.juno("undo", "--run", "r1")
        self.assertNotEqual(code, 0)
        self.assertIn("Cold opens", self.get("knowledge/channel-demo.md"))

    def test_undo_of_a_forget_run_brings_the_line_back(self) -> None:
        job.execute(self.job_cfg(), "r1", [add("Cold opens beat question hooks here")])
        lines = self.get("knowledge/channel-demo.md").splitlines()
        number = next(i for i, x in enumerate(lines, 1) if "Cold opens" in x)
        row = {"op": "forget", "topic": "channel-demo", "line": number, "was": "Cold opens"}
        job.execute(self.job_cfg(), "r2", [{**row, "ref": "ok-2"}])
        self.assertNotIn("Cold opens", self.get("knowledge/channel-demo.md"))
        code, out = self.juno("undo", "--run", "r2")
        self.assertEqual(code, 0, out)
        self.assertIn("Cold opens", self.get("knowledge/channel-demo.md"))

    def test_the_last_line_takes_the_file_and_the_run_may_start_a_new_one(self) -> None:
        rel = "knowledge/channel-demo.md"
        job.execute(self.job_cfg(), "r1", [add("Cold opens beat question hooks here")])
        before = self.get(rel)
        number = next(i for i, x in enumerate(before.splitlines(), 1) if "Cold opens" in x)
        row = {"op": "forget", "topic": "channel-demo", "line": number, "was": "Cold opens"}
        found = job.execute(
            self.job_cfg(),
            "r2",
            [
                {**row, "ref": "ok-2"},
                {**row, "ref": "ok-2"},
                add("Kinetic captions held attention well"),
            ],
        )
        self.assertEqual([i["status"] for i in found["items"]], ["written", "refused", "written"])
        self.assertIn("is not in the vault", found["items"][1]["reason"])
        self.assertIn("visibility: private", self.get(rel))
        self.assertNotIn("Cold opens", self.get(rel))
        code, out = self.juno("undo", "--run", "r2")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.get(rel), before)


class Sessions(HookCase):
    TICKETS = False

    def setUp(self) -> None:
        super().setUp()
        self.before = self.doctor_problems()
        iris_config(self.sb.root, self.sb.config)
        job.apply_mode(config.load(dict(self.sb.env)), "daily")
        result = job.execute(
            config.load(dict(self.sb.env)),
            "r1",
            [add(f"{MARK} kept viewers past the first three seconds (gözlem)")],
        )
        self.assertEqual(result["written"], 1, result)

    def doctor_problems(self) -> set[tuple[str, str]]:
        from juno import cli

        with mock.patch("sys.stdout") as out:
            cli.main(["doctor", "--json", *self.sb.install_args()], self.env)
        raw = "".join(str(c.args[0]) for c in out.write.call_args_list)
        rows = json.loads(raw)
        items = rows.get("checks", rows) if isinstance(rows, dict) else rows
        return {
            (str(r.get("status")), str(r.get("check") or r.get("name")))
            for r in items
            if isinstance(r, dict) and r.get("status") in ("WARN", "FAIL")
        }

    def test_core_stays_rules_and_the_private_lesson_stays_out(self) -> None:
        out = self.hook("session_start", self.payload("SessionStart", source="startup"))
        context = self.context(out)
        self.assertIn(migrate.IRIS_MARK, context)
        self.assertNotIn(MARK, context)

    def test_a_prompt_naming_the_lesson_does_not_pull_it_in(self) -> None:
        self.write(
            "knowledge/control.md",
            f"---\ntopic: control\n---\n# control\n\n- {MARK} control line is shared\n",
        )
        cfg = config.load(self.env)
        index.sync(cfg)
        prompt = f"what did we decide before about {MARK} on channel-demo?"
        text = recall.block(cfg, prompt, 4000)
        self.assertIn("knowledge/control.md", text)  # recall works ...
        self.assertNotIn("channel-demo.md", text)  # ... and skips the private file
        out = self.hook("user_prompt_submit", self.payload("UserPromptSubmit", prompt=prompt))
        self.assertIn("knowledge/control.md", self.context(out))
        self.assertNotIn("kept viewers", self.context(out))

    def test_doctor_reports_no_new_problem(self) -> None:
        self.assertEqual(self.doctor_problems() - self.before, set())


class Offer(WriteCase):
    def test_init_asks_only_when_iris_is_installed(self) -> None:
        iris_config(self.sb.root, self.sb.config)
        with open(self.sb.config, encoding="utf-8") as handle:
            text = handle.read().replace('learn = "daily"\n', "")
        with open(self.sb.config, "w", encoding="utf-8") as handle:
            handle.write(text)
        cfg = config.load(dict(self.sb.env, PATH="/usr/bin:/bin"))
        with mock.patch("builtins.input") as asked:
            job.offer(cfg, True)
        asked.assert_not_called()
        bindir = os.path.join(self.sb.root, "irisbin")
        os.makedirs(bindir)
        fake = os.path.join(bindir, "iris")
        with open(fake, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\nexit 0\n")
        os.chmod(fake, 0o755)
        cfg = config.load(dict(self.sb.env, PATH=bindir + ":/usr/bin:/bin"))
        with mock.patch("builtins.input", return_value="weekly"), mock.patch("sys.stdout"):
            job.offer(cfg, True)
        self.assertEqual(config.load(dict(self.sb.env)).get_str("iris", "learn"), "weekly")
        self.assertTrue(migrate.iris_has_exception(self.get("core.md")))
        with mock.patch("builtins.input") as asked:
            job.offer(config.load(dict(self.sb.env, PATH=bindir)), True)
        asked.assert_not_called()
