import os

from juno import config
from juno.adapters import knownrepos, repos
from tests.support import SandboxCase
from tests.support.hooks import git


class AutoDetect(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.assertEqual(self.sb.cli("init", *self.sb.install_args())[0], 0)

    @property
    def cfg(self) -> config.Config:
        return config.load(dict(self.sb.env))

    def repo(self, *parts: str) -> str:
        path = os.path.join(self.sb.home, *parts)
        os.makedirs(path)
        git(path, "init", "-q")
        return path

    def test_no_roots_configured_still_finds_the_repo(self) -> None:
        a = self.repo("work", "a")
        self.assertEqual(self.cfg.repo_roots(), [])
        self.assertEqual(repos.detect_repo(self.cfg, a), ("a", a))
        self.assertEqual(repos.repo_dir(self.cfg, "a"), a)

    def test_the_record_is_name_to_main_worktree_with_a_stamp(self) -> None:
        a = self.repo("work", "a")
        repos.detect_repo(self.cfg, os.path.join(a, "x.py"))
        row = knownrepos.read(self.cfg)["a"]
        self.assertEqual(row["path"], a)
        self.assertIsInstance(row["seen"], int)

    def test_a_repo_directly_in_home_is_a_repo_but_home_is_not(self) -> None:
        a = self.repo("juno-memory")
        git(self.sb.home, "init", "-q")
        self.assertEqual(repos.detect_repo(self.cfg, a), ("juno-memory", a))
        self.assertIsNone(repos.detect_repo(self.cfg, self.sb.home))
        self.assertIsNone(repos.detect_repo(self.cfg, os.path.join(self.sb.home, "loose.txt")))

    def test_record_is_not_rewritten_within_a_day(self) -> None:
        a = self.repo("work", "a")
        knownrepos.record(self.cfg, "a", a, now=1000.0)
        knownrepos.record(self.cfg, "a", a, now=2000.0)
        self.assertEqual(knownrepos.read(self.cfg)["a"]["seen"], 1000)
        knownrepos.record(self.cfg, "a", a, now=1000.0 + knownrepos.REFRESH_SECONDS + 1)
        self.assertGreater(knownrepos.read(self.cfg)["a"]["seen"], 1000)  # type: ignore[operator]

    def test_a_recorded_repo_whose_folder_is_gone_resolves_to_nothing(self) -> None:
        knownrepos.record(self.cfg, "ghost", os.path.join(self.sb.home, "ghost"))
        self.assertIsNone(repos.repo_dir(self.cfg, "ghost"))


class ScratchRepos(AutoDetect):
    """#66: scratch clones and worktrees under home are not recorded; gone ones are pruned."""

    def set_ignore(self, *globs: str) -> None:
        path = self.sb.config
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        line = "ignore_paths = [%s]\n" % ", ".join(f'"{g}"' for g in globs)
        text = (
            text.replace("[repos]\n", "[repos]\n" + line, 1)
            if "[repos]\n" in text
            else (text + "\n[repos]\n" + line)
        )
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def test_ignore_paths_glob_skips_a_worktree_folder(self) -> None:
        self.set_ignore("**/_worktrees/**")
        svc = self.repo("x", "_worktrees", "svc")
        self.assertIsNone(repos.detect_repo(self.cfg, svc))
        self.assertEqual(knownrepos.read(self.cfg), {})

    def test_ignore_paths_with_a_home_glob(self) -> None:
        self.set_ignore("~/tools/**")
        svc = self.repo("tools", "svc")
        self.assertIsNone(repos.detect_repo(self.cfg, svc))
        other = self.repo("work", "svc")
        self.assertEqual(repos.detect_repo(self.cfg, other), ("svc", other))

    def test_a_clone_under_a_dot_folder_in_home_is_scratch(self) -> None:
        clone = self.repo(".scan-src.ab12", "repo")
        self.assertIsNone(repos.detect_repo(self.cfg, clone))
        self.assertEqual(knownrepos.read(self.cfg), {})

    def test_a_real_repo_is_still_recorded(self) -> None:
        self.set_ignore("**/_worktrees/**")
        svc = self.repo("projects-x", "svc")
        self.assertEqual(repos.detect_repo(self.cfg, svc), ("svc", svc))
        self.assertIn("svc", knownrepos.read(self.cfg))

    def test_prune_drops_a_gone_repo_and_logs_it(self) -> None:
        import shutil

        a = self.repo("work", "a")
        b = self.repo("work", "b")
        repos.detect_repo(self.cfg, a)
        repos.detect_repo(self.cfg, b)
        shutil.rmtree(b)
        self.assertEqual(knownrepos.prune(self.cfg), ["b"])
        self.assertEqual(sorted(knownrepos.read(self.cfg)), ["a"])
        self.assertEqual([r["name"] for r in knownrepos.pruned(self.cfg, 0)], ["b"])
        self.assertEqual(knownrepos.prune(self.cfg), [])

    def test_session_start_prune_clears_the_doctor_warning(self) -> None:
        from juno.adapters import prune
        from juno.cmd import doctor_health

        knownrepos.record(self.cfg, "repo", os.path.join(self.sb.home, ".scan-src.x", "repo"))
        self.assertEqual(doctor_health.repo_root_checks(self.cfg)[0][0], "WARN")
        prune.prune_state(self.cfg)
        checks = doctor_health.repo_root_checks(self.cfg)
        self.assertEqual([c[0] for c in checks], ["INFO"])
        self.assertIn("1 auto-detected repos dropped", checks[0][2])
