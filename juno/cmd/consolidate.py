import argparse
import collections
import os
import shlex
from collections.abc import Mapping

from juno import config
from juno.adapters import dupack, gate, repos, stalefix, store, treefacts
from juno.adapters.vaultview import DiskVault
from juno.cmd import write
from juno.core import consolidate, dupcand, mdscan, packfit, stale, vaultfmt
from juno.core.errors import MISSING, USAGE, Refused
from juno.core.packs import Caps


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("file", help="vault-relative file, e.g. projects/<repo>.md")
    parser.add_argument("--section", help="the ## section to scan, e.g. Gotchas (default: all)")


def pin_for(cfg: config.Config, name: str) -> stalefix.Pin | None:
    """The default-branch pin of a repo as last fetched; no fetch, nothing written."""
    directory = repos.repo_dir(cfg, name)
    if directory is None:
        return None
    order = cfg.get_list("stale", "branch_order")
    found = (
        repos.default_ref(directory, order)
        if repos.has_origin(directory)
        else repos.local_default_ref(directory, order)
    )
    return stalefix.Pin(name, directory, found[0], found[1], "skipped") if found else None


class Facts:
    """Per-run cache: one pin, one ls-tree and one deletion log per repo."""

    def __init__(self, cfg: config.Config) -> None:
        self.cfg = cfg
        self.pins: dict[str, stalefix.Pin | None] = {}
        self.trees: dict[str, consolidate.Tree | None] = {}
        self.deleted: dict[str, dict[str, str] | None] = {}

    def pin(self, name: str) -> stalefix.Pin | None:
        if name not in self.pins:
            self.pins[name] = pin_for(self.cfg, name)
        return self.pins[name]

    def verdict(self, name: str, path: str) -> tuple[stalefix.Pin, str] | None:
        """(pin, reason) when path is gone in repo `name`; None when kept or not provable."""
        pin = self.pin(name)
        if pin is None:
            return None
        if name not in self.trees:
            paths = treefacts.tracked(pin)
            self.trees[name] = None if paths is None else consolidate.Tree(paths)
        tree = self.trees[name]
        if tree is None or tree.has(path.strip("/")):
            return None
        if name not in self.deleted:
            self.deleted[name] = treefacts.deleted(pin)
        history = self.deleted[name]
        reason = None if history is None else consolidate.gone_reason(path, tree, history)
        return (pin, reason) if reason else None


def gone_paths(facts: Facts, rel: str, text: str, line: str) -> list[str]:
    kind = "knowledge" if vaultfmt.kind_of(rel) == "knowledge" else "profile"
    fields, _ = vaultfmt.parse_frontmatter(text)
    known = stale.file_repos(kind, fields, os.path.basename(rel))
    gone: list[str] = []
    for token in stale.path_tokens(line):
        cands = stale.candidates(token, known, lambda n: repos.repo_dir(facts.cfg, n) is not None)
        hits = [(name, facts.verdict(name, path)) for name, path in cands]
        first = hits[0] if hits else None
        if first and first[1] and all(v for _, v in hits):
            gone.append(f"{token} ({first[0]} @ {first[1][0].ref}: {first[1][1]})")
    return gone


def cut_numbers(
    cfg: config.Config, rel: str, section: str, items: list[tuple[int, str]]
) -> list[int]:
    """Line numbers of the profile lines the pack leaves out now; [] for anything but a profile."""
    repo = rel.removeprefix("projects/").removesuffix(".md")
    if not rel.startswith("projects/") or "/" in repo:
        return []
    cut = packfit.cut_lines(DiskVault(cfg), Caps.from_config(cfg), repo, section)
    left = collections.Counter(cut)
    found: list[int] = []
    for number, line in items:
        if left[line] > 0:
            left[line] -= 1
            found.append(number)
    return found


