"""Phase 4: a fix is a related command, and a flow that repeats across sessions is named."""

import json
import os
import time
import unittest

from juno.adapters import cmdseqio
from juno.core import cmdseq, digest
from tests.test_writegate_cli import Base


class Shapes(unittest.TestCase):
    def test_a_runner_keeps_the_name_of_what_it_runs(self) -> None:
        same = {
            "npm run build-icons": "npm run build-icons",
            "npm run-script test:e2e -- --ci": "npm run test:e2e",
            "npm --prefix web run --silent build": "npm run build",
            "pnpm --filter=web run lint": "pnpm run lint",
            "yarn build:prod": "yarn build:prod",
            "bun run seed": "bun run seed",
            "npm test": "npm test",
            "npm run <script>": "npm run",
            "make -C infra -j 4 e2e V=1": "make e2e",
            "make": "make",
            "just deploy_v2 staging": "just deploy_v2",
            "docker compose -f dev.yml up -d": "docker compose up",
            "docker-compose -p x down": "docker-compose down",
            "docker build -t x .": "docker build",
            "aws --profile ops s3 sync a b": "aws s3 sync",
            "aws s3api put-object --bucket b": "aws s3api put-object",
            "gh pr create --fill": "gh pr create",
            "gh -R acme/web pr merge 12 --squash": "gh pr merge",
            "gh workflow run deploy.yml": "gh workflow run",
            "gh pr <verb>": "gh pr",
            "gh api repos/acme/web/pulls/12": "gh api",
        }
        for command, shape in same.items():
            self.assertEqual(cmdseq.shape(command), shape, command)

    def test_a_program_that_starts_another_is_named_by_what_it_starts(self) -> None:
        for command, shape in {
            "uv run gen.py": "gen.py",
            "uv run -q scripts/gen.py --all": "gen.py",
            "uv run --with x --python 3.12 gen.py": "gen.py",
            "uv run python gen.py": "gen.py",
            "uv run python -m pkg.gen": "pkg.gen",
            "uv run -m pkg.gen": "pkg.gen",
            "python3 -m pkg.gen": "pkg.gen",
            "uv run pytest -q": "pytest",
            "uv tool run ruff check .": "ruff check",
            "uvx ruff@0.6 check .": "ruff check",
            "uv sync": "sync",
            "deno run -A gen.ts": "gen.ts",
            "poetry run gen": "gen",
            "poetry publish": "publish",
            "pipx run pack": "pack",
            "npx --yes prettier@3 --check .": "prettier",
            "npx -p x tsx gen.ts": "gen.ts",
            "bunx pack": "pack",
            "pnpm dlx pack": "pack",
            "npm exec -- pack": "pack",
            "npm run build": "npm run build",
            "yarn build": "yarn build",
            "uv run": "run",
            "npx": "",
        }.items():
            self.assertEqual(cmdseq.shape(command), shape, command)

    def test_two_scripts_of_one_runner_do_not_fix_each_other(self) -> None:
        self.assertFalse(cmdseq.related("npm run lint", "npm run build"))
        self.assertTrue(cmdseq.related("npm run lint", "npm run lint -- --fix"))
        self.assertFalse(cmdseq.related("gh pr create --fill", "gh pr merge 12"))

    def test_a_placeholder_for_the_script_still_names_any(self) -> None:
        self.assertIn("npm run", cmdseq.shapes("cd web && npm run build"))
        self.assertIn("docker compose", cmdseq.shapes("docker compose up"))

    def test_shape_drops_env_sudo_cd_and_arguments(self) -> None:
        self.assertEqual(cmdseq.shape("FOO=1 sudo make deploy-staging V=2"), "make deploy-staging")
        self.assertEqual(cmdseq.shape("cd api && git push origin main"), "git push")
        self.assertEqual(cmdseq.shape("./scripts/smoke.sh --env staging"), "smoke.sh")
        self.assertEqual(cmdseq.shape("pytest tests/unit -x"), "pytest")
        self.assertEqual(cmdseq.shape("python manage.py migrate --noinput"), "manage.py migrate")
        self.assertEqual(cmdseq.shape("python3 -m pytest -q"), "pytest")
        self.assertEqual(cmdseq.shape("python3 - <<'EOF'"), "")
        self.assertEqual(cmdseq.shape("D=$(mktemp -td x)"), "")
        self.assertEqual(cmdseq.shape("{ echo a; } > f"), "")

    def test_related_needs_a_shared_executable_or_path(self) -> None:
        self.assertTrue(cmdseq.related("make test", "make test FOO=1"))
        self.assertTrue(cmdseq.related("python app/main.py", "ruff check app/main.py"))
        self.assertFalse(cmdseq.related("pytest tests/unit", "ls"))
        self.assertFalse(cmdseq.related("ls missing/dir", "ls other"))  # noise is no fix
        self.assertFalse(cmdseq.related("grep -r foo src/", "grep -r bar src/"))
        self.assertFalse(cmdseq.related("juno migrate", "juno uninstall"))
        self.assertFalse(cmdseq.related("cd /w/api && uvx ruff check", "cd /w/api && git branch"))

    def test_fix_pairs_skip_unrelated_commands_between(self) -> None:
        commands = [
            ("pytest tests/a.py", True),
            ("git status", False),
            ("pytest tests/a.py", False),
        ]
        self.assertEqual(cmdseq.fix_pairs(commands), [(0, 2)])
        self.assertEqual(cmdseq.fix_pairs([("pytest", True), ("git status", False)]), [])

    def test_a_failed_look_around_does_not_mask_the_real_failure(self) -> None:
        commands = [("grep x f", True), ("pytest tests/a.py", True), ("pytest tests/a.py", False)]
        self.assertEqual(cmdseq.fix_pairs(commands), [(1, 2)])

    def test_a_look_around_sharing_the_path_is_not_the_fix(self) -> None:
        commands = [
            ("pytest tests/a.py", True),
            ("cat tests/a.py", False),
            ("pytest tests/a.py", False),
        ]
        self.assertEqual(cmdseq.fix_pairs(commands), [(0, 2)])
        self.assertFalse(cmdseq.related(".venv/bin/python a.py", ".venv/bin/python b.py x"))

    def test_chained_and_heredoc_commands_take_their_last_counting_part(self) -> None:
        edit_then_test = "python3 - <<'EOF'\nimport os; print(1)\nEOF\n.venv/bin/ruff check ."
        self.assertEqual(cmdseq.shape(edit_then_test), "ruff check")
        self.assertEqual(
            cmdseq.shape("cd x && ruff format -q . ; ruff check . && mypy --strict juno"), "mypy"
        )
        self.assertEqual(
            cmdseq.shape("cat > t.py <<'EOF'\nls\nEOF\npython -m unittest tests.test_x"), "unittest"
        )

    def test_fix_reach(self) -> None:
        far = [("make build", True)] + [("npm run lint", False)] * 7 + [("make build", False)]
        self.assertEqual(cmdseq.fix_pairs(far), [])
        near = [("make build", True)] + [("git log", False)] * 9 + [("make build", False)]
        self.assertEqual(cmdseq.fix_pairs(near), [(0, 10)])  # look-around does not use up the reach
        self.assertEqual(cmdseq.fix_pairs(far), [])

    def test_flows_need_two_shapes_and_ignore_failures_and_noise(self) -> None:
        run = [
            ("make build", False),
            ("ls", False),
            ("make deploy", False),
            ("curl -s x/health", False),
        ]
        self.assertEqual(len(cmdseq.flows(run)), 1)
        self.assertEqual(cmdseq.flows([("pytest", False)] * 4), {})
        edits = [("python3 - <<'EOF'", False), ("sed -n 1,9p f", False), ("git diff", False)] * 2
        self.assertEqual(cmdseq.flows(edits), {})
        start = next(iter(cmdseq.flows(run).values()))[0]
        self.assertEqual(cmdseq.span(run, start), ["make build", "make deploy", "curl -s x/health"])


