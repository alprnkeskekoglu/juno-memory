import os

from juno import config, paths
from juno.adapters import git, knownrepos, store
from juno.core.detect import Tickets

ABANDONED_SECONDS = 180 * 86400
TEMP_ROOTS = ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders")


def tickets_from(cfg: config.Config) -> Tickets:
    return Tickets(
        tuple(cfg.get_list("jira", "prefixes")),
        tuple(cfg.get_list("jira", "no_ticket_branches")),
    )


def excluded(cfg: config.Config) -> set[str]:
    return {store.norm(n.strip()) for n in cfg.get_list("repos", "exclude") if n.strip()}


def guarded(cfg: config.Config, real: str) -> bool:
    return store.is_within(real, cfg.state) or store.in_vault(cfg, real)


def existing_dir(path: str) -> str | None:
    current = path
    while current and not os.path.isdir(current):
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent
    return current or None


def git_dirs(directory: str) -> tuple[str, str, str] | None:
    current = directory
    while True:
        dotgit = os.path.join(current, ".git")
        if os.path.isdir(dotgit):
            real = os.path.realpath(dotgit)
            return real, real, current
        if os.path.isfile(dotgit):
            text = store.read_text(dotgit).strip()
            if not text.startswith("gitdir:"):
                return None
            gitdir = os.path.realpath(os.path.join(current, text[len("gitdir:") :].strip()))
            common = store.read_text(os.path.join(gitdir, "commondir")).strip()
            common_dir = os.path.realpath(os.path.join(gitdir, common)) if common else gitdir
            return gitdir, common_dir, current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def has_git(path: str) -> bool:
    return os.path.lexists(os.path.join(path, ".git"))


def root_repo(cfg: config.Config, real: str, root: str) -> tuple[str, str] | None:
    parts = store.rel_parts(real, root)
    first = parts[0] if parts else None
    if not first or first.startswith(".") or not os.path.isdir(os.path.join(root, first)):
        return None
    name = tickets_from(cfg).split_dirname(first)[0]
    if store.norm(name) in excluded(cfg):
        return None
    path = os.path.join(root, first)
    return (name, path) if has_git(path) else None


def is_temp(cfg: config.Config, real: str) -> bool:
    """A scratch folder: under a temp dir, unless that temp dir holds the user's home."""
    if store.is_within(real, os.path.realpath(paths.home(cfg.env))):
        return False
    tmp = [cfg.env.get("TMPDIR", ""), os.environ.get("TMPDIR", ""), *TEMP_ROOTS]
    return any(t and store.is_within(real, os.path.realpath(t)) for t in tmp)


def main_worktree(cwd: str) -> str | None:
    directory = existing_dir(os.path.realpath(cwd))
    dirs = git_dirs(directory) if directory else None
    if not dirs:
        return None
    common = dirs[1]
    return os.path.realpath(
        os.path.dirname(common) if os.path.basename(common) == ".git" else common
    )


def root_dir(cfg: config.Config, name: str) -> str | None:
    for root in cfg.repo_roots():
        path = os.path.join(root, name)
        if os.path.isdir(path) and has_git(path) and not guarded(cfg, os.path.realpath(path)):
            return path
    return None


def hidden_under_home(cfg: config.Config, real: str) -> bool:
    """A path under a dot-folder below home (`~/.scan-src.ab12/repo`): a tool's scratch clone."""
    home = os.path.realpath(paths.home(cfg.env))
    if not store.is_within(real, home) or real == home:
        return False
    return any(part.startswith(".") for part in os.path.relpath(real, home).split(os.sep)[:-1])


GLOB_CHARS = "*?["


def ignore_globs(cfg: config.Config) -> list[str]:
    """`[repos] ignore_paths` as globs on real paths: `~` is the home folder, a relative glob
    matches at any depth, and the literal folder before the first wildcard is resolved, so
    `/var/...` also matches `/private/var/...`."""
    found: list[str] = []
    for raw in cfg.get_list("repos", "ignore_paths"):
        glob = str(raw).strip().rstrip("/")
        if not glob:
            continue
        if glob == "~" or glob.startswith("~/"):
            glob = paths.home(cfg.env) + glob[1:]
        if not glob.startswith("/"):
            found.append("*/" + glob)
            continue
        cut = next((i for i, ch in enumerate(glob) if ch in GLOB_CHARS), len(glob))
        head = glob[:cut] if cut == len(glob) else glob[: glob.rfind("/", 0, cut)]
        found.append(os.path.realpath(head or "/").rstrip("/") + glob[len(head) :])
    return found


def ignored_path(cfg: config.Config, real: str) -> bool:
    import fnmatch

    return any(
        fnmatch.fnmatchcase(real, g) or fnmatch.fnmatchcase(real + "/", g)
        for g in ignore_globs(cfg)
    )


def scratch(cfg: config.Config, real: str) -> bool:
    return is_temp(cfg, real) or hidden_under_home(cfg, real) or ignored_path(cfg, real)


def auto_name(cfg: config.Config, main: str) -> str | None:
    """The repo name of a git main worktree no root covers, or None when it is not a repo: the
    home folder, the vault, the state dir, the Claude dir, a scratch folder (temp dir, a dot-folder
    under home, `[repos] ignore_paths`), an excluded name."""
    if main == os.path.realpath(paths.home(cfg.env)) or guarded(cfg, main):
        return None
    if store.is_within(main, os.path.realpath(cfg.claude_dir)) or scratch(cfg, main):
        return None
    name = tickets_from(cfg).split_dirname(os.path.basename(main))[0]
    if not name or name.startswith(".") or store.norm(name) in excluded(cfg):
        return None
    return name


