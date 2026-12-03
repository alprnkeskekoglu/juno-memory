import argparse
import datetime
import difflib
import json
import os
import re
import sys
import time
from collections.abc import Mapping
from typing import Any

from juno import config, paths
from juno.adapters import fs, interpreter, nativescan, schedule, vault
from juno.cmd import common, import_memory
from juno.cmd.common import say
from juno.core import interp, migrate, settings_merge, shim, tomlio
from juno.core.errors import Refused


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--dry-run", action="store_true", help="show what would change, write nothing"
    )
    common.add_install_options(parser)


def init_config(cfg: config.Config, py: str, root: str, dry: bool) -> bool:
    raw = fs.read_bytes(cfg.path)
    text = raw.decode("utf-8") if raw is not None else ""
    updated = tomlio.set_runtime(text, py, root)
    if updated == text:
        say(f"config: {cfg.path} already current")
        return False
    say(f"config: {'would write' if dry else 'wrote'} [runtime] to {cfg.path}")
    if not dry:
        fs.atomic_write(cfg.path, updated.encode("utf-8"), 0o600)
    return True


def init_vault(cfg: config.Config, dry: bool) -> str | None:
    path = cfg.vault
    state = vault.status(path)
    if state == "foreign":
        return f"vault: {path} exists and has no {vault.TOML_NAME}; refusing to touch it"
    if state == "juno":
        found = vault.schema_version(path)
        code = migrate.CODE_SCHEMA_VERSION
        if found is None or found < migrate.CODE_SCHEMA_VERSION:
            return f"vault: schema {found} is older than {code}; run juno migrate"
        if found > migrate.CODE_SCHEMA_VERSION:
            return f"vault: schema {found} is newer than this Juno ({code}); update Juno"
        say(f"vault: {path} exists (schema {found}); left untouched")
        return None
    if dry:
        say(f"vault: would create {path} from the template")
        return None
    created = datetime.date.today().isoformat()
    skip = frozenset() if cfg.get_list("jira", "prefixes") else TICKET_DIRS
    vault.populate(path, paths.template_dir(), created, skip_dirs=skip)
    git_ok = vault.git_init(path)
    say(f"vault: created {path}" + ("" if git_ok else " (git init failed; run it by hand)"))
    return None


def init_settings(
    cfg: config.Config, settings: str, manifest: dict[str, Any] | None, dry: bool
) -> dict[str, Any]:
    seen = fs.stamp(settings)
    raw = fs.read_bytes(settings)
    data = settings_merge.parse(raw or b"")
    if manifest and manifest.get("settings", {}).get("path") != settings:
        raise ValueError(
            "the install manifest records another settings file; run juno uninstall first"
        )
    block = settings_merge.build_block(cfg.vault, paths.home(cfg.env))
    new, record = settings_merge.merge(data, block)
    if new == data:
        say(f"settings: {settings} already merged")
        return manifest or {}
    indent = settings_merge.detect_indent(raw or b"")
    newline = raw.endswith(b"\n") if raw else True
    new_bytes = settings_merge.dumps(new, indent, newline)
    if dry:
        diff = difflib.unified_diff(
            (raw or b"").decode("utf-8").splitlines(),
            new_bytes.decode("utf-8").splitlines(),
            "settings (before)",
            "settings (after)",
            lineterm="",
        )
        say("settings: would merge:")
        for line in diff:
            say("  " + line)
        return manifest or {}
    updated: dict[str, Any] = dict(manifest) if manifest else {"version": common.MANIFEST_VERSION}
    if manifest and "settings" in manifest:
        record = settings_merge.merge_records(manifest["record"], record)
        info = dict(manifest["settings"])
    else:
        fs.ensure_private_dir(cfg.state)
        backups = os.path.join(cfg.state, "install-backups")
        fs.ensure_private_dir(backups)
        stamp = time.strftime("%Y%m%dT%H%M%S")
        backup = os.path.join(backups, f"settings-{stamp}-{fs.sha256(raw or b'')[:8]}.json")
        fs.atomic_write(backup, raw or b"", 0o600)
        info = {
            "path": settings,
            "existed": raw is not None,
            "original_sha256": fs.sha256(raw or b""),
            "backup": backup,
        }
    mode = None if raw is not None else 0o600
    fs.write_settings(settings, new_bytes, mode, seen, True)
    check = settings_merge.parse(fs.read_bytes(settings) or b"")
    if check != new:
        raise ValueError("settings verification failed after writing")
    info["post_sha256"] = fs.sha256(new_bytes)
    updated["settings"] = info
    updated["record"] = record
    common.save_manifest(cfg, updated)
    say(f"settings: merged into {settings} (backup {info['backup']})")
    return updated


