"""The skills that are available in the repos of a segment, for the coverage check (#131).

Three places: `<claude_dir>/skills` (without the ones Juno exported, known by its manifest or by
the mark in the file, since the manifest can be lost), the skills
of enabled plugins, and `.claude/skills` of the repos. A plugin is enabled when `enabledPlugins`
says `true`: the user's settings, overruled by the repo's `.claude/settings.json` and then
`settings.local.json`. One with no entry does not count: a skill wrongly taken as available would
lose a procedure without a word, while one missed only writes a copy that can be archived.

A SKILL.md is data. At most `MAX_BYTES` of a regular file are read, and only its command shapes
and the check for a pitfall's words leave this module.
"""

import os
import re
import stat
from collections.abc import Iterable, Sequence

from juno import config
from juno.adapters import repos, skillsync, store
from juno.core import skillcover, skillfmt

MAX_BYTES = 64 * 1024
MAX_SKILLS = 500
FILE = "SKILL.md"
EXPORT_RE = re.compile("^" + re.escape(skillfmt.MARK.split("{")[0]), re.M)
NAME_RE = re.compile(r"[^\w.-]+")


def head(path: str) -> str:
    """The start of a regular file, "" for anything else (a pipe would block the read)."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return ""
        with open(path, "rb") as handle:
            return handle.read(MAX_BYTES).decode("utf-8", "replace")
    except OSError, ValueError:  # a NUL in a path is the latter
        return ""


def real(path: str) -> str:
    try:
        return os.path.realpath(path)
    except OSError, ValueError:
        return ""


def under(
    cfg: config.Config, folder: str, prefix: str = "", skip: Iterable[str] = ()
) -> list[skillcover.Skill]:
    """The skills in one folder; one that cannot be read is logged and left out."""
    try:
        names = sorted(set(os.listdir(folder)) - set(skip))
    except OSError, ValueError:
        return []
    return [s for n in names[:MAX_SKILLS] for s in one(cfg, os.path.join(folder, n), prefix)]


def one(cfg: config.Config, folder: str, prefix: str = "") -> list[skillcover.Skill]:
    """The skill in this folder, if there is one and it is not a procedure Juno exported."""
    text = head(os.path.join(folder, FILE))
    if not text or EXPORT_RE.search(text):
        return []
    try:
        name = NAME_RE.sub("-", os.path.basename(folder))[:80]
        return [skillcover.read(prefix + name, text)]
    except Exception as exc:
        store.log_error(cfg, "skill-catalog", exc)
        return []


def exported(cfg: config.Config) -> set[str]:
    """The skill folders Juno wrote: the procedures themselves, not something that covers them."""
    return {
        str((entry.get("dir") if isinstance(entry, dict) else "") or skillfmt.PREFIX + slug)
        for slug, entry in skillsync.load(cfg)["skills"].items()
    }


def switches(path: str) -> dict[str, object]:
    found = store.read_json_dict(path).get("enabledPlugins")
    return found if isinstance(found, dict) else {}


def enabled(cfg: config.Config, folders: list[str]) -> set[str]:
    """Plugins on for the user or in one of the repos, each repo's own settings winning there."""
    user = switches(os.path.join(cfg.claude_dir, "settings.json"))
    places = [
        user
        | switches(os.path.join(folder, ".claude", "settings.json"))
        | switches(os.path.join(folder, ".claude", "settings.local.json"))
        for folder in folders
    ] or [user]
    return {str(name) for place in places for name, on in place.items() if on is True}


def skill_folders(root: str) -> list[str]:
    """`skills/` of a plugin and what its manifest adds, a folder of skills or one skill's own
    folder; never outside the plugin."""
    more = store.read_json_dict(os.path.join(root, ".claude-plugin", "plugin.json")).get("skills")
    given = [more] if isinstance(more, str) else more if isinstance(more, list) else []
    folders = [os.path.join(root, "skills")]
    folders += [os.path.normpath(os.path.join(root, p)) for p in given if isinstance(p, str)]
    return [f for f in dict.fromkeys(folders) if store.is_within(real(f), root)]


