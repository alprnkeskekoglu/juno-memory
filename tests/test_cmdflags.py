"""The flags that make a command only look, or do more: one table, with a direction (#72, #133)."""

import unittest

from juno.core import cmdflags, cmdseq, procearn


def flags(command: str) -> cmdflags.Flags:
    (tokens,) = cmdseq.parts(command)
    return cmdflags.of(tokens)


class Table(unittest.TestCase):
    def test_a_flag_that_only_looks(self) -> None:
        for command in (
            "helm upgrade app --dry-run", "kubectl apply -f a.yml --dry-run=client",
            "ruff format --check .", "make -n deploy", "rsync -avn a b", "git push -n origin main",
            "git clean -nd", "tool sync --plan", "tool sync --diff", "tool sync --no-act",
        ):  # fmt: skip
            self.assertTrue(flags(command).dry, command)
        for command in (
            "kubectl apply -f a.yml --dry-run=none", "head -n 3 a", "git commit -n -m x",
            "git log -n 3", "tool -n 3", "make deploy",
        ):  # fmt: skip
            self.assertFalse(flags(command).dry, command)

    def test_a_flag_that_does_more(self) -> None:
        for command, kinds in {
            "git push --force origin main": {"force"},
            "git -C web push -f": {"force"},
            "git push origin +main": {"force"},
            "git push origin :old": {"delete"},
            "git push --force-with-lease": {"force-with-lease"},
            "git push --delete origin old": {"delete"},
            "git commit -n -m x": {"no-verify"},
            "git commit --no-verify -m x": {"no-verify"},
            "git reset --hard": {"hard"},
            "git fetch --prune": {"prune"},
            "rm -rf build": {"force", "recursive"},
            "aws s3 rm s3://bucket --recursive": {"recursive"},
            "apt-get install -y jq": {"yes"},
            "tool deploy --yes": {"yes"},
            "terraform apply -auto-approve": {"yes"},
            "git push --mirror backup": {"mirror"},
            "gh pr merge 12 --admin": {"admin"},
            "find . -name x -delete": {"delete"},
            "find . -name x -exec rm": {"exec"},
            "uv run --with x tool deploy --force": {"force"},
            "tool deploy --force=false": set(),
            "make -f other.mk": set(),
            "kubectl delete -f a.yml": set(),
            "tar -xf a.tar": set(),
        }.items():
            self.assertEqual(flags(command).force, kinds, command)


class Direction(unittest.TestCase):
    def change(self, old: str, new: str) -> int:
        """Steps changed when the second of two steps runs `new` instead of `old`."""
        last = procearn.entry({"t": 1.0, "sha": "a"}, ["Run `make lint`", f"Run `{old}`"])
        found = procearn.compare(last, ["Lint: `make lint`", f"Run `{new}`"])
        assert found
        return found.size

    def test_a_look_around_that_deletes_and_a_wider_push_are_other_steps(self) -> None:
        for old, new in (
            ("find . -name x -print", "find . -name x -delete"),
            ("find . -name x", "find . -name x -exec rm"),
            ("git push", "git push --mirror"),
            ("gh pr merge 12", "gh pr merge 12 --admin"),
        ):
            self.assertEqual(self.change(old, new), 1, new)
            self.assertEqual(self.change(new, new), 0, new)

    def test_only_a_riskier_command_is_another_step(self) -> None:
        for safe, risky in (
            ("helm upgrade app --dry-run", "helm upgrade app"),
            ("kubectl apply -f a.yml --dry-run=client", "kubectl apply -f a.yml --dry-run=none"),
            ("make -n deploy", "make deploy"),
            ("git push origin main", "git push --force origin main"),
            ("git push origin main", "git push origin +main"),
            ("git push --force-with-lease", "git push --force"),
            ("git commit -m x", "git commit -n -m x"),
            ("aws s3 rm s3://b/a", "aws s3 rm s3://b --recursive"),
            ("rm build/a.txt", "rm -rf build/a.txt"),
        ):
            self.assertEqual(self.change(safe, risky), 1, risky)
        for risky, safe in (
            ("helm upgrade app", "helm upgrade app --dry-run"),
            ("git push --force origin main", "git push origin main"),
            ("rm -rf build/a.txt", "rm build/a.txt"),
            ("tool sync --check", "tool sync --dry-run"),
            ("tool sync --out dist/a -v", "tool sync --out dist/b"),
        ):
            self.assertEqual(self.change(risky, safe), 0, safe)

    def test_what_is_removed_is_part_of_the_step(self) -> None:
        self.assertEqual(self.change("rm -rf ./build", "rm -rf ./"), 1)
        self.assertEqual(self.change("make x && rm -rf dist", "make x && rm -rf src"), 1)


if __name__ == "__main__":
    unittest.main()
