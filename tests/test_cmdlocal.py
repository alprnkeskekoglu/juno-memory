"""#133: only a command known to stay on this machine may go into a script."""

import unittest

from juno.core import cmdlocal


def scripted(code: str) -> bool:
    argv = cmdlocal.simple(code)
    return bool(argv) and cmdlocal.allowed(argv)


class Allowed(unittest.TestCase):
    def test_what_reads_checks_or_builds_here(self) -> None:
        for code in (
            "shasum -a 256 dist/page.html", "stat page.html", "git diff --stat", "git status",
            "ruff check .", "ruff format --check .", "python3 -m unittest tests.test_a",
            "python3 -m pytest -q", ".venv/bin/ruff check .", "node_modules/.bin/eslint src",
            "make lint", "make lint test", "./.venv/bin/pytest -q", "npm run build", "npm test", "cargo test",
            "find . -name '*.py'", 'grep -rn "a b" src', "test -f page.html", "mypy --strict juno", "make -s -j4 lint", "python3 -m json.tool a.json", "git log --oneline -5",
            "pytest --tb=short -q tests", "openssl dgst -sha256 a", "go test ./...", "prettier --check src",
        ):  # fmt: skip
            self.assertTrue(scripted(code), code)

    def test_what_writes_outside_deletes_or_is_unknown_stays_a_step(self) -> None:
        for code in (
            "git push", "git push origin main", "gh pr create --fill", "curl -X POST a.example",
            "curl -d x=1 a.example", "curl a.example", "rm build", "rm -rf build", "kubectl apply -f a.yml",
            "terraform apply", "npm publish", "npm run deploy", "npm run release", "aws s3 cp a s3://b",
            "docker push a", "docker build .", "make deploy", "make", "make lint deploy",
            "python deploy.py", "python3 tool.py check", "python3 -c 'x'", "python3",
            "python3 -m http.server", "git -C x push", "git -C x status", "git -c alias.status='!x' status",
            "env X=1 git push", "env make lint", "sudo make lint", "X=1 make lint", "npx eslint src",
            "make lint SHELL=/tmp/x", "make -C ../other lint", "make lint -C../other", "make lint -sC ../x", "x/.venv/bin/ruff check", "make -f x.mk lint", "just -f x lint",
            "find . -delete", "find . -name a -exec rm x +", "find . -execdir x", "sed -i s/a/b/ f",
            "sed -n 1p f", "scp a jane@host.example:b", "rsync -a a b", "ssh host ls", "tail -f log",
            "bash x.sh", "./lint", "scripts/test", "/tmp/bin/ruff check .", "tee a", "cp a b", "mv a b",
            "git diff --output=x", "git log --ext-diff", "rg --pre=x a", "go run .", "go test -exec x",
            "cargo publish", "git commit -m x", "git clean -fd", "git branch -D x", "ffprobe https://a.example/b",
            "xargs rm", "npm run build -- --publish", "npm test -- x", "pytest --pastebin=all",
            "python3 -m pytest --pastebin=all", "git diff --outp=x", "tsc -w", "mypy --install-types", "identify a",
            "make lint --eval=x", "make lint --ev=x", "cargo test --config a", "ffprobe -o a.py b", "ffprobe -report a", "ffprobe -i http:h/x", "ffprobe a", "mediainfo --LogFile=x a",
            "mypy @opts.txt", "pytest @opts.txt", "tsc --noEmit @opts.txt", "ruff check @opts.txt", "pylint a",
            "pylint --output-format=json:a.py b", "ruff check --output-format=json", "cat http:h/x",
            "cat tcp:h:80", "cat async:http:h/x", "ruff check --select=@a", "jq -n env", "tsc", "tsc a.ts",
            "vitest", "vitest init browser", "vitest bench", "vitest run --reporter=x", "unittest x",
            "python3 -m unittest deploy", "pytest deploy.py", "pytest --junitxml=x", "pytest --basetemp=src",
            "cargo test -- --nocapture", "just -s lint", "grep -rf a b", "file -bC", "diff -l a b", "du --files0-from=x",
            "eslint --format=x a", "eslint -o x a", "prettier --config=x a", "black --config x a", "git show HEAD:a",
            "tail -5f log", "just --justfile=x.just lint", "just --shell=prog lint",
            "just --working-directory=../o lint", "make '-Elint:;x' lint", "go vet -vettool=x",
            "python3 -m json.tool a b", "go build -o x", "openssl dgst -out x y", "prettier --plugin=x a",
            "eslint --rulesdir x a", "eslint -c x a", "pytest -p x", "pytest -o addopts=x", "mypy --config-file x",
            "pylint --init-hook=x a", "pylint --load-plugins=x a", "jest --globalSetup=x", "flake8 --output-file=x",
            "cargo test --target-dir x", "go build -overlay x", "git diff --no-index a b", "git log --unknown", "eval x", "source x", "unknown-tool a", "ruff clean", "openssl enc a", "jest --force",
        ):  # fmt: skip
            self.assertFalse(scripted(code), code)

    def test_a_path_through_the_parent_folder_and_a_device_stay_a_step(self) -> None:
        for code in (
            "pytest tests/../evil.py", "pytest test_x/../../evil.py", "wc -c ../a", "cat a/..",
            "ls ..", "python3 -m unittest tests/../evil.py", "diff a b/../c", "ruff check ..",
            "git diff --stat ../x", "rg --glob=../x a", "cat /dev/zero", "head -c 5 /dev/random",
        ):  # fmt: skip
            self.assertFalse(scripted(code), code)
        for code in ("git log main..HEAD", "git diff a...b", "wc -c a..b", "diff a /dev/null"):
            self.assertTrue(scripted(code), code)

    def test_a_device_in_any_spelling_stays_a_step(self) -> None:
        for path in (
            "//dev/zero",
            "/./dev/zero",
            "/DEV/zero",
            "/dev//zero",
            "//./Dev/./random",
            "/dev",
        ):
            self.assertFalse(scripted(f"cat {path}"), path)
            self.assertFalse(scripted(f"grep --include={path} -r x a"), path)
        for path in ("/dev/null", "//dev/./null", "/devel/a", "dev/zero", "/opt/dev/a"):
            self.assertTrue(scripted(f"cat {path}"), path)

    def test_what_loads_code_takes_no_absolute_path(self) -> None:
        for code in (
            "pytest /tmp/x/tests", "python3 -m pytest /tmp/tests/a.py", "pytest '~/x/tests'",
            "python3 -m unittest /tmp/test_a.py", ".venv/bin/pytest -q /tests", "eslint /tmp/a.js",
            "prettier --check /tmp/a", "jest /tmp/a", "vitest run /tmp/a", "pytest --tb=/x tests",
        ):  # fmt: skip
            self.assertFalse(scripted(code), code)
        for code in ("wc -c /tmp/a", "ruff check /tmp/a", "pytest tests/a.py", "eslint src/a.js"):
            self.assertTrue(scripted(code), code)

    def test_a_test_is_named_so_as_a_whole(self) -> None:
        for code in (
            "python3 -m pytest x.test/evil.py", "pytest my.tests/a.py", "pytest latest/evil.py",
            "pytest test_x/evil.py", "pytest discover", "pytest contest.py", "pytest x.test",
            "python3 -m unittest x.test/evil.py", "python3 -m unittest discover evil",
        ):  # fmt: skip
            self.assertFalse(scripted(code), code)
        for code in (
            "pytest tests/unit/a.py", "pytest src/tests", "pytest src/test_a.py::T::test_b",
            "pytest a_test.py", "pytest __tests__/a.py", "python3 -m unittest pkg.tests.test_a.T",
            "python3 -m unittest discover", "python3 -m unittest discover tests",
        ):  # fmt: skip
            self.assertTrue(scripted(code), code)

    def test_a_flag_of_tsc_is_not_turned_off(self) -> None:
        for code in ("tsc --noEmit false", "tsc --noEmit --strict False", "tsc --noEmit a.ts true"):
            self.assertFalse(scripted(code), code)
        self.assertTrue(scripted("tsc --noEmit a.ts"))


class Simple(unittest.TestCase):
    def test_a_command_that_needs_a_shell_has_no_arguments(self) -> None:
        for code in (
            "cat a | wc -l", "ls > a", "wc -l < a", "ls && ls", "ls ; ls", "ls &", "ls *.py", "ls a?",
            "ls $HOME", 'ls "$HOME"', "ls $(pwd)", "ls `pwd`", 'ls "`pwd`"', "ls ~/a", "ls {a,b}",
            "X=1 ls", "ls 'a", "ls a\\ b", "ls\nls", "", "  ", "(ls)", "ls # a", "! ls",
        ):  # fmt: skip
            self.assertEqual(cmdlocal.simple(code), [], code)

    def test_quotes_keep_what_a_shell_would_not_touch(self) -> None:
        self.assertEqual(cmdlocal.simple("grep 'a|b $x' \"c d\""), ["grep", "a|b $x", "c d"])


if __name__ == "__main__":
    unittest.main()