def auto_repo(
    cfg: config.Config, main: str, top: str, remember: bool = True
) -> tuple[str, str] | None:
    if scratch(cfg, os.path.realpath(top)):
        return None
    name = auto_name(cfg, main)
    if not name or root_dir(cfg, name):
        return None
    if remember:
        knownrepos.record(cfg, name, main)
    return name, top


def detect_repo(cfg: config.Config, path: str, remember: bool = True) -> tuple[str, str] | None:
    """The repo a path belongs to: by a `[repos] roots` entry, else by its git main worktree
    (recorded in `repos.json` unless `remember` is false: doctor's dry render)."""
    real = os.path.realpath(path)
    if guarded(cfg, real):
        return None
    roots = [os.path.realpath(r) for r in cfg.repo_roots()]
    for root in roots:
        if store.is_within(real, root):
            return root_repo(cfg, real, root)
    directory = existing_dir(real)
    dirs = git_dirs(directory) if directory else None
    main = main_worktree(real) if dirs else None
    if not dirs or not main or guarded(cfg, main):
        return None
    for root in roots:
        if store.is_within(main, root):
            hit = root_repo(cfg, main, root)
            return (hit[0], dirs[2]) if hit else None
    return auto_repo(cfg, main, dirs[2], remember)


def repo_dir(cfg: config.Config, name: str) -> str | None:
    """A repo name back to its folder: a root's folder first, then an auto-detected repo."""
    if not name or name.startswith(".") or os.sep in name or store.norm(name) in excluded(cfg):
        return None
    found = root_dir(cfg, name)
    if found:
        return found
    known = knownrepos.path_of(cfg, name)
    if known and os.path.isdir(known) and has_git(known) and not guarded(cfg, known):
        return known
    return None


def plain_folder(cfg: config.Config, name: str) -> bool:
    if not name or name.startswith(".") or os.sep in name:
        return False
    return any(
        os.path.isdir(os.path.join(root, name)) and not has_git(os.path.join(root, name))
        for root in cfg.repo_roots()
    )


def current_branch(worktree: str) -> str | None:
    dirs = git_dirs(worktree)
    head = store.read_text(os.path.join(dirs[0], "HEAD")).strip() if dirs else ""
    return head[len("ref: refs/heads/") :] if head.startswith("ref: refs/heads/") else None


def repo_ticket(cfg: config.Config, worktree: str, branch: str | None = None) -> str | None:
    """The ticket of `branch`, by default the one checked out, else of the folder name."""
    tickets = tickets_from(cfg)
    ticket = tickets.branch_ticket(branch or current_branch(worktree))
    return ticket or tickets.split_dirname(os.path.basename(worktree.rstrip(os.sep)))[1]


def repos_for(cfg: config.Config, paths: list[str], remember: bool = True) -> dict[str, str | None]:
    found: dict[str, str | None] = {}
    seen_dirs: set[str] = set()
    for path in paths:
        key = store.norm(os.path.dirname(path) if os.path.isfile(path) else path)
        if key in seen_dirs:
            continue
        seen_dirs.add(key)
        hit = detect_repo(cfg, path, remember)
        if hit and hit[0] not in found:
            found[hit[0]] = repo_ticket(cfg, hit[1])
    return found


def is_overview_dir(cfg: config.Config, cwd: str) -> bool:
    real = store.norm(os.path.realpath(cwd))
    return any(store.norm(os.path.realpath(root)) == real for root in cfg.overview_roots())


def commit_sha(repo_dir: str, ref: str) -> str | None:
    done = git.result(["rev-parse", "--verify", "-q", f"{ref}^{{commit}}"], repo_dir, 20)
    return done.stdout.strip() if done and done.returncode == 0 and done.stdout.strip() else None


def commit_time(repo_dir: str, sha: str) -> int:
    done = git.result(["log", "-1", "--format=%ct", sha], repo_dir, 20)
    text = done.stdout.strip() if done and done.returncode == 0 else ""
    return int(text) if text.isdigit() else 0


def default_ref(repo_dir: str, order: list[str]) -> tuple[str, str] | None:
    head = git.result(["symbolic-ref", "-q", "refs/remotes/origin/HEAD"], repo_dir, 20)
    head_ref = ""
    if head and head.returncode == 0:
        head_ref = head.stdout.strip().removeprefix("refs/remotes/")
    head_sha = commit_sha(repo_dir, f"refs/remotes/{head_ref}") if head_ref else None
    for name in order:
        ref = f"origin/{name}"
        sha = commit_sha(repo_dir, f"refs/remotes/{ref}")
        if sha is None:
            continue
        moved = bool(head_sha) and head_ref != ref
        if (
            head_sha
            and moved
            and commit_time(repo_dir, head_sha) - commit_time(repo_dir, sha) > ABANDONED_SECONDS
        ):
            return head_ref, head_sha
        return ref, sha
    return None


def has_origin(repo_dir: str) -> bool:
    done = git.result(["remote", "get-url", "origin"], repo_dir, 20)
    return done is not None and done.returncode == 0


def local_default_ref(repo_dir: str, order: list[str]) -> tuple[str, str] | None:
    for name in order:
        sha = commit_sha(repo_dir, f"refs/heads/{name}")
        if sha is not None:
            return name, sha
    return None