def init_shim(
    cfg: config.Config,
    target_dir: str,
    manifest: dict[str, Any],
    dry: bool,
) -> str | None:
    target = os.path.join(target_dir, "juno")
    existing = fs.read_bytes(target)
    if existing is not None and shim.MARKER not in existing.decode("utf-8", "replace"):
        return f"shim: {target} exists and is not Juno's; refusing to replace it"
    if existing == shim.SHIM.encode("utf-8"):
        say(f"shim: {target} already current")
        return None
    if dry:
        say(f"shim: would write {target}")
        return None
    os.makedirs(target_dir, exist_ok=True)
    fs.atomic_write(target, shim.SHIM.encode("utf-8"), 0o755)
    previous = manifest.get("shim", {}) if manifest else {}
    created = previous.get("created", existing is None)
    manifest = dict(manifest) if manifest else {"version": common.MANIFEST_VERSION}
    manifest["shim"] = {"path": target, "created": created}
    common.save_manifest(cfg, manifest)
    say(f"shim: wrote {target}")
    return None


def installed_plugins(settings: str) -> dict[str, list[dict[str, Any]]]:
    claude = os.path.dirname(settings)
    raw = fs.read_bytes(os.path.join(claude, "plugins", "installed_plugins.json"))
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        return {}
    plugins = data.get("plugins", {}) if isinstance(data, dict) else {}
    if not isinstance(plugins, dict):
        return {}
    out: dict[str, list[dict[str, Any]]] = {}
    for key, entries in plugins.items():
        if isinstance(entries, dict):
            entries = [entries]
        if isinstance(entries, list):
            out[str(key)] = [e for e in entries if isinstance(e, dict)]
    return out


def install_command(plugin_id: str, with_marketplace: bool) -> str:
    command = f"claude plugin install {plugin_id}"
    if with_marketplace:
        return f'claude plugin marketplace add "{paths.plugin_root()}" && {command}'
    return command


def plugin_status(settings: str) -> str:
    if any(key.startswith("juno@") for key in installed_plugins(settings)):
        return "plugin: juno is installed"
    return "plugin: not installed; run: " + install_command(common.PLUGIN_ID, True)


ASKED_MARKER = "stale-fix-asked"
STYLE_MARKER = "output-style-asked"
BAND_MARKER = "status-band-asked"
IMPORT_MARKER = "memory-import-asked"
JIRA_MARKER = "jira-asked"
LANGUAGE_MARKER = "language-asked"
LANGUAGE_CHOICES = {"1": "none", "2": "tr"}
LANGUAGE_NAMES = {"none": "English", "tr": "Turkish"}
TICKET_DIRS = frozenset({"tasks"})  # created on the first ticket write, only with [jira]
PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
STYLE_CHOICES = {
    "1": "juno:juno-calm",
    "2": "juno:juno-normal",
    "3": "juno:juno-playful",
}
OUTPUT_STYLES = tuple(STYLE_CHOICES.values())
RETIRED_STYLES = {
    "juno:juno": "juno:juno-calm",
    "juno:juno-witty": "juno:juno-normal",
    "juno:juno-warm": "juno:juno-normal",
    "juno:juno-mentor": "juno:juno-normal",
}


def interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def offer_stale_fix(cfg: config.Config, env: Mapping[str, str]) -> None:
    marker = os.path.join(cfg.state, ASKED_MARKER)
    if not interactive() or ("stale", "auto_fix") in cfg.explicit or os.path.exists(marker):
        return
    budget = cfg.get_float("stale", "run_budget_usd")
    question = (
        "Fix stale notes automatically every Sunday? "
        f"(model calls, at most ${budget:g} a week) [y/N] "
    )
    try:
        answer = input(question).strip().lower()
    except EOFError:
        answer = ""
    fs.atomic_write(marker, b"asked\n", 0o600)
    if answer not in ("y", "yes"):
        say("stale fixer: left off; turn it on later with juno schedule install stale-weekly")
        return
    raw = fs.read_bytes(cfg.path)
    text = tomlio.set_table_bool((raw or b"").decode("utf-8"), "stale", "auto_fix", True)
    fs.atomic_write(cfg.path, text.encode("utf-8"), 0o600)
    say("config: [stale] auto_fix = true")
    try:
        for line in schedule.install(config.load(env)):
            say(line)
    except Refused as error:
        say(f"stale fixer: not scheduled ({error}); then run juno schedule install stale-weekly")


def locale_preset(env: Mapping[str, str]) -> str:
    """The preset the system locale suggests: "tr" for a tr_* locale, else "none"."""
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = env.get(name, "")
        if value:
            return "tr" if value.lower().startswith("tr") else "none"
    return "none"


def offer_language(cfg: config.Config, env: Mapping[str, str]) -> None:
    current = cfg.get_str("language", "preset")
    later = "set [language] preset in juno.toml"
    if ("language", "preset") in cfg.explicit:
        say(f"language: {LANGUAGE_NAMES.get(current, current)} ({current})")
        return
    suggested = locale_preset(env)
    marker = os.path.join(cfg.state, LANGUAGE_MARKER)
    if not interactive() or os.path.exists(marker):
        hint = f' (your locale suggests preset = "{suggested}")' if suggested != "none" else ""
        say(f"language: English; for another language you write in, {later}{hint}")
        return
    default = next(k for k, v in LANGUAGE_CHOICES.items() if v == suggested)
    question = (
        "Which language do you write to Claude in? Juno then understands your corrections "
        "and decisions and matches words with or without accents. "
        f"1) English  2) Turkish [{default}]: "
    )
    try:
        answer = input(question).strip() or default
    except EOFError:
        answer = ""
    fs.atomic_write(marker, b"asked\n", 0o600)
    preset = LANGUAGE_CHOICES.get(answer)
    if preset is None:
        say(f"language: left as English; change it later: {later}")
        return
    if preset == "none":
        say("language: English")
        return
    text = (fs.read_bytes(cfg.path) or b"").decode("utf-8")
    text = tomlio.set_table_str(text, "language", "preset", preset)
    fs.atomic_write(cfg.path, text.encode("utf-8"), 0o600)
    say(f'config: [language] preset = "{preset}"')


def parse_prefixes(raw: str) -> tuple[list[str], list[str]]:
    """Split "abc, DEF" into (["ABC", "DEF"], bad entries); order kept, duplicates dropped."""
    good: list[str] = []
    bad: list[str] = []
    for part in re.split(r"[,\s]+", raw.strip()):
        if not part:
            continue
        key = part.upper().rstrip("-")
        if not PREFIX_RE.match(key):
            bad.append(part)
        elif key not in good:
            good.append(key)
    return good, bad


def offer_jira(cfg: config.Config) -> None:
    later = "set [jira] prefixes in juno.toml"
    if cfg.get_list("jira", "prefixes"):
        say("jira: on (" + ", ".join(cfg.get_list("jira", "prefixes")) + ")")
        return
    marker = os.path.join(cfg.state, JIRA_MARKER)
    if not interactive() or ("jira", "prefixes") in cfg.explicit or os.path.exists(marker):
        say(f"jira: off; ticket files (tasks/) are used only with Jira; to turn it on, {later}")
        return
    question = (
        "Do you track your work in Jira? With it Juno keeps a file per ticket (tasks/<KEY>.md); "
        "without it cards and the backlog go by repo. [y/N] "
    )
    try:
        answer = input(question).strip().lower()
    except EOFError:
        answer = ""
    if answer not in ("y", "yes"):
        fs.atomic_write(marker, b"asked\n", 0o600)
        say(f"jira: off; turn it on later: {later}")
        return
    try:
        raw = input("Ticket key prefixes, comma separated (e.g. ABC, OPS): ")
        base = input("Jira base URL for ticket links (e.g. https://acme.atlassian.net, or empty): ")
    except EOFError:
        raw, base = "", ""
    prefixes, bad = parse_prefixes(raw)
    if bad:
        names = ", ".join(repr(b) for b in bad)
        say(f"jira: ignored {names} (a prefix is letters and digits, e.g. ABC)")
    fs.atomic_write(marker, b"asked\n", 0o600)
    if not prefixes:
        say(f"jira: off (no prefix given); turn it on later: {later}")
        return
    text = (fs.read_bytes(cfg.path) or b"").decode("utf-8")
    text = tomlio.set_table_list(text, "jira", "prefixes", prefixes)
    base = base.strip().rstrip("/")
    if base.startswith(("https://", "http://")):
        text = tomlio.set_table_str(text, "jira", "base_url", base)
    elif base:
        say(f"jira: ignored base URL {base!r} (it must start with https://)")
    fs.atomic_write(cfg.path, text.encode("utf-8"), 0o600)
    say("config: [jira] prefixes = " + ", ".join(prefixes))