class Digest(unittest.TestCase):
    def test_unrelated_next_command_is_not_called_a_fix(self) -> None:
        events = [
            digest.Event("bash", "pytest tests/a.py", True, "E boom"),
            digest.Event("bash", "git status", False),
            digest.Event("bash", "pytest tests/a.py -k x", False),
        ]
        found = digest.moment_candidates(events, [], [], "en")["fix"]
        heredoc = "python3 - <<'EOF'\nassert x\nEOF\nruff check ."
        multi = [digest.Event("bash", " ".join(heredoc.split()), True, "", heredoc)] * 2
        self.assertEqual(digest.moment_candidates(multi, [], [], "en")["fix"], [])  # both failed
        self.assertEqual(len(found), 1)
        self.assertIn("fixed by: $ pytest tests/a.py -k x", found[0][2])


RUN = [("make build", False), ("make deploy-staging", False), ("./scripts/smoke.sh", False)]


class Record(Base):
    def test_second_segment_gets_the_hint_and_no_command_text_is_stored(self) -> None:
        self.assertEqual(cmdseqio.hint(self.cfg, "seg-one", RUN), "")
        hint = cmdseqio.hint(self.cfg, "seg-two", [("make build V=2", False), *RUN[1:]])
        self.assertIn("Repeated flows", hint)
        self.assertIn("$ make build V=2 ; $ make deploy-staging ; $ ./scripts/smoke.sh", hint)
        self.assertIn("(also in 1 other sessions)", hint)
        loop = [
            ("make build", False),
            ("make deploy-staging", False),
            ("./scripts/smoke.sh", False),
        ] * 3
        cmdseqio.hint(self.cfg, "seg-three", loop)
        self.assertEqual(cmdseqio.hint(self.cfg, "seg-four", loop).count("\n- "), 1)
        with open(cmdseqio.path(self.cfg), encoding="utf-8") as handle:
            self.assertNotIn("make", handle.read())

    def test_the_same_segment_again_is_not_a_repeat_and_old_rows_drop(self) -> None:
        cmdseqio.hint(self.cfg, "seg-one", RUN)
        self.assertEqual(cmdseqio.hint(self.cfg, "seg-one", RUN), "")
        cmdseqio.hint(
            self.cfg,
            "seg-one",
            [("npm ci", False), ("npm run build", False), ("npm publish", False)],
        )
        with open(cmdseqio.path(self.cfg), encoding="utf-8") as handle:
            self.assertEqual(len(json.loads(handle.read())["keys"]), 2)  # merged, not replaced
        old = {"sid": "seg-old", "t": time.time() - 40 * 86400, "keys": list(cmdseq.flows(RUN))}
        with open(cmdseqio.path(self.cfg), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(old) + "\n")
        self.assertEqual(cmdseqio.hint(self.cfg, "seg-one", RUN), "")
        with open(cmdseqio.path(self.cfg), encoding="utf-8") as handle:
            self.assertNotIn("seg-old", handle.read())
        self.assertEqual(oct(os.stat(cmdseqio.path(self.cfg)).st_mode & 0o777), "0o600")


if __name__ == "__main__":
    unittest.main()
