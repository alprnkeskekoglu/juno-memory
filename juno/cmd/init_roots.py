"""Init step 11: offer `[repos] roots` when recent sessions ran in git repos no root covers."""

import json
import os
from collections.abc import Mapping

from juno import config
from juno.adapters import fs, repos, rootshint, store
from juno.cmd.common import say
from juno.core import tomlio

ROOTS_MARKER = "roots-asked"


def candidate_set(disc: repos.Discovery) -> list[str]:
    return sorted(p.root for p in disc.proposals)


def already_asked(cfg: config.Config, wanted: list[str]) -> bool:
    return store.read_text(os.path.join(cfg.state, ROOTS_MARKER)).strip() == json.dumps(wanted)


def new_roots(cfg: config.Config, disc: repos.Discovery) -> list[str]:
    existing = [rootshint.tilde(cfg, r) for r in cfg.repo_roots()]
    added = [rootshint.tilde(cfg, p.root) for p in disc.proposals]
    return existing + [r for r in added if r not in existing]


def describe(cfg: config.Config, disc: repos.Discovery) -> str:
    found = sum(len(p.repos) for p in disc.proposals)
    where = ", ".join(rootshint.tilde(cfg, p.root) for p in disc.proposals)
    extra = rootshint.covers(disc)
    covers = f" (the root also covers {extra} other git folders)" if extra else ""
    return f"Sessions ran in {found} git repos under {where}, which Juno does not recognise{covers}"


def offer_repo_roots(cfg: config.Config, env: Mapping[str, str], dry: bool, tty: bool) -> None:
    if env.get("JUNO_REPO_ROOTS"):
        return
    disc = repos.discover(cfg)
    note = rootshint.home_note(disc)
    if note:
        say(f"repos: {note}")
    if not disc.proposals:
        return
    roots = new_roots(cfg, disc)
    line = f"[repos] roots = {rootshint.toml_list(roots)}"
    wanted = candidate_set(disc)
    if dry or not tty or already_asked(cfg, wanted):
        say(f"repos: {describe(cfg, disc)}; set `{line}` to cover them")
        return
    try:
        answer = input(f"{describe(cfg, disc)}. Set {line}? [Y/n] ").strip().lower()
    except EOFError:
        answer = "n"
    fs.atomic_write(
        os.path.join(cfg.state, ROOTS_MARKER), (json.dumps(wanted) + "\n").encode(), 0o600
    )
    if answer not in ("", "y", "yes"):
        say(f"repos: left off; set `{line}` by hand to cover them")
        return
    raw = fs.read_bytes(cfg.path)
    text = tomlio.set_table_list((raw or b"").decode("utf-8"), "repos", "roots", roots)
    fs.atomic_write(cfg.path, text.encode("utf-8"), 0o600)
    say(f"config: {line}")
