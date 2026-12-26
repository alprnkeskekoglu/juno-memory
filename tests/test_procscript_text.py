"""#133: which steps of a procedure a script may take, and the script that is written for them."""

import json
import os
import re
import signal
import subprocess
import sys
import time
import unittest
from unittest import mock

from juno.core import procscript

STEPS = [
    "Edit `page.html` and ask for a look",
    "Export the page with `tool.py export`",
    "Check its size with `wc -c <page file>`",
    "Checksum: `shasum -a 256 <page file>`",
    "Compare with `diff <page file> build/last.html`",
    "Push it: `git push origin main`",
]
LOCAL = ["Run `wc -c <page file>`", "Run `cat <page file>`", "Run `diff <page file> last.html`"]
RAN = [
    "python3 tool.py export", "wc -c {0}", "shasum -a 256 {0}", "diff {0} build/last.html",
    "git push origin main",
]  # fmt: skip


def span_of(steps: list[str] = STEPS) -> procscript.Span:
    return procscript.windows(steps)[0]


class Marked(unittest.TestCase):
    """Which procedures are scriptable, from the runs alone."""

    def rows(self, *runs: list[str], steps: list[str] = STEPS) -> list[dict[str, object]]:
        return [
            {"outcome": "ok", "fixed": procscript.fixed_marks(steps, [(c, False) for c in ran])}
            for ran in runs
        ]

    def named(self, *files: str) -> list[list[str]]:
        return [[c.format(f) for c in RAN] for f in files]

    def test_three_clean_runs_that_differ_in_the_placeholders_name_the_steps(self) -> None:
        found = procscript.scriptable(
            STEPS, self.rows(*self.named("a.html", "b.html", "'c d.html'"))
        )
        assert found
        self.assertEqual((found.first, found.last), (3, 5))

    def test_a_run_that_differs_in_step_four_is_no_repeat(self) -> None:
        for other in ("shasum -a 512 a.html", "shasum a.html", "cd web && shasum -a 256 a.html",
                      "shasum -a 256 a.html > sum.txt"):  # fmt: skip
            runs = self.named("a.html", "b.html", "c.html")
            runs[1][2] = other
            self.assertIsNone(procscript.scriptable(STEPS, self.rows(*runs)), other)

    def test_two_runs_or_two_steps_are_too_few(self) -> None:
        self.assertIsNone(procscript.scriptable(STEPS, self.rows(*self.named("a", "b"))))
        rows = self.rows(*self.named("a", "b", "c"), steps=STEPS[:4])
        self.assertIsNone(procscript.scriptable(STEPS[:4], rows))

    def test_only_the_last_three_clean_runs_count(self) -> None:
        old = self.rows(["wc -c a"])
        failed = [{"outcome": "failed"}, {"outcome": "ok"}]  # the latter from before #133
        rows = [*old, *self.rows(*self.named("a", "b", "c")), *failed]
        self.assertTrue(procscript.scriptable(STEPS, rows))
        self.assertIsNone(procscript.scriptable(STEPS, [*rows, *old]))

    def test_a_chain_is_the_same_commands(self) -> None:
        chain = ["wc -c a && shasum -a 256 a 2>&1", "echo x; diff a build/last.html"]
        self.assertTrue(procscript.scriptable(STEPS, self.rows(chain, chain, chain)))

    def test_what_hid_the_exit_code_or_ran_elsewhere_is_not_the_step(self) -> None:
        lint = procscript.command_of("Do `make lint`")
        assert lint
        for raw in ("(cd web; make lint)", "(cd web; make lint; make build)", "cd web; make lint",
                    "cd web && make lint", "make lint | tail -5", "make lint | tail", "make lint || true",
                    "make lint &", "make lint; echo done", "make lint\necho done", "env -C web make lint",
                    "if cd web; then make lint; fi", "{ cd web\nmake lint\n}", "export CI=1 && make lint", "make lint && ls || true", "make lint && ls; ls", "make lint && ls | wc -l",
                    "CI=1 make lint", "make lint > log", "for d in a b; do cd $d\nmake lint\ndone"):  # fmt: skip
            self.assertFalse(procscript.fits(lint, raw), raw)
        for raw in ("make lint", "make lint;", "make lint\n", "make lint 2>&1", "make lint && echo ok",
                    "ls && make lint", "ls; make lint", "echo 'a; b' && make lint"):  # fmt: skip
            self.assertTrue(procscript.fits(lint, raw), raw)

    def test_one_name_has_one_value_in_a_command_and_in_a_run(self) -> None:
        same = [
            "Size: `wc -c <file>`",
            "Sum: `shasum -a 256 <file>`",
            "Compare: `diff <file> <file>`",
        ]
        two = [f"wc -c a{n}|shasum -a 256 b{n}|diff a{n} b{n}".split("|") for n in "123"]
        self.assertIsNone(procscript.scriptable(same, self.rows(*two, steps=same)))
        across = [*same[:2], "Lines: `wc -l <file>`"]
        for third, found in (("wc -l a", False), ("wc -l b", False)):
            ran = ["wc -c a", "shasum -a 256 b", third]
            rows = self.rows(ran, ran, ran, steps=across)
            self.assertIs(procscript.scriptable(across, rows) is not None, found)
        loop = ["wc -c a", "wc -c b", "shasum -a 256 c", "shasum -a 256 b", "wc -l b", "wc -l a"]
        self.assertTrue(procscript.scriptable(across, self.rows(loop, loop, loop, steps=across)))

    def test_many_values_do_not_take_long_to_compare(self) -> None:
        steps = [f"Size: `wc -c <a{n}> <a{n + 1}>`" for n in range(10)]
        ran = [(f"wc -c f{i} g{j}", False) for i in range(30) for j in range(30)]
        procscript.fixed_marks(steps, ran)

    def test_a_failed_command_is_no_clean_step(self) -> None:
        self.assertEqual(procscript.fixed_marks(STEPS, [("wc -c a", True)]), [])

    def test_an_edited_step_must_run_three_times_again(self) -> None:
        rows = self.rows(*self.named("a", "b", "c"))
        moved = [
            "Pull the branch",
            *STEPS[:3],
            "Sum it up: `shasum -a 256 <page file>`",
            *STEPS[4:],
        ]
        found = procscript.scriptable(moved, rows)
        assert found
        self.assertEqual((found.first, found.last), (4, 6))  # other words, another place
        other = [*STEPS[:3], "Checksum: `shasum -a 512 <page file>`", *STEPS[4:]]
        self.assertIsNone(procscript.scriptable(other, rows))

    def test_steps_that_push_post_deploy_or_delete_are_never_in_it(self) -> None:
        for command in ("git push", "gh pr create", "curl -X POST a.example", "curl -d x a.example",
                        "rm a", "kubectl apply -f a.yml", "terraform apply", "npm publish",
                        "aws s3 cp a s3://b", "docker push a", "make deploy", "python deploy.py",
                        "git -C x push", "env X=1 git push", "find . -delete", "sed -i s/a/b/ f",
                        "wc -c a | tee b", "wc -c *.html", "wc -c $(ls)", "wc -c a && wc -c b"):  # fmt: skip
            steps = [*STEPS[2:4], f"Then `{command}`", *STEPS[2:4]]
            self.assertEqual(procscript.windows(steps), [], command)

    def test_text_that_is_more_than_a_plain_label_keeps_the_step_out(self) -> None:
        for step in (
            "Kullan\u0131c\u0131 onay verirse derle: `make build`", "After sign-off: `make build`",
            "Only for a release: `make build`", "Optional: `make build`", "Onayl\u0131ysa: `make build`",
            "Once approved: `make build`", "Never on a Friday: `make build`", "Skip on CI: `make build`",
            "`wc -c a`: the number must be under 16000000", "`wc -c a`, then stop", "`wc -c a` (twice)",
            "Run it 2 times: `wc -c a`", "Run it, print it: `wc -c a`", "Run it? `wc -c a`",
            "Run it - `wc -c a`", "If the size changed, run `wc -c a`", "Run `wc -c a` and wait",
            "Choose the variant, then `make build`", "Read the page", "Run `wc -c a` or `wc -l a`",
            "Run the build of the project and the test: `make build`",
        ):  # fmt: skip
            self.assertTrue(procscript.held(step), step)
        for step in ("`make build`", "Run `make build`.", "Build and test it: `make build`",
                     "Check its size with `wc -c a`", "Compare with the last one: `diff a b`"):  # fmt: skip
            self.assertEqual(procscript.held(step), "", step)

    def test_a_step_with_more_lines_stays_and_loses_none(self) -> None:
        body = "## Steps\n\n1. `wc a`\n2. `wc b`\n3. `wc c`\n4. `wc d`{}\n\nLinks: [[page]]\n\n## Pitfalls\n- x\n"
        for more in ("\n   Wait for the review first", "\nthen look at it", "\n\n   - and a note"):
            steps = procscript.steps_of(body.format(more))
            self.assertEqual([(w.first, w.last) for w in procscript.windows(steps)], [(1, 3)], more)
            shown = procscript.in_skill(body.format(more), procscript.windows(steps)[0], "page")
            self.assertIn("4. `wc d`" + more, shown)
            self.assertIn("   - step 2: `wc b`", shown)
        whole = procscript.windows(procscript.steps_of(body.format("")))[0]
        self.assertEqual((whole.first, whole.last), (1, 4))
        shown = procscript.in_skill(body.format(""), whole, "page")
        self.assertTrue(
            shown.endswith("   - step 4: `wc d`\n\nLinks: [[page]]\n\n## Pitfalls\n- x\n"), shown
        )

    def test_whatever_stands_between_two_steps_ends_the_script_there(self) -> None:
        said = "If the size is over 2 MB, stop and ask the user."
        for more in (f"{said}\n", f"\n\n\t{said}\n", f"   - {said}\n\n"):
            body = f"## Steps\n\n1. `wc a`\n2. `wc b`\n3. `wc c`\n{more}4. `wc d`\n5. `wc e`\n6. `wc f`\n"
            steps = procscript.steps_of(body)
            self.assertEqual(len(steps), 6)
            self.assertEqual([(w.first, w.last) for w in procscript.windows(steps)], [(4, 6)], more)
            shown = procscript.in_skill(body, procscript.windows(steps)[0], "page")
            self.assertIn(f"3. `wc c`\n{more}4. Steps 4 to 6 run", shown)

    def test_a_value_may_not_change_which_file_is_a_test(self) -> None:
        for code in ("pytest test_<x>.py", "pytest <x>", "python3 -m unittest tests.<x>"):
            self.assertTrue(procscript.held(f"Test: `{code}`"), code)
        self.assertEqual(procscript.held("Test: `pytest tests/<x>`"), "")

    def test_a_placeholder_for_the_program_or_named_help_is_not_scripted(self) -> None:
        for step in (
            "Run `<tool> a`",
            "Run `wc -c <help>`",
            "Run `find . -<what>`",
            "Run `find . --<a>-b`",
        ):
            self.assertIsNone(procscript.command_of(step))


