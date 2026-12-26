import argparse
import os
from collections.abc import Mapping
from typing import Any

from juno import config
from juno.adapters import fs, handoffcompact, ledgerio, store
from juno.cmd import write
from juno.core import compact
from juno.core.ledger import Segment

MAX_CARDS = handoffcompact.MAX_CARDS
ARCHIVE = handoffcompact.ARCHIVE
vault_file = handoffcompact.vault_file
safe = handoffcompact.safe


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true")


def names(cfg: config.Config, directory: str) -> list[str]:
    try:
        listed = os.listdir(vault_file(cfg, directory))
    except OSError:
        return []
    return sorted(n for n in listed if n.endswith(".md") and not n.startswith("."))


def put(cfg: config.Config, rel: str, text: str, mode: int | None = None) -> None:
    path = vault_file(cfg, rel)
    store.keep_letters(path, rel)
    store.backup(cfg, path)
    fs.atomic_write(path, text.encode("utf-8"), mode)


def fix_private(cfg: config.Config, result: dict[str, Any]) -> None:
    for name in names(cfg, ARCHIVE):
        rel = f"{ARCHIVE}/{name}"
        if not safe(cfg, rel):
            result["skipped"][rel] = "unsafe path"
            continue
        text = store.read_text(vault_file(cfg, rel))
        fixed = compact.ensure_private(text, name[:-3])
        if fixed != text:
            put(cfg, rel, fixed, 0o600)
            result["private_fixed"].append(rel)


def run_compact(cfg: config.Config, seg: Segment) -> dict[str, Any]:
    result = handoffcompact.new_result()
    for name in names(cfg, "handoffs"):
        rel = f"handoffs/{name}"
        if not safe(cfg, rel):
            result["skipped"][rel] = "unsafe path"
            continue
        try:
            with write.locked(cfg, write.VIEW_LOCK_SECONDS):
                handoffcompact.compact_one(cfg, seg, rel, result)
        except write.Refused:
            result["skipped"][rel] = "vault lock busy"
        except OSError as error:
            result["skipped"][rel] = f"io error: {error}"
    try:
        with write.locked(cfg, write.VIEW_LOCK_SECONDS):
            fix_private(cfg, result)
    except write.Refused:
        result["skipped"][ARCHIVE] = "vault lock busy"
    return result


def summary(result: dict[str, Any]) -> str:
    lines = [f"moved {rel}: {n}" for rel, n in sorted(result["moved"].items())]
    lines += [f"archived {rel}: {n}" for rel, n in sorted(result["archived"].items())]
    lines += [f"private fixed: {rel}" for rel in result["private_fixed"]]
    lines += [f"skipped {rel}: {why}" for rel, why in sorted(result["skipped"].items())]
    if result.get("writes"):
        lines.append(f"undo with juno undo {result['writes'][0]}")
    return "Juno compact:\n" + ("\n".join(lines) if lines else "nothing to move")


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    def body(cfg: config.Config) -> int:
        seg = write.guard(cfg)
        result = run_compact(cfg, seg)
        ledgerio.record(cfg, seg, {"ev": "compact"})
        write.emit(args, result, summary(result))
        return 0

    return write.execute(args, env, body)
