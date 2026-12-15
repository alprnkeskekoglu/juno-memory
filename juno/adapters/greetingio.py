"""The greeting pool in state/greetings.json (0600): the card run adds lines, each interactive
session start takes one under a short lock, so sessions started together get different lines."""

import json
import os
import time
from typing import Any

from juno import config
from juno.adapters import fs, store
from juno.core import greeting, sessionkey

LOCK_TIMEOUT = 0.3  # a hook must not wait: no lock, no greeting


def path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, "greetings.json")


def load(cfg: config.Config) -> dict[str, Any]:
    data = store.read_json_dict(path(cfg))
    pool, shown = data.get("pool"), data.get("shown")
    pool = [r for r in pool if isinstance(r, dict)] if isinstance(pool, list) else []
    shown = [s for s in shown if isinstance(s, str)] if isinstance(shown, list) else []
    return {"pool": pool, "shown": shown}


def save(cfg: config.Config, data: dict[str, Any]) -> None:
    fs.ensure_private_dir(cfg.state)
    fs.atomic_write(path(cfg), json.dumps(data, ensure_ascii=False).encode("utf-8"), 0o600)


def style(cfg: config.Config) -> str:
    """The `outputStyle` the user chose in Claude Code's settings, or ``."""
    data = store.read_json_dict(os.path.join(cfg.claude_dir, "settings.json"))
    return str(data.get("outputStyle") or "")


def band_on(cfg: config.Config) -> bool:
    """The juno-ui band is enabled, so the greeting shows there with no `says:` prefix."""
    data = store.read_json_dict(os.path.join(cfg.claude_dir, "settings.json"))
    plugins = data.get("enabledPlugins")
    return isinstance(plugins, dict) and any(
        str(k).startswith("juno-ui@") and v is True for k, v in plugins.items()
    )


def voice(cfg: config.Config) -> tuple[str, str]:
    """(lang, dose); dose is `` when greetings are off or no Juno output style is active."""
    if not cfg.get_bool("greeting", "show"):
        return "", ""
    lang = greeting.lang_of(cfg.get_str("language", "preset"), os.environ.get("LANG", ""))
    return lang, greeting.dose_of(style(cfg))


def add(cfg: config.Config, lines: list[str], sid: str, now: float | None = None) -> int:
    now = time.time() if now is None else now
    with fs.locked(path(cfg) + ".lock", LOCK_TIMEOUT * 10):
        data = load(cfg)
        new = [{"text": t, "t": now, "sid": sessionkey.seg8(sid)} for t in lines]
        data["pool"] = greeting.fresh([*new, *data["pool"]], now)
        save(cfg, data)
    return len(new)


def take(cfg: config.Config, now: float | None = None) -> str:
    """The line for this session start, or `` (off, no Juno style, lock busy, state unwritable)."""
    lang, dose = voice(cfg)
    if not dose:
        return ""
    now = time.time() if now is None else now
    try:
        with fs.locked(path(cfg) + ".lock", LOCK_TIMEOUT):
            data = load(cfg)
            line, pool, shown = greeting.pick(data["pool"], data["shown"], now, lang, dose)
            save(cfg, {"pool": pool, "shown": shown})
    except OSError, TimeoutError:
        return ""
    return line
