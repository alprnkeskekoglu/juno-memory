"""The skills that are available in the repos of a segment, for the coverage check (#131).

Three places: `<claude_dir>/skills` (without the ones Juno exported, by its manifest), the skills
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
from collections.abc import Iterable

from juno import config
from juno.adapters import repos, skillsync, store
from juno.core import skillcover, skillfmt

MAX_BYTES = 64 * 1024
MAX_SKILLS = 500
FILE = "SKILL.md"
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
    out: list[skillcover.Skill] = []
    for name in names[:MAX_SKILLS]:
        text = head(os.path.join(folder, name, FILE))
        if not text:
            continue
        try:
            out.append(skillcover.read(prefix + NAME_RE.sub("-", name)[:80], text))
        except Exception as exc:
            store.log_error(cfg, "skill-catalog", exc)
    return out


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
    """`skills/` of a plugin and the folders its manifest adds, never outside the plugin."""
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
            out += under(cfg, folder, f"{NAME_RE.sub('-', plugin)[:60]}:")
    for folder in folders:
        out += under(cfg, os.path.join(folder, ".claude", "skills"))
    return out[:MAX_SKILLS]


def command_names(folder: str) -> list[str]:
    """The slash commands in a `commands/` folder, by file name."""
    try:
        return sorted(n[:-3] for n in os.listdir(folder)[:MAX_SKILLS] if n.endswith(".md"))
    except OSError, ValueError:
        return []


def callable_names(cfg: config.Config, names: Iterable[str]) -> set[str]:
    """What `/name` can call in the repos called `names`: their skills and custom commands. A
    plugin's or folder's one counts by its short name too."""
    folders = [f for n in dict.fromkeys(names) if (f := repos.repo_dir(cfg, n))]
    found = {s.name for s in available(cfg, names)}
    for folder in [cfg.claude_dir, *(os.path.join(f, ".claude") for f in folders)]:
        found |= set(command_names(os.path.join(folder, "commands")))
    for plugin, root in plugin_roots(cfg, folders).items():
        found |= {f"{plugin}:{n}" for n in command_names(os.path.join(root, "commands"))}
    return found | {n.rsplit(":", 1)[-1] for n in found}


def covering(
    cfg: config.Config, names: Iterable[str], steps: Iterable[str]
) -> tuple[skillcover.Cover, str] | None:
    """The installed skill that covers the steps, with its text. A check that fails covers
    nothing: a copy can be archived, a flow lost without a word cannot be brought back."""
    try:
        skills = available(cfg, names)
        found = skillcover.best(steps, skills)
    except Exception as exc:
        store.log_error(cfg, "skill-cover", exc)
        return None
    if not found or not found.covers:
        return None
    return found, next(s.text for s in skills if s.name == found.skill)