class Script(unittest.TestCase):
    """The generated file, really run."""

    def setUp(self) -> None:
        import tempfile

        folder = tempfile.TemporaryDirectory(prefix="juno test ")
        self.addCleanup(folder.cleanup)
        self.dir = folder.name

    def run_it(self, steps: list[str], *argv: str, **env: str) -> tuple[int, dict[str, object]]:
        path = os.path.join(self.dir, "page.py")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(procscript.text_of(span_of(steps)))
        done = subprocess.run(
            [sys.executable, path, *argv], cwd=self.dir, capture_output=True, text=True,
            env={**os.environ, **env}, check=False,
        )  # fmt: skip
        self.assertEqual(done.stderr, "")
        self.assertEqual(len(done.stdout.splitlines()), 1)
        found = json.loads(done.stdout)
        said = procscript.said(done.stdout, done.returncode != 0)
        self.assertEqual((said.ok, said.reason), (found["ok"], found.get("reason", "")))
        return done.returncode, found

    def page(self, name: str = "a b;$(touch hacked).html", text: str = "hello\n") -> str:
        for path in (name, "last.html"):
            with open(os.path.join(self.dir, path), "w", encoding="utf-8") as handle:
                handle.write(text)
        return name

    def test_it_runs_the_steps_and_a_value_never_meets_a_shell(self) -> None:
        code, found = self.run_it(LOCAL, "--page-file", self.page())
        self.assertEqual((code, found["ok"]), (0, True))
        self.assertEqual(found["output"][1:], ["hello\n", ""])  # type: ignore[index]
        self.assertNotIn("hacked", " ".join(os.listdir(self.dir)).replace(self.page(), ""))

    def test_a_command_that_fails_is_numbered_and_stops_the_rest(self) -> None:
        name = self.page("a.html")
        with open(os.path.join(self.dir, "last.html"), "w", encoding="utf-8") as handle:
            handle.write("other\n")
        code, found = self.run_it(LOCAL, "--page-file", name)
        self.assertEqual(
            (code, found["reason"], found["command"]), (1, "command 3 exited with 1", 3)
        )
        self.assertEqual(found["argv"], ["diff", "a.html", "last.html"])

    def test_a_missing_tool_is_named_before_anything_runs(self) -> None:
        code, found = self.run_it(LOCAL, "--page-file", "a", PATH="/nowhere")
        self.assertEqual((code, found), (1, {"ok": False, "reason": "missing tool: wc"}))

    def test_bad_arguments_are_a_reason_too(self) -> None:
        for argv in (
            (),
            ("--page-file", ""),
            ("--page-file=-rf",),
            ("--page-file=https://a.example/b",),
            ("--page-file", "@opts.txt"),
            ("--page-file", "tcp:a.example:80"),
            ("--page-file", "../a.html"),
            ("--page-file", "a/../../b"),
            ("--page-file", ".."),
            *(("--page-file", f) for f in ("/dev/zero", "//dev/zero", "/./dev/zero", "/DEV//zero")),
            ("--other", "x"),
            ("--page", "a"),
        ):
            code, found = self.run_it(LOCAL, *argv)
            self.assertEqual((code, found["reason"]), (1, "bad arguments"), argv)

    def test_a_value_that_only_the_command_makes_harmful_is_refused(self) -> None:
        self.page("a.html")
        for command, value in (
            ("wc -c .<f>", "./a"), ("tsc --noEmit <f>", "false"),
            ("node_modules/.bin/tsc --noEmit <f>", "TRUE"), ("pytest tests/<f>", "../evil.py"),
            ("pytest <f>/tests", "/tmp/evil"), ("python3 -m unittest <f>/test_a.py", "/tmp"),
            ("pytest <f>/tests", "~/evil"), ("pytest tests/<f>", "/tmp"), ("wc .<f>", "/x/..")
        ):  # fmt: skip
            code, found = self.run_it([f"Run `{command}`", *["Run `ls`"] * 2], "--f", value)
            self.assertEqual((code, found["reason"]), (1, "bad arguments"), command)

    def test_a_command_that_does_not_end_is_stopped_and_numbered(self) -> None:
        self.page("a.html")
        os.mkfifo(os.path.join(self.dir, "pipe"))
        with mock.patch.object(procscript, "LIMIT", 1):
            code, found = self.run_it(["Run `ls`", "Run `cat <f>`", "Run `ls`"], "--f", "pipe")
        self.assertEqual(code, 1)
        self.assertEqual(found["reason"], "command 2 ran longer than 1 seconds")
        self.assertEqual((found["command"], found["argv"]), (2, ["cat", "pipe"]))

    def test_a_command_that_looks_may_take_an_absolute_path(self) -> None:
        self.page("a.html")
        path = os.path.join(self.dir, "a.html")
        self.assertEqual(self.run_it(LOCAL, "--page-file", path)[0], 0)

    CHILD = "lint:\n\t@sleep 61.{0} & echo $$! > child; sleep 61.{0}\n"

    def alive(self) -> bool:
        with open(os.path.join(self.dir, "child"), encoding="utf-8") as handle:
            pid = int(handle.read())
        for _ in range(100):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False
            time.sleep(0.02)
        os.kill(pid, signal.SIGKILL)
        return True

    def makefile(self) -> list[str]:
        with open(os.path.join(self.dir, "Makefile"), "w", encoding="utf-8") as handle:
            handle.write(self.CHILD.format(os.getpid()))
        return ["Run `make lint`", "Run `ls`", "Run `ls`"]

    def test_a_command_that_ran_too_long_leaves_no_child(self) -> None:
        for limit in (1, 5, 25):  # a busy machine may need longer to start the child at all
            with mock.patch.object(procscript, "LIMIT", limit):
                _, found = self.run_it(self.makefile())
            self.assertEqual(found["reason"], f"command 1 ran longer than {limit} seconds")
            if os.path.exists(os.path.join(self.dir, "child")):
                break
        self.assertFalse(self.alive())

    def test_nor_does_a_script_that_is_told_to_stop(self) -> None:
        path = os.path.join(self.dir, "page.py")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(procscript.text_of(span_of(self.makefile())))
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            # one that a shell ignores for its background jobs stays ignored in what they start
            old = signal.signal(number, signal.default_int_handler)
            self.addCleanup(signal.signal, number, old)
            child = os.path.join(self.dir, "child")
            if os.path.exists(child):
                os.remove(child)
            with subprocess.Popen(
                [sys.executable, path], cwd=self.dir, stdout=subprocess.PIPE, text=True
            ) as script:
                for _ in range(500):
                    if os.path.exists(child) and os.path.getsize(child):
                        break
                    time.sleep(0.02)
                script.send_signal(number)
                out, _ = script.communicate(timeout=20)
            self.assertFalse(self.alive(), number)
            self.assertEqual(json.loads(out), {"ok": False, "reason": "stopped from outside"})
            said = procscript.said(out, True)  # it says nothing about the steps
            self.assertEqual((said.ok, said.reason, said.command), (False, "no answer", 0))

    def test_it_uses_the_standard_library_and_no_shell(self) -> None:
        text = procscript.text_of(span_of())
        self.assertNotIn("shell", text.replace("in a shell", ""))
        names = set(re.findall(r"^import (\w+)$", text, re.M))
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        compile(text, "page.py", "exec")

    def test_quotes_and_backslashes_of_a_step_are_kept(self) -> None:
        steps = [f"Run `grep 'a\\d\"{q}' f`" for q in ("x", "y", "é{0}")]
        scope: dict[str, object] = {"__name__": "x"}
        exec(procscript.text_of(span_of(steps)), scope)
        self.assertEqual(scope["commands"]({})[2], ["grep", 'a\\d"é{0}', "f"])  # type: ignore[operator]

    def test_an_answer_that_a_formatter_spread_over_lines_is_read(self) -> None:
        good, bad = {"ok": True, "output": []}, {"ok": False, "reason": "missing tool: wc"}
        self.assertEqual(procscript.said(json.dumps(good, indent=4), False), procscript.Said(True))
        said = procscript.said("x\n" + json.dumps(bad, indent=2), False)
        self.assertEqual(said, procscript.Said(False, "missing tool: wc"))

    def test_only_reasons_juno_writes_are_kept(self) -> None:
        for output in ("", "Traceback", '{"ok": false, "reason": "token abc123"}', '{"ok": true}'):
            self.assertEqual(procscript.said(output, True), procscript.Said(False, "no answer"))


if __name__ == "__main__":
    unittest.main()
