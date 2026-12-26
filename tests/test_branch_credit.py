"""Which branch a push, a pull request, a commit or a changed file counts for (#118): the one the
command names, and none when that is not certain."""

import os
import unittest
from typing import Any

from tests.support.hooks import git
from tests.test_branch_ticket import STAY, WORK, BranchCase


class NamedBranch(BranchCase):
    """The credit goes to the branch the command names, not to the one that is checked out."""

    def credits(self, command: str, **fields: Any) -> list[str | None]:
        self.bash(command, **fields)
        row = self.last()
        return [t for key in ("commits", "changes") for _, t in row.get(key, [])]

    def check(self, cases: dict[str, list[str | None]], **fields: Any) -> None:
        for command, want in cases.items():
            with self.subTest(command):
                self.assertEqual(self.credits(command, **fields), want)

    def test_a_push_counts_for_the_source_of_its_refspec(self) -> None:
        other = f"feature/{WORK}"
        self.check(
            {
                "git push": [STAY],
                "git push -u origin HEAD": [STAY],
                f"git push origin HEAD:{other}": [STAY],
                'git push -u origin "$(git branch --show-current)"': [STAY],
                f"git push -u origin {other}": [WORK],
                f"git push --force-with-lease origin +{other}:refs/heads/x": [WORK],
                f"git push origin refs/heads/{other}": [WORK],
                f"B={other}; git push -o ci.skip origin $B": [WORK],
                f"git push origin HEAD {other}": [STAY, WORK],
                "git push origin main": [None],
                "git push origin $BRANCH": [],
            },
            cwd=self.main,
        )

    def test_a_delete_tags_all_branches_and_a_dry_run_count_for_no_ticket(self) -> None:
        self.check(
            {
                command: []
                for command in (
                    f"git push origin --delete feature/{WORK}",
                    f"git push -d origin feature/{WORK}",
                    f"git push origin :feature/{STAY}",
                    "git push --tags",
                    "git push origin tag v1",
                    "git push origin refs/tags/v1",
                    "git push --all origin",
                    "git push --mirror",
                    "git push -n",
                    "git push -fn origin HEAD",
                )
            },
            cwd=self.main,
        )

    def test_a_pull_request_counts_for_its_head(self) -> None:
        other = f"feature/{WORK}"
        self.check(
            {
                "gh pr create --fill": [STAY],
                f"gh pr create --base {other} --title x": [STAY],
                f"gh pr create --title 'x' --body '--head {other}'": [STAY],
                f"gh pr create --head {other} --fill": [WORK],
                f"gh pr create -H someone:{other}": [WORK],
                f"gh pr create --head={other}": [WORK],
                "gh pr create -R other/repo --fill": [],
                "gh pr create --repo=other/repo": [],
                "gh -R other/repo pr create": [],
                "gh pr create --dry-run": [],
            },
            cwd=self.main,
        )

    def test_the_checked_out_branch_by_its_name_is_the_checkout(self) -> None:
        tree = os.path.join(self.sb.root, "trees", f"alpha-{WORK}")
        os.makedirs(os.path.dirname(tree))
        git(self.main, "worktree", "add", "-q", "-b", "wip", tree)
        self.check(
            {"git push": [WORK], "git push -u origin wip": [WORK], "git push origin main": [None]},
            cwd=tree,
        )

    def test_a_command_with_an_open_quote_credits_no_push(self) -> None:
        self.check(
            {f"git push origin feature/{WORK} 'x": [], "git commit -m 'x": [STAY]}, cwd=self.main
        )

    def test_the_card_goes_to_the_pushed_branch(self) -> None:
        self.bash(f"git push -u origin feature/{WORK}", cwd=self.main)
        self.assertEqual(self.target()["key"], WORK)

    def test_only_a_folder_that_is_certain_is_followed(self) -> None:
        tree, main = self.worktree(), self.main
        unknown = [
            f"cd {tree} || cd {main}; git commit -m x",
            f"if [ -d {tree} ]; then cd {tree}; else cd {main}; fi; git commit -m x",
            f"case y in x) cd {tree};; esac; git commit -m x",
            f"while false; do cd {tree}; done; git commit -m x",
            f"for i in 1; do cd {tree}; done; git commit -m x",
            f"[ -d {tree} ] && cd {tree}; git commit -m x",
            f"d={main}; read d <<< {tree}; git -C $d commit -m x",
            f"d={main}; [ -d {tree} ] && d={tree}; git -C $d commit -m x",
            f"d={main}; for d in {tree}; do git -C $d commit -m x; done",
            f"export GIT_DIR=$(git -C {tree} rev-parse --git-dir); git commit -m x",
            f"CDPATH={os.path.dirname(tree)} cd alpha-wt; git commit -m x",
            f"cd {tree}/nowhere; git commit -m x",
        ]
        self.check({command: [] for command in unknown}, cwd=main)
        self.check(
            {
                f"cd {tree} || exit 1; git commit -m x": [WORK],
                f"if true; then echo a; fi; cd {tree} && git commit -m x": [WORK],
                f"cd {tree} & git commit -m x": [STAY],
                f"cd {tree} | cat; cd {main}; git commit -m x": [STAY],
                f"f() {{ cd {tree}; git commit -m x; }}; echo": [],
                f"f() {{ cd {tree}; git commit -m x; }}; f": [WORK],
                f"GIT_DIR={tree}/.git git commit -m x": [WORK],
                f"git --git-dir {tree}/.git --work-tree {tree} commit -m x": [WORK],
                f"env -C {tree} git commit -m x": [WORK],
            },
            cwd=main,
        )

    def test_the_folder_of_the_hook_may_be_the_one_after_the_command(self) -> None:
        tree = self.worktree()
        self.check(
            {
                f"git commit -m x && cd {tree}": [],
                f"cd {self.work} && ls; git -C {self.main} commit -m x; cd {tree}": [STAY],
                f"cd {tree} && git commit -m x": [WORK],
                f"git commit -m x; (cd {self.main} && ls)": [WORK],
            },
            cwd=tree,
        )
        os.makedirs(os.path.join(tree, "sub"))
        self.check({"git commit -m x; cd sub": [WORK]}, cwd=os.path.join(tree, "sub"))

    def test_a_by_product_in_the_checkout_is_no_work(self) -> None:
        self.write_in(".gitignore", "*.log\nbuild/\n")
        self.write_in("kept.txt", "a\n")
        git(self.main, "add", ".gitignore", "kept.txt")
        self.write_in("scratch.txt", "a\n")
        self.check(
            {
                "npm test > test.log": [],
                "npm test > result.txt": [],
                "make 2>&1 | tee out.txt": [],
                "echo x > debug.log": [],
                "echo x > build/a.txt": [],
                "rm -rf .pytest_cache": [],
                "rm scratch.txt": [],
                "find . -name '*.pyc' -delete": [],
                "echo x > .git/info/exclude": [],
                "python3 gen.py > kept.txt": [STAY],
                "rm kept.txt": [STAY],
                "sed -i '' 's/a/b/' kept.txt": [STAY],
                "cat > new.py <<'E'\nx = 1\nE": [STAY],
                "cp kept.txt copy.txt": [STAY],
                "git rm kept.txt": [STAY],
                "rm scratch.txt out.log kept.txt": [STAY],
                "npm test > a.log; echo x > debug.log; echo x > üç.py": [STAY],
            },
            cwd=self.main,
        )

    def write_in(self, name: str, text: str) -> None:
        with open(os.path.join(self.main, name), "w", encoding="utf-8") as handle:
            handle.write(text)

    def test_a_branch_renamed_after_the_commit_gets_no_credit(self) -> None:
        git(self.main, "branch", "-m", f"feature/{WORK}")
        self.check({f"git commit -m x; git branch -m feature/{WORK}": [None]}, cwd=self.main)


if __name__ == "__main__":
    unittest.main()
