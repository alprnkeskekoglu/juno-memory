import json
import os
import stat
import tomllib
import unittest
from unittest import mock

from juno.cmd import init
from juno.core import migrate, shim
from tests.support import SandboxCase, realistic_settings


def tree(root: str) -> dict[str, bytes]:
    found = {}
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in files:
            path = os.path.join(base, name)
            with open(path, "rb") as handle:
                found[os.path.relpath(path, root)] = handle.read()
    return found


class Init(SandboxCase):
    def init(self, *extra: str) -> tuple[int, str]:
        return self.sb.cli("init", *self.sb.install_args(), *extra)

    def test_symlinked_settings_stay_symlink(self) -> None:
        raw = json.dumps(realistic_settings(), indent=2).encode() + b"\n"
        real = os.path.join(self.sb.home, "dotfiles", "settings.json")
        os.makedirs(os.path.dirname(real))
        with open(real, "wb") as handle:
            handle.write(raw)
        os.makedirs(os.path.dirname(self.sb.settings), exist_ok=True)
        os.symlink(real, self.sb.settings)
        code, out = self.init()
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.islink(self.sb.settings))
        with open(real, "rb") as handle:
            self.assertIn(b"additionalDirectories", handle.read())

    def test_settings_edited_after_read_aborts(self) -> None:
        self.sb.write_settings(json.dumps(realistic_settings(), indent=2).encode() + b"\n")
        real_merge = init.settings_merge.merge

        def racing(data: dict, block: dict):  # type: ignore[no-untyped-def]
            self.sb.write_settings(b'{"model": "edited-meanwhile"}\n')
            return real_merge(data, block)

        with mock.patch.object(init.settings_merge, "merge", racing):
            code, out = self.init()
        self.assertEqual(code, 2, out)
        self.assertIn("changed while", out)
        self.assertEqual(self.sb.read_settings(), b'{"model": "edited-meanwhile"}\n')

    def test_creates_everything(self) -> None:
        self.sb.write_settings(json.dumps(realistic_settings(), indent=2).encode() + b"\n")
        code, out = self.init()
        self.assertEqual(code, 0, out)
        for line in (
            "interpreter:",
            "config:",
            "state:",
            "vault:",
            "settings:",
            "shim:",
            "plugin:",
        ):
            self.assertIn(line, out)
        with open(self.sb.config, encoding="utf-8") as handle:
            runtime = tomllib.loads(handle.read())["runtime"]
        self.assertTrue(os.access(runtime["python"], os.X_OK))
        self.assertTrue(os.path.isfile(os.path.join(runtime["plugin_root"], "juno", "cli.py")))
        self.assertTrue(os.path.isdir(os.path.join(self.sb.vault, ".git")))
        self.assertEqual(stat.S_IMODE(os.stat(self.sb.state).st_mode), 0o700)
        shim_path = os.path.join(self.sb.bin, "juno")
        self.assertTrue(os.access(shim_path, os.X_OK))
        with open(shim_path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), shim.SHIM)
        settings = json.loads(self.sb.read_settings() or b"")
        self.assertIs(settings["autoMemoryEnabled"], False)
        self.assertIn(self.sb.vault, settings["permissions"]["additionalDirectories"])
        self.assertIn(f"Edit(/{self.sb.vault}/rules/**)", settings["permissions"]["deny"])
        self.assertEqual(settings["hooks"], realistic_settings()["hooks"])

    def test_vault_has_template_content_and_schema(self) -> None:
        self.init()
        with open(os.path.join(self.sb.vault, "juno-brain.toml"), "rb") as handle:
            data = tomllib.load(handle)
        self.assertEqual(data["schema_version"], migrate.CODE_SCHEMA_VERSION)
        self.assertRegex(str(data["created"]), r"^\d{4}-\d{2}-\d{2}$")
        self.assertTrue(os.path.isfile(os.path.join(self.sb.vault, "core.md")))
        self.assertEqual(os.path.getsize(os.path.join(self.sb.vault, "rules", "global.md")), 0)

    def test_idempotent(self) -> None:
        self.init()
        before = (tree(self.sb.vault), self.sb.read_settings())
        with open(os.path.join(self.sb.state, "install-manifest.json"), "rb") as handle:
            manifest = handle.read()
        code, out = self.init()
        self.assertEqual(code, 0)
        self.assertIn("already merged", out)
        self.assertEqual((tree(self.sb.vault), self.sb.read_settings()), before)
        with open(os.path.join(self.sb.state, "install-manifest.json"), "rb") as handle:
            self.assertEqual(handle.read(), manifest)

    def test_never_overwrites_an_existing_vault(self) -> None:
        self.init()
        core = os.path.join(self.sb.vault, "core.md")
        with open(core, "w", encoding="utf-8") as handle:
            handle.write("my own protocol\n")
        os.unlink(os.path.join(self.sb.vault, "protocol", "links.md"))
        code, out = self.init()
        self.assertEqual(code, 0)
        self.assertIn("left untouched", out)
        with open(core, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "my own protocol\n")
        self.assertFalse(os.path.exists(os.path.join(self.sb.vault, "protocol", "links.md")))

    def test_foreign_vault_refused(self) -> None:
        os.makedirs(self.sb.vault)
        with open(os.path.join(self.sb.vault, "core.md"), "w", encoding="utf-8") as handle:
            handle.write("v1 vault\n")
        code, out = self.init()
        self.assertEqual(code, 2)
        self.assertIn("refusing", out)
        self.assertIsNone(self.sb.read_settings())

    def test_empty_vault_dir_is_populated(self) -> None:
        os.makedirs(self.sb.vault)
        self.assertEqual(self.init()[0], 0)
        self.assertTrue(os.path.isfile(os.path.join(self.sb.vault, "core.md")))

    def test_older_schema_points_to_migrate(self) -> None:
        self.init()
        with open(os.path.join(self.sb.vault, "juno-brain.toml"), "w", encoding="utf-8") as handle:
            handle.write("schema_version = 0\n")
        code, out = self.init()
        self.assertEqual(code, 2)
        self.assertIn("juno migrate", out)

    def test_newer_schema_refused(self) -> None:
        self.init()
        with open(os.path.join(self.sb.vault, "juno-brain.toml"), "w", encoding="utf-8") as handle:
            handle.write(f"schema_version = {migrate.CODE_SCHEMA_VERSION + 1}\n")
        self.assertEqual(self.init()[0], 2)

    def test_dry_run_writes_nothing(self) -> None:
        before = set(os.listdir(self.sb.root))
        code, out = self.init("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("would", out)
        self.assertIn('+  "autoMemoryEnabled": false', out)
        self.assertEqual(set(os.listdir(self.sb.root)), before)

    def test_existing_config_keys_are_kept(self) -> None:
        os.makedirs(os.path.dirname(self.sb.config))
        with open(self.sb.config, "w", encoding="utf-8") as handle:
            handle.write("[caps]\ncore_chars = 3000\n")
        self.init()
        with open(self.sb.config, encoding="utf-8") as handle:
            text = handle.read()
        self.assertTrue(text.startswith("[runtime]"))
        self.assertIn("core_chars = 3000", text)

    def test_foreign_shim_is_not_replaced(self) -> None:
        os.makedirs(self.sb.bin)
        target = os.path.join(self.sb.bin, "juno")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("#!/bin/sh\necho mine\n")
        code, out = self.init()
        self.assertEqual(code, 2)
        self.assertIn("not Juno's", out)
        with open(target, encoding="utf-8") as handle:
            self.assertIn("echo mine", handle.read())
        self.assertIn("settings: merged", out)

    def test_non_strict_settings_refused_untouched(self) -> None:
        raw = b'{"model": "opus",}\n'
        self.sb.write_settings(raw)
        code, out = self.init()
        self.assertEqual(code, 2)
        self.assertIn("not strict JSON", out)
        self.assertEqual(self.sb.read_settings(), raw)

    def test_interpreter_below_floor_refused(self) -> None:
        fake = os.path.join(self.sb.root, "py39")
        with open(fake, "w", encoding="utf-8") as handle:
            handle.write('#!/bin/sh\necho "(3, 9)"\n')
        os.chmod(fake, 0o755)
        self.sb.env["JUNO_PYTHON"] = fake
        code, out = self.init()
        self.assertEqual(code, 2)
        self.assertIn("needs Python >= 3.14", out)
        self.assertFalse(os.path.exists(self.sb.config))

    def test_plugin_hint_when_not_installed(self) -> None:
        self.assertIn("claude plugin install juno@juno-local", self.init()[1])

    def test_plugin_detected_when_installed(self) -> None:
        plugins = os.path.join(os.path.dirname(self.sb.settings), "plugins")
        os.makedirs(plugins)
        with open(os.path.join(plugins, "installed_plugins.json"), "w", encoding="utf-8") as handle:
            json.dump({"plugins": {"juno@juno-local": [{"installPath": "/x"}]}}, handle)
        self.assertIn("plugin: juno is installed", self.init()[1])


class StatusBand(SandboxCase):
    CMD = "claude plugin install juno-ui@juno-local"

    def install_plugins(self, *keys: str) -> None:
        plugins = os.path.join(os.path.dirname(self.sb.settings), "plugins")
        os.makedirs(plugins, exist_ok=True)
        with open(os.path.join(plugins, "installed_plugins.json"), "w", encoding="utf-8") as handle:
            json.dump({"plugins": {key: [{"installPath": "/x"}] for key in keys}}, handle)

    def run_init(self, answer: str | None, tty: bool = True) -> tuple[str, list[str]]:
        asked: list[str] = []

        def fake_input(question: str) -> str:
            asked.append(question)
            if "status band" in question:
                if answer is None:
                    raise EOFError
                return answer
            return ""

        with (
            mock.patch.object(init, "interactive", return_value=tty),
            mock.patch("builtins.input", fake_input),
        ):
            code, out = self.sb.cli("init", *self.sb.install_args())
        self.assertEqual(code, 0, out)
        return out, [q for q in asked if "status band" in q]

    def test_already_installed_is_not_asked(self) -> None:
        self.install_plugins("juno@juno-local", "juno-ui@juno-local")
        out, asked = self.run_init("y")
        self.assertEqual(asked, [])
        self.assertIn("status band: juno-ui is installed", out)

    def test_non_interactive_prints_a_hint_only(self) -> None:
        self.install_plugins("juno@juno-local")
        out, asked = self.run_init("y", tty=False)
        self.assertEqual(asked, [])
        self.assertIn(f"status band: optional; install with: {self.CMD}", out)
        self.assertFalse(os.path.exists(os.path.join(self.sb.state, "status-band-asked")))

    def test_non_interactive_hint_carries_the_marketplace_prefix_when_needed(self) -> None:
        out, _ = self.run_init(None, tty=False)
        line = [x for x in out.splitlines() if x.startswith("status band:")][0]
        self.assertIn("claude plugin marketplace add", line)
        self.assertTrue(line.endswith(self.CMD))

    def test_yes_and_empty_print_the_command(self) -> None:
        self.install_plugins("juno@juno-local")
        for answer in ("", "y", "YES"):
            with self.subTest(answer=answer):
                self.setUp()
                self.install_plugins("juno@juno-local")
                out, asked = self.run_init(answer)
                self.assertEqual(len(asked), 1)
                self.assertTrue(asked[0].endswith("[Y/n] "))
                self.assertIn(f"status band: run: {self.CMD}", out)

    def test_yes_before_the_plugin_adds_the_marketplace(self) -> None:
        out, _ = self.run_init("y")
        line = [x for x in out.splitlines() if x.startswith("status band: run:")][0]
        self.assertIn("claude plugin marketplace add", line)
        self.assertTrue(line.endswith(self.CMD))

    def test_no_leaves_it_off(self) -> None:
        out, asked = self.run_init("n")
        self.assertEqual(len(asked), 1)
        self.assertIn(f"status band: left off; install later with {self.CMD}", out)

    def test_eof_counts_as_no(self) -> None:
        out, asked = self.run_init(None)
        self.assertEqual(len(asked), 1)
        self.assertIn("status band: left off", out)
        self.assertTrue(os.path.exists(os.path.join(self.sb.state, "status-band-asked")))

    def test_asked_once(self) -> None:
        self.run_init("n")
        out, asked = self.run_init("y")
        self.assertEqual(asked, [])
        self.assertIn("status band: optional; install with:", out)


if __name__ == "__main__":
    unittest.main()


class InitUnderGitHook(SandboxCase):
    def test_vault_git_ignores_inherited_git_env(self) -> None:
        decoy = os.path.join(self.sb.root, "decoy.git")
        with mock.patch.dict(os.environ, {"GIT_DIR": decoy, "GIT_INDEX_FILE": decoy + "/index"}):
            code, out = self.sb.cli("init", *self.sb.install_args())
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.isdir(os.path.join(self.sb.vault, ".git")))
        self.assertFalse(os.path.exists(decoy))
