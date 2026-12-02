import json
import os
import time
from dataclasses import dataclass

from juno import config, paths
from juno.adapters import git, store
from juno.core.detect import Tickets

ABANDONED_SECONDS = 180 * 86400
TRANSCRIPT_DAYS = 30
TRANSCRIPT_FILES = 200
TRANSCRIPT_LINES = 50
TRANSCRIPT_LINE_BYTES = 200_000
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


def detect_repo(cfg: config.Config, path: str) -> tuple[str, str] | None:
    real = os.path.realpath(path)
    if guarded(cfg, real):
        return None
    roots = [os.path.realpath(r) for r in cfg.repo_roots()]
    for root in roots:
        if store.is_within(real, root):
            return root_repo(cfg, real, root)
    directory = existing_dir(real)
    dirs = git_dirs(directory) if directory else None
    if not dirs:
        return None
    _, common, top = dirs
    main = os.path.realpath(
        os.path.dirname(common) if os.path.basename(common) == ".git" else common
    )
    if guarded(cfg, main):
        return None
    for root in roots:
        if store.is_within(main, root):
            hit = root_repo(cfg, main, root)
            return (hit[0], top) if hit else None
    return None


def repo_dir(cfg: config.Config, name: str) -> str | None:
    if not name or name.startswith(".") or os.sep in name or store.norm(name) in excluded(cfg):
        return None
    for root in cfg.repo_roots():
        path = os.path.join(root, name)
        if os.path.isdir(path) and has_git(path) and not guarded(cfg, os.path.realpath(path)):
            return path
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


def repo_ticket(cfg: config.Config, worktree: str) -> str | None:
    tickets = tickets_from(cfg)
    ticket = tickets.branch_ticket(current_branch(worktree))
    return ticket or tickets.split_dirname(os.path.basename(worktree.rstrip(os.sep)))[1]


def repos_for(cfg: config.Config, paths: list[str]) -> dict[str, str | None]:
    found: dict[str, str | None] = {}
    seen_dirs: set[str] = set()
    for path in paths:
        key = store.norm(os.path.dirname(path) if os.path.isfile(path) else path)
        if key in seen_dirs:
            continue
        seen_dirs.add(key)
        hit = detect_repo(cfg, path)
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


@dataclass(frozen=True)
class Proposal:
    root: str
    repos: tuple[str, ...]
    extra: int


@dataclass(frozen=True)
class Discovery:
    outside: tuple[str, ...]
    proposals: tuple[Proposal, ...]
    home_repos: tuple[str, ...]
    home_git: int


def git_children(directory: str, skip: set[str] | None = None) -> list[str]:
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return []
    return [
        os.path.join(directory, n)
        for n in names
        if not n.startswith(".")
        and has_git(os.path.join(directory, n))
        and os.path.join(directory, n) not in (skip or set())
    ]


def transcript_cwds(cfg: config.Config, now: float) -> list[str]:
    base = cfg.env.get("JUNO_CLAUDE_PROJECTS") or os.path.join(cfg.claude_dir, "projects")
    found: list[tuple[float, str]] = []
    try:
        slugs = os.listdir(base)
    except OSError:
        return []
    for slug in slugs:
        directory = os.path.join(base, slug)
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        for name in names:
            path = os.path.join(directory, name)
            try:
                stamp = os.stat(path).st_mtime
            except OSError:
                continue
            if name.endswith(".jsonl") and now - stamp <= TRANSCRIPT_DAYS * 86400:
                found.append((stamp, path))
    cwds: list[str] = []
    for _, path in sorted(found, reverse=True)[:TRANSCRIPT_FILES]:
        cwd = first_cwd(path)
        if cwd:
            cwds.append(cwd)
    return cwds


def first_cwd(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for _ in range(TRANSCRIPT_LINES):
                line = handle.readline(TRANSCRIPT_LINE_BYTES)
                if not line:
                    return None
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                cwd = row.get("cwd") if isinstance(row, dict) else None
                if isinstance(cwd, str) and os.path.isabs(cwd):
                    return cwd
    except OSError:
        pass
    return None


def is_temp(cfg: config.Config, real: str) -> bool:
    """A scratch folder: under a temp dir, unless that temp dir holds the user's home."""
    import tempfile

    if store.is_within(real, os.path.realpath(paths.home(cfg.env))):
        return False
    tmp = [tempfile.gettempdir(), cfg.env.get("TMPDIR", ""), *TEMP_ROOTS]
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


def discover(cfg: config.Config, now: float | None = None) -> Discovery:
    """Git repos that recent sessions ran in (ledger cwds and Claude Code transcripts) and that no
    [repos] root covers, with the roots that would cover them. Home is never proposed as a root."""
    from juno.adapters import ledgerio

    now = now or time.time()
    cwds = [ledgerio.fold(cfg, sid).cwd or "" for sid in ledgerio.ledger_ids(cfg)]
    cwds += transcript_cwds(cfg, now)
    home = os.path.realpath(paths.home(cfg.env))
    roots = [os.path.realpath(r) for r in cfg.repo_roots()]
    claude = os.path.realpath(cfg.claude_dir)
    skip = excluded(cfg)
    found: dict[str, None] = {}
    for cwd in dict.fromkeys(c for c in cwds if c):
        top = main_worktree(cwd)
        if not top or top == home or guarded(cfg, top) or store.is_within(top, claude):
            continue
        name = tickets_from(cfg).split_dirname(os.path.basename(top))[0]
        if is_temp(cfg, top) or store.norm(name) in skip:
            continue
        if any(store.is_within(top, r) for r in roots):
            continue
        found[top] = None
    outside = list(found)
    by_parent: dict[str, list[str]] = {}
    for top in outside:
        by_parent.setdefault(os.path.dirname(top), []).append(top)
    home_repos = tuple(by_parent.pop(home, []))
    proposals = tuple(
        Proposal(parent, tuple(tops), len(git_children(parent, set(tops))))
        for parent, tops in sorted(by_parent.items(), key=lambda i: (-i[0].count(os.sep), i[0]))
    )
    return Discovery(tuple(outside), proposals, home_repos, len(git_children(home)))
