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
