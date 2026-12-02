import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from juno import config
from juno.adapters import ledgerio, repos, rootshint
from juno.cmd import init
from tests.support import SandboxCase
from tests.support.hooks import SID, git


class Base(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.projects = os.path.join(self.sb.root, "claude-projects")
        self.sb.env["JUNO_CLAUDE_PROJECTS"] = self.projects
        self.assertEqual(self.sb.cli("init", *self.sb.install_args())[0], 0)

    @property
    def cfg(self) -> config.Config:
        return config.load(dict(self.sb.env))

    def repo(self, *parts: str) -> str:
        path = os.path.join(self.sb.home, *parts)
        os.makedirs(path)
        git(path, "init", "-q")
        return path

    def transcript(self, name: str, *cwds: str, extra: str = "") -> None:
        directory = os.path.join(self.projects, "slug-" + name)
        os.makedirs(directory, exist_ok=True)
        rows = [{"type": "summary"}, *({"type": "user", "cwd": c} for c in cwds)]
        with open(os.path.join(directory, name + ".jsonl"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(r) for r in rows) + extra + "\n")


class Discover(Base):
    def test_transcript_cwds_propose_their_parent(self) -> None:
        a, b = self.repo("work", "a"), self.repo("work", "b")
        os.makedirs(os.path.join(a, "src"))
        self.transcript("one", os.path.join(a, "src"))
        self.transcript("two", b)
        disc = repos.discover(self.cfg)
        self.assertEqual([p.root for p in disc.proposals], [os.path.join(self.sb.home, "work")])
        self.assertEqual(sorted(disc.outside), sorted([a, b]))

    def test_extra_git_folders_under_the_root_are_counted(self) -> None:
        self.repo("work", "a")
        self.repo("work", "other")
        self.transcript("one", os.path.join(self.sb.home, "work", "a"))
        self.assertEqual(repos.discover(self.cfg).proposals[0].extra, 1)

    def test_scratch_vault_state_claude_dir_and_non_git_add_nothing(self) -> None:
        scratch = tempfile.mkdtemp(prefix="juno-scratch-")
        self.addCleanup(shutil.rmtree, scratch, ignore_errors=True)
        git(scratch, "init", "-q")
        claude = os.path.join(self.sb.home, ".claude", "plugins", "x")
        os.makedirs(claude)
        git(claude, "init", "-q")
        plain = os.path.join(self.sb.home, "plain", "folder")
        os.makedirs(plain)
        self.transcript("one", scratch, self.sb.vault, self.sb.state, claude, plain)
        disc = repos.discover(self.cfg)
        self.assertEqual((disc.outside, disc.proposals), ((), ()))

    def test_a_repo_under_an_existing_root_or_excluded_adds_nothing(self) -> None:
        inside = self.repo("projects", "app")
        skipped = self.repo("work", "skipme")
        with open(self.sb.config, "a", encoding="utf-8") as handle:
            handle.write('\n[repos]\nexclude = ["skipme"]\n')
        self.transcript("one", inside, skipped)
        self.assertEqual(repos.discover(self.cfg).outside, ())

    def test_a_linked_worktree_resolves_to_its_main_worktree(self) -> None:
        main = self.repo("work", "app")
        git(
            main,
            "-c",
            "user.email=a@b.c",
            "-c",
            "user.name=n",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "x",
        )
        wt = os.path.join(self.sb.home, "elsewhere", "app-wt")
        os.makedirs(os.path.dirname(wt))
        git(main, "worktree", "add", "-q", wt)
        self.transcript("one", wt)
        disc = repos.discover(self.cfg)
        self.assertEqual(disc.outside, (main,))
        self.assertEqual([p.root for p in disc.proposals], [os.path.dirname(main)])

    def test_ledger_cwds_are_a_source(self) -> None:
        a = self.repo("work", "a")
        ledgerio.append(self.cfg, SID, {"ev": "start", "cwd": a, "repos": []})
        self.assertEqual(repos.discover(self.cfg).outside, (a,))

    def test_old_transcripts_and_late_lines_are_ignored(self) -> None:
        a = self.repo("work", "a")
        self.transcript("late", extra="\n" * 60 + json.dumps({"cwd": a}))
        self.assertEqual(repos.discover(self.cfg).outside, ())
        self.transcript("old", a)
        path = os.path.join(self.projects, "slug-old", "old.jsonl")
        os.utime(path, (1, 1))
        self.assertEqual(repos.discover(self.cfg).outside, ())

    def test_home_is_never_a_proposed_root(self) -> None:
        a = self.repo("alpha")
        self.repo("beta")
        self.transcript("one", a)
        disc = repos.discover(self.cfg)
        self.assertEqual(disc.proposals, ())
        self.assertEqual((disc.home_repos, disc.home_git), ((a,), 2))
        note = rootshint.home_note(disc)
        self.assertIn("1 session repos sit directly in your home folder", note)
        self.assertIn("all 2 git folders", note)
        self.assertIn("[repos] exclude", note)


class InitQuestion(Base):
    def run_init(self, answer: str | None, *extra: str, tty: bool = True) -> tuple[str, list[str]]:
        asked: list[str] = []

        def fake_input(question: str) -> str:
            asked.append(question)
            if "[repos] roots" in question:
                if answer is None:
                    raise EOFError
                return answer
            return ""

        with (
            mock.patch.object(init, "interactive", return_value=tty),
            mock.patch("builtins.input", fake_input),
        ):
            code, out = self.sb.cli("init", *self.sb.install_args(), *extra)
        self.assertEqual(code, 0, out)
        return out, [q for q in asked if "[repos] roots" in q]

    def config_text(self) -> str:
        with open(self.sb.config, encoding="utf-8") as handle:
            return handle.read()

    def setUp(self) -> None:
        super().setUp()
        self.a = self.repo("work", "a")
        self.repo("work", "b")
        self.transcript("one", self.a)
        self.root = os.path.join(self.sb.home, "work")

    def test_yes_writes_only_the_roots_key(self) -> None:
        before = self.config_text()
        _, asked = self.run_init("")
        self.assertEqual(len(asked), 1)
        self.assertIn("Sessions ran in 1 git repos under ~/work", asked[0])
        self.assertIn("the root also covers 1 other git folders", asked[0])
        self.assertIn('Set [repos] roots = ["~/work"]? [Y/n]', asked[0])
        after = self.config_text()
        added = [x for x in after.splitlines() if x and x not in before.splitlines()]
        self.assertEqual(added, ["[repos]", 'roots = ["~/work"]'])
        self.assertEqual([x for x in before.splitlines() if x not in after.splitlines()], [])
        self.assertEqual(self.cfg.repo_roots(), [self.root])

    def test_existing_roots_that_exist_stay_first(self) -> None:
        existing = os.path.join(self.sb.home, "projects")
        os.makedirs(existing)
        self.run_init("y")
        self.assertEqual(self.cfg.get_list("repos", "roots"), ["~/projects", "~/work"])

    def test_other_keys_of_the_repos_table_are_kept(self) -> None:
        with open(self.sb.config, "a", encoding="utf-8") as handle:
            handle.write('\n[repos]\nroots = [\n  "~/old",\n]\nexclude = ["x"]\n')
        self.run_init("y")
        self.assertEqual(self.cfg.get_list("repos", "exclude"), ["x"])
        self.assertEqual(self.cfg.get_list("repos", "roots"), ["~/work"])

    def test_no_and_eof_write_nothing_and_print_the_line(self) -> None:
        for answer in ("n", None):
            before = self.config_text()
            os.path.exists(os.path.join(self.sb.state, "roots-asked")) and os.unlink(
                os.path.join(self.sb.state, "roots-asked")
            )
            out, asked = self.run_init(answer)
            self.assertEqual(len(asked), 1)
            self.assertEqual(self.config_text(), before)
            self.assertIn('[repos] roots = ["~/work"]', out)

    def test_same_candidate_set_is_asked_once(self) -> None:
        self.assertEqual(len(self.run_init("n")[1]), 1)
        self.assertEqual(self.run_init("n")[1], [])
        self.repo("other", "c")
        self.transcript("two", os.path.join(self.sb.home, "other", "c"))
        self.assertEqual(len(self.run_init("n")[1]), 1)

    def test_dry_run_no_tty_and_env_override_ask_nothing(self) -> None:
        before = self.config_text()
        out, asked = self.run_init("y", "--dry-run")
        self.assertEqual(asked, [])
        self.assertIn('[repos] roots = ["~/work"]', out)
        out, asked = self.run_init("y", tty=False)
        self.assertEqual(asked, [])
        self.assertIn('[repos] roots = ["~/work"]', out)
        self.sb.env["JUNO_REPO_ROOTS"] = os.path.join(self.sb.home, "elsewhere")
        out, asked = self.run_init("y")
        self.assertEqual(asked, [])
        self.assertNotIn("[repos] roots", out)
        self.assertEqual(self.config_text(), before)
        self.assertFalse(os.path.exists(os.path.join(self.sb.state, "roots-asked")))

    def test_home_repos_print_the_home_line_and_never_ask_for_home(self) -> None:
        self.transcript("home", self.repo("juno-x"))
        out, asked = self.run_init("y")
        self.assertIn("directly in your home folder", out)
        self.assertNotIn('"~"', "".join(asked).replace('roots = ["~"] ', ""))
        self.assertNotIn('roots = ["~"', self.config_text())


if __name__ == "__main__":
    unittest.main()