def plugin_roots(cfg: config.Config, folders: list[str]) -> dict[str, str]:
    """plugin name -> its real folder, for each enabled one installed for the user or here."""
    data = store.read_json_dict(os.path.join(cfg.claude_dir, "plugins", "installed_plugins.json"))
    plugins = data.get("plugins")
    on = enabled(cfg, folders)
    here = {real(f) for f in folders}
    out: dict[str, str] = {}
    for key, entries in plugins.items() if isinstance(plugins, dict) else ():
        for entry in entries if isinstance(entries, list) else [entries]:
            if key not in on or not isinstance(entry, dict):
                continue
            root, project = entry.get("installPath"), entry.get("projectPath")
            if project and real(str(project)) not in here:
                continue
            if isinstance(root, str) and os.path.isabs(root) and (found := real(root)):
                out[str(key).split("@", 1)[0]] = found
    return out


def available(cfg: config.Config, names: Iterable[str]) -> list[skillcover.Skill]:
    """The skills a session in the repos called `names` has, without Juno's own exports."""
    folders = [f for n in dict.fromkeys(names) if (f := repos.repo_dir(cfg, n))]
    out = under(cfg, skillsync.root(cfg), skip=exported(cfg))
    for plugin, root in sorted(plugin_roots(cfg, folders).items()):
        for folder in skill_folders(root):
            prefix = f"{NAME_RE.sub('-', plugin)[:60]}:"
            out += one(cfg, folder, prefix) or under(cfg, folder, prefix)
    for folder in folders:
        out += under(cfg, os.path.join(folder, ".claude", "skills"))
    return out[:MAX_SKILLS]


def command_names(folder: str) -> list[str]:
    """The slash commands in a `commands/` folder, by file name."""
    try:
        return sorted(n[:-3] for n in os.listdir(folder)[:MAX_SKILLS] if n.endswith(".md"))
    except OSError, ValueError:
        return []


def skill_names(folder: str) -> list[str]:
    try:
        names = sorted(os.listdir(folder))[:MAX_SKILLS]
    except OSError, ValueError:
        return []
    return [n for n in names if os.path.isfile(os.path.join(folder, n, FILE))]


def callable_names(cfg: config.Config, names: Iterable[str]) -> set[str]:
    """What `/name` can call in the repos called `names`: their skills and custom commands. A
    plugin's one counts by its short name too. Lists folders and reads no skill."""
    folders = [f for n in dict.fromkeys(names) if (f := repos.repo_dir(cfg, n))]
    found: set[str] = set()
    for folder in [cfg.claude_dir, *(os.path.join(f, ".claude") for f in folders)]:
        found |= set(command_names(os.path.join(folder, "commands")))
        found |= set(skill_names(os.path.join(folder, "skills")))
    for plugin, root in plugin_roots(cfg, folders).items():
        mine = command_names(os.path.join(root, "commands"))
        mine += [n for folder in skill_folders(root) for n in skill_names(folder)]
        found |= {f"{plugin}:{n}" for n in mine}
    return found | {n.rsplit(":", 1)[-1] for n in found}


def loaded(cfg: config.Config, names: Iterable[str]) -> list[skillcover.Skill]:
    """`available`, or none when that fails: a copy can be archived, a flow lost without a word
    cannot be brought back. Reads and parses every skill (about 10 ms for a long one), so never
    under the vault lock."""
    try:
        return available(cfg, names)
    except Exception as exc:
        store.log_error(cfg, "skill-catalog", exc)
        return []


def covering(
    cfg: config.Config, skills: Sequence[skillcover.Skill], steps: Iterable[str]
) -> tuple[skillcover.Cover, str] | None:
    """The skill that covers the steps, with its text; none when the check fails."""
    try:
        found = skillcover.best(steps, skills)
    except Exception as exc:
        store.log_error(cfg, "skill-cover", exc)
        return None
    if not found or not found.covers:
        return None
    return found, next(s.text for s in skills if s.name == found.skill)