def cut_report(
    cfg: config.Config, rel: str, section: str, items: list[tuple[int, str]]
) -> list[str]:
    numbers = cut_numbers(cfg, rel, section, items)
    if not numbers:
        return []
    text = dict(items)
    how = (
        "positional estimate, ranked trim is on"
        if cfg.get_bool("packs", "ranked_trim")
        else "oldest first"
    )
    out = [
        f"{len(numbers)} lines do not reach the session (candidates come from the current cut "
        f"of the pack, {how}; no injection log exists):"
    ]
    out += [f"  {n}: {text[n]}" for n in numbers]
    ref = shlex.quote(f"{rel}:{','.join(str(n) for n in numbers)}")
    out.append(
        f"  move lines to a knowledge file: juno knowledge move {ref} --topic <slug> "
        '--triggers "a, b" --was <fragment> (one per line, in order) --evidence E'
    )
    out.append(
        f"  or drop one: juno forget {shlex.quote(rel)}:<line> --was <fragment> --evidence E"
    )
    return out


def possible_report(
    rel: str,
    items: list[tuple[int, str]],
    near: list[list[int]],
    acked: frozenset[dupcand.Pair],
    preset: str,
) -> list[str]:
    """Pitfall lines that share an error or a specific trigger, and other lines that share most
    of their words, when they are not a near group yet."""
    text = dict(items)
    found = [
        (sign, numbers)
        for sign, numbers in [
            *dupcand.groups(items, acked, preset),
            *(("words", g) for g in consolidate.near_groups(items, preset, acked, listed=True)),
        ]
        if not any(set(numbers) <= set(group) for group in near)
    ]
    if not found:
        return []
    out = [
        "Possible duplicates (lines that share an error, a specific trigger or most words; read "
        "them, the same words can be two lessons):"
    ]
    for number, (sign, numbers) in enumerate(found, 1):
        out.append(f"  possible {number} ({sign}): lines {', '.join(map(str, numbers))}")
        out += [f"    {n}: {text[n]}" for n in numbers]
        ref = shlex.quote(f"{rel}:" + ",".join(map(str, numbers)))
        was = " ".join(["--was <fragment>"] * len(numbers))
        merge = dupcand.merge_command(ref, was, [text[n] for n in numbers], preset)
        out.append(f"    one lesson: {merge}")
        out.append(f"    not a duplicate: juno fix --distinct {ref} {was} --evidence E")
    return out


def do(cfg: config.Config, args: argparse.Namespace) -> int:
    rel = args.file.strip().replace("\\", "/").lstrip("/")
    if not rel.endswith(".md") or ".." in rel.split("/"):
        raise Refused("give a vault-relative .md file, e.g. projects/<repo>.md", USAGE)
    rel = store.spelled(cfg, rel)
    text = gate.read(cfg, rel)
    if not text:
        raise Refused(f"{rel} is empty or does not exist", MISSING)
    lines = mdscan.live_rows(text)
    start, end = consolidate.section_bounds(lines, args.section)
    items = [(n, lines[n - 1]) for n in range(start + 1, end + 1) if lines[n - 1].startswith("- ")]
    where = f"{rel} ## {args.section}" if args.section else rel
    out = [f"Juno: {where}: {len(items)} lines (read-only; nothing was written)"]
    acked = dupack.read(cfg, rel)
    preset = write.preset(cfg)
    groups = consolidate.near_groups(items, preset, acked)
    out.append(
        "Lines that say the same (by the rule the engine merges by):"
        if groups
        else "no near-duplicate lines"
    )
    for number, group in enumerate(groups, 1):
        out.append(f"  group {number}: lines {', '.join(str(n) for n in group)}")
        out += [f"    {n}: {lines[n - 1]}" for n in group]
        ref = shlex.quote(f"{rel}:" + ",".join(str(n) for n in group))
        was = " ".join(["--was <fragment>"] * len(group))
        merge = dupcand.merge_command(ref, was, [lines[n - 1] for n in group], preset)
        out.append(f"    merge: {merge}")
    out += possible_report(rel, items, groups, acked, preset)
    if args.section:
        out += cut_report(cfg, rel, args.section, items)
    facts = Facts(cfg)
    found = [(n, line, gone_paths(facts, rel, text, line)) for n, line in items]
    gone = [g for g in found if g[2]]
    if gone:
        out.append("Lines citing a file that is gone from the repo's default branch (as fetched):")
        for n, line, paths in gone:
            out += [f"  {n}: {line}"] + [f"      gone: {p}" for p in paths]
    print("\n".join(out))
    return 0


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return write.execute(args, env, lambda cfg: do(cfg, args))
