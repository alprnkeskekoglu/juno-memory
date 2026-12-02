import json

from juno import config, paths
from juno.adapters import repos, store


def tilde(cfg: config.Config, path: str) -> str:
    home = paths.home(cfg.env)
    return "~" + path[len(home) :] if store.is_within(path, home) else path


def toml_list(items: list[str]) -> str:
    return "[" + ", ".join(json.dumps(i) for i in items) + "]"


def roots_value(cfg: config.Config, disc: repos.Discovery) -> list[str]:
    """The proposed roots first (deeper folders win), then the configured roots that exist."""
    return [tilde(cfg, p) for p in [*(p.root for p in disc.proposals), *cfg.repo_roots()]]


def roots_line(cfg: config.Config, disc: repos.Discovery) -> str:
    return f"[repos] roots = {toml_list(roots_value(cfg, disc))}"


def covers(disc: repos.Discovery) -> int:
    return sum(p.extra for p in disc.proposals)


def home_note(disc: repos.Discovery) -> str:
    if not disc.home_repos:
        return ""
    return (
        f'{len(disc.home_repos)} session repos sit directly in your home folder; roots = ["~"] '
        f"would make all {disc.home_git} git folders there repos; set it by hand and list the "
        "ones to skip in [repos] exclude"
    )