def offer_status_band(cfg: config.Config, settings: str) -> None:
    keys = installed_plugins(settings)
    if any(key.startswith("juno-ui@") for key in keys):
        say("status band: juno-ui is installed")
        return
    marketplace = not any(key.startswith("juno@") for key in keys)
    command = install_command(common.UI_PLUGIN_ID, marketplace)
    marker = os.path.join(cfg.state, BAND_MARKER)
    if not interactive() or os.path.exists(marker):
        say(f"status band: optional; install with: {command}")
        return
    question = "Show the Juno status band above the prompt (model, limits, card, agents)? [Y/n] "
    try:
        answer = input(question).strip().lower()
    except EOFError:
        answer = "n"
    fs.atomic_write(marker, b"asked\n", 0o600)
    if answer in ("", "y", "yes"):
        say(f"status band: run: {command}")
    else:
        later = install_command(common.UI_PLUGIN_ID, False)
        say(f"status band: left off; install later with {later}")


def offer_memory_import(cfg: config.Config, dry: bool = False) -> None:
    if import_memory.refusal(cfg):
        return
    found = nativescan.scan(cfg)
    if not found:
        return
    seen = f"Claude's own memory has {nativescan.summary(found)}"
    later = "juno import-memory"
    marker = os.path.join(cfg.state, IMPORT_MARKER)
    if dry:
        say(f"memory import: {seen}; would ask to import them (nothing is written)")
        return
    if not interactive() or os.path.exists(marker):
        say(f"memory import: {seen}; import them later with: {later}")
        return
    try:
        answer = input(f"{seen}. Import them into Juno? [Y/n] ").strip().lower()
    except EOFError:
        answer = "n"
    fs.atomic_write(marker, b"asked\n", 0o600)
    if answer not in ("", "y", "yes"):
        say(f"memory import: left off; import later with: {later}")
        return
    try:
        report = import_memory.run_import(cfg, found, False)
    except (ValueError, OSError) as error:
        say(f"memory import: failed ({error}); try again with: {later}")
        return
    for line in import_memory.describe(report, False):
        say(line)


def offer_output_style(cfg: config.Config, settings: str) -> None:
    marker = os.path.join(cfg.state, STYLE_MARKER)
    if not interactive() or os.path.exists(marker):
        return
    raw = fs.read_bytes(settings)
    try:
        data = settings_merge.parse(raw or b"")
        manifest = common.load_manifest(cfg)
    except (ValueError, settings_merge.SettingsError) as error:
        say(f"output style: not set ({error})")
        return
    current = data.get("outputStyle")
    if current in OUTPUT_STYLES:
        say(f"output style: {current} already set")
        return
    if current in RETIRED_STYLES:
        say(f"output style: {current} is retired; run: juno migrate --style")
        return
    if current is not None:
        say(f"output style: {current!r} is already set in {settings}; left as it is")
        return
    question = "Juno style: 1) calm  2) normal  3) playful  4) none (Claude's default) [4]: "
    try:
        answer = input(question).strip()
    except EOFError:
        answer = ""
    fs.atomic_write(marker, b"asked\n", 0o600)
    style = STYLE_CHOICES.get(answer)
    if style is None:
        say(f'output style: left off; turn it on later with "outputStyle": "{OUTPUT_STYLES[0]}"')
        return
    write_output_style(cfg, settings, raw, data, manifest, style)


