import argparse
import contextlib
import json
import re
import time
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from juno import config
from juno.adapters import checks, fs, indexsync, ledgerio, queues, refusallog, replay, staging
from juno.core import fold, privacy, prompts
from juno.core.errors import BUSY, EVIDENCE, FORMAT, SESSION
from juno.core.errors import Refused as Refused
from juno.core.ledger import Segment

LOCK_SECONDS = 2.0
VIEW_LOCK_SECONDS = 5.0
REFUSED = 2


def clean_line(cfg: config.Config, text: str | None, label: str) -> str:
    return privacy.clean_line(text, label, cfg.privacy_prefixes())


def lock_path(cfg: config.Config) -> str:
    return f"{cfg.state}/vault.lock"


@contextlib.contextmanager
def locked(cfg: config.Config, seconds: float = LOCK_SECONDS) -> Iterator[None]:
    replaying = replay.active()
    if replaying and replaying.auto:
        yield
        return
    try:
        with fs.locked(lock_path(cfg), seconds):
            yield
    except TimeoutError:
        raise Refused("the vault is busy (vault.lock held); retry in a moment", BUSY) from None


def guard(cfg: config.Config) -> Segment:
    replaying = replay.active()
    if replaying:
        return replaying.seg
    reason = checks.write_refusal(cfg)
    if reason:
        raise Refused(reason, SESSION)
    return ledgerio.fold(cfg, cfg.env["CLAUDE_CODE_SESSION_ID"])


JOBS = frozenset({"stale-weekly", "iris-learn"})


def guard_job(cfg: config.Config, name: str, rid: str) -> Segment:
    if name not in JOBS:
        raise Refused(f"{name!r} is not a known job", FORMAT)
    reason = checks.job_refusal(cfg, job=name)
    if reason:
        raise Refused(reason, SESSION)
    return ledgerio.fold(cfg, f"{checks.JOB_PREFIX}{name}-{rid}")


def preset(cfg: config.Config) -> str:
    return cfg.get_str("language", "preset")


def find_prompt(cfg: config.Config, seg: Segment, quote: str) -> str:
    folded = fold.fold(quote, preset(cfg))
    for pid, text in seg.quote_sources():
        if folded and folded in fold.fold(text, preset(cfg)):
            return pid
    raise Refused(prompts.quote_miss(quote, typed_raw(seg), preset(cfg)), EVIDENCE)


def typed_raw(seg: Segment) -> list[str]:
    """The user's own text of each main-chain prompt in the segment's transcript, pastes kept
    (the ledger stores prompts paste-stripped). Read only to explain a refused quote; empty
    during a replay or without a readable transcript."""
    if replay.active():
        return []
    from juno.adapters import cardrun
    from juno.core import digest

    found: list[str] = []
    for line in cardrun.transcript_lines(seg.transcript, seg.carded_offset):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("type") != "user":
            continue
        if entry.get("isMeta") or entry.get("isSidechain"):
            continue
        message = entry.get("message")
        text = digest.text_of(message.get("content") if isinstance(message, dict) else None)
        if text.strip() and not prompts.is_synthetic(text):
            found.append(prompts.user_text(text))
    return found


def match_quote(cfg: config.Config, seg: Segment, quote: str, rule: str) -> str:
    problem = fold.quote_problem(
        quote,
        rule,
        preset(cfg),
        cfg.language_list("stopwords"),
        cfg.get_int("caps", "quote_min_chars"),
    )
    if problem:
        raise Refused(problem, EVIDENCE)
    return find_prompt(cfg, seg, quote)


def chosen(cfg: config.Config, seg: Segment, cid: str) -> bool:
    word = re.compile(r"(?<![a-z0-9])" + re.escape(cid) + r"(?![a-z0-9])")
    return any(word.search(fold.fold(text, preset(cfg))) for _, text in seg.quote_sources())


def require_chosen(cfg: config.Config, seg: Segment, items: list[queues.Item]) -> None:
    unchosen = [str(i["id"]) for i in items if not chosen(cfg, seg, str(i["id"]))]
    if unchosen:
        raise Refused(
            f"the user did not choose {', '.join(unchosen)} in this segment: each id must appear "
            "in a prompt the user typed or an AskUserQuestion answer the user chose",
            EVIDENCE,
        )


def today() -> str:
    return time.strftime("%Y-%m-%d")


def emit(args: argparse.Namespace, data: Any, text: str) -> None:
    if getattr(args, "json", False):
        print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(text)


def verb_of(args: argparse.Namespace) -> str:
    verb = str(getattr(args, "juno_verb", "") or "unknown")
    action = getattr(args, "action", None)
    return f"{verb} {action}" if isinstance(action, str) else verb


def refused(cfg: config.Config, args: argparse.Namespace, error: BaseException) -> None:
    """Log a refusal unless the run was a dry run, which must leave the state untouched."""
    if not getattr(args, "dry_run", False):
        refusallog.record(cfg, verb_of(args), error)


def execute(
    args: argparse.Namespace,
    env: Mapping[str, str],
    body: Callable[[config.Config], int],
) -> int:
    cfg = config.load(env)
    try:
        code = body(cfg)
    except (Refused, queues.QueueError) as error:
        refused(cfg, args, error)
        note = ""
        if isinstance(error, Refused):
            note = staging.stage(cfg, verb_of(args), args, error)
        if getattr(args, "json", False):
            print(json.dumps({"error": str(error) + note}))
        else:
            print(checks.refusal_line(str(error) + note))
        return REFUSED
    if code == 0 and not getattr(args, "dry_run", False):
        staging.supersede(cfg, verb_of(args), args)
    indexsync.flush()
    return code