def write_output_style(
    cfg: config.Config,
    settings: str,
    raw: bytes | None,
    data: dict[str, Any],
    manifest: dict[str, Any] | None,
    style: str,
    old: str | None = None,
) -> None:
    new = dict(data)
    new["outputStyle"] = style
    new_bytes = settings_merge.dumps(
        new, settings_merge.detect_indent(raw or b""), raw.endswith(b"\n") if raw else True
    )
    backups = os.path.join(cfg.state, "install-backups")
    fs.ensure_private_dir(backups)
    stamp = time.strftime("%Y%m%dT%H%M%S")
    backup = os.path.join(backups, f"settings-{stamp}-{fs.sha256(raw or b'')[:8]}.json")
    fs.atomic_write(backup, raw or b"", 0o600)
    mode = None if raw is not None else 0o600
    fs.write_settings(settings, new_bytes, mode)
    if settings_merge.parse(fs.read_bytes(settings) or b"") != new:
        say("output style: verification failed after writing; restore from " + backup)
        return
    if manifest and "settings" in manifest and "record" in manifest:
        manifest = dict(manifest)
        info = dict(manifest["settings"])
        if info.get("post_sha256") == fs.sha256(raw or b""):
            info["post_sha256"] = fs.sha256(new_bytes)
        manifest["settings"] = info
        if old is None or manifest["record"].get("outputStyle") == old:
            manifest["record"] = {**manifest["record"], "outputStyle": style}
        common.save_manifest(cfg, manifest)
    say(f"settings: outputStyle = {style} in {settings} (backup {backup})")
    say("output style: restart Claude Code for it to take effect")


def migrate_output_style(cfg: config.Config, settings: str, dry_run: bool) -> int:
    raw = fs.read_bytes(settings)
    try:
        data = settings_merge.parse(raw or b"")
        manifest = common.load_manifest(cfg)
    except (ValueError, settings_merge.SettingsError) as error:
        say(f"output style: not migrated ({error})")
        return 2
    current = data.get("outputStyle")
    if not isinstance(current, str) or current not in RETIRED_STYLES:
        say("output style: nothing to migrate")
        return 0
    style = RETIRED_STYLES[current]
    if dry_run:
        say(f"output style: would change {current} to {style} in {settings}")
        return 0
    write_output_style(cfg, settings, raw, data, manifest, style, current)
    return 0


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    dry = bool(args.dry_run)
    cfg = config.load(env)
    found = interpreter.discover(env)
    if found is None:
        floor = f"{interp.FLOOR[0]}.{interp.FLOOR[1]}"
        say(f"Juno needs Python >= {floor}; none found (set JUNO_PYTHON)")
        return 2
    py, version = found
    say(f"interpreter: {py} ({version[0]}.{version[1]})")
    try:
        init_config(cfg, py, paths.plugin_root(), dry)
    except ValueError as error:
        say(f"Juno: {error}")
        return 2
    cfg = config.load(env)
    if dry:
        say(f"state: would use {cfg.state}")
    else:
        fs.ensure_private_dir(cfg.state)
        say(f"state: {cfg.state}")
    problem = init_vault(cfg, dry)
    if problem:
        say("Juno: " + problem)
        return 2
    settings = common.settings_path(args, cfg)
    try:
        manifest = common.load_manifest(cfg)
        manifest = init_settings(cfg, settings, manifest, dry)
    except (ValueError, settings_merge.SettingsError) as error:
        say(f"Juno: {error}")
        return 2
    refused = init_shim(cfg, common.bin_dir(args, cfg), manifest, dry)
    if refused:
        say("Juno: " + refused)
    say(plugin_status(settings))
    if dry and not refused:
        offer_memory_import(cfg, True)
    if not dry and not refused:
        offer_status_band(config.load(env), settings)
        offer_output_style(config.load(env), settings)
        offer_language(config.load(env), env)
        offer_jira(config.load(env))
        offer_stale_fix(config.load(env), env)
        offer_memory_import(config.load(env))
    return 2 if refused else 0
