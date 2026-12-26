import contextlib
import json
import os
import time
from collections.abc import Callable, Iterator
from typing import Any

from juno import config
from juno.adapters import (
    armseg,
    armsio,
    autolink,
    cardjob,
    cardwrite,
    cmdseqio,
    evidenceio,
    fs,
    guardpropose,
    handoffcompact,
    hubsio,
    indexsync,
    learnio,
    learnkinds,
    ledgerio,
    modelcall,
    privacyack,
    procrunio,
    skillsync,
    store,
    threadwatch,
    transcriptscan,
)
from juno.core import (
    cardfmt,
    digest,
    extract,
    glossarylearn,
    ownruns,
    privacy,
    routing,
    selfmodel,
    vaultfmt,
)
from juno.core.ledger import Segment

TRANSCRIPT_BYTES = 8 * 1024 * 1024
RUN_DAYS = 30
SECTION_KEYS = ("card", *learnkinds.KEYS)

Call = Callable[[config.Config, str, float], tuple[str, float]]


def none_sections() -> dict[str, str]:
    return dict.fromkeys(SECTION_KEYS, "none")


@contextlib.contextmanager
def segment_lock(cfg: config.Config, sid: str) -> Iterator[bool]:
    import fcntl

    found = cardjob.job_paths(cfg, sid)
    if found is None:
        yield False
        return
    fs.ensure_private_dir(cardjob.cards_dir(cfg))
    fd = os.open(found[1], os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        yield False
        return
    try:
        yield True
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def append_run(cfg: config.Config, row: dict[str, Any]) -> None:
    fs.append_log(
        os.path.join(cardjob.cards_dir(cfg), cardjob.RUNS_FILE),
        json.dumps(row, ensure_ascii=False, sort_keys=True),
        1 << 30,
    )


def prune_runs(cfg: config.Config, now: float | None = None) -> None:
    stamp = now or time.time()
    rows = cardjob.read_runs(cfg)
    kept = [r for r in rows if stamp - r["t"] <= RUN_DAYS * 86400]
    if len(kept) != len(rows):
        text = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in kept)
        fs.atomic_write(
            os.path.join(cardjob.cards_dir(cfg), cardjob.RUNS_FILE), text.encode("utf-8"), 0o600
        )


def transcript_lines(path: object, start: int | None = None) -> list[str]:
    if not isinstance(path, str) or not path.endswith(".jsonl") or not os.path.isabs(path):
        return []
    try:
        if not os.path.isfile(path):
            return []
        with open(path, "rb") as handle:
            size = os.path.getsize(path)
            floor = start if start is not None and 0 <= start <= size else 0
            handle.seek(max(floor, size - TRANSCRIPT_BYTES))
            data = handle.read(TRANSCRIPT_BYTES)
    except OSError:
        return []
    return data.decode("utf-8", "replace").splitlines()


def build(
    cfg: config.Config, seg: Segment, targets: list[routing.Target], transcript: object
) -> str:
    return build_with_commands(cfg, seg, targets, transcript)[0]


def build_with_commands(
    cfg: config.Config, seg: Segment, targets: list[routing.Target], transcript: object
) -> tuple[str, list[tuple[str, bool]], list[glossarylearn.Search], list[tuple[str, str]]]:
    """The digest, every main-chain Bash command of the segment with whether it failed
    (procedures are grounded on what ran, not on the clipped digest), the vault searches with
    what they found (the glossary kind's search retries), and each failed command as typed with
    its output, subagents included (guards)."""
    lines = transcript_lines(transcript, seg.carded_offset)
    home = os.path.expanduser("~")
    facts = digest.facts_from_lines(lines, home)
    commands = [(e.text, e.failed) for e in facts.events if e.kind == "bash"]
    failures = [(e.raw or e.text, e.output) for e in facts.events if e.kind == "bash" and e.failed]
    failures += transcriptscan.subagent_failures(cfg, transcript)
    searches = glossarylearn.searches(
        [(e.kind, e.raw or e.text, e.output) for e in facts.events if e.kind in ("user", "bash")],
        cfg.vault,
        home,
    )
    text = digest.build_digest(
        seg,
        facts,
        cardwrite.existing_card(cfg, targets, seg.seg8),
        cfg.get_int("handoff", "digest_chars"),
        cfg.language_list("user_cues"),
        cfg.language_list("self_cues"),
        cfg.get_int("handoff", "ticket_chars") if learnio.enabled(cfg) else 0,
    )
    try:
        typed = [(e.raw or e.text, e.failed) for e in facts.events if e.kind == "bash"]
        repeated = cmdseqio.hint(cfg, seg.sid, typed)
    except OSError as exc:
        store.log_error(cfg, "cmdseq", exc)
        repeated = ""
    try:
        runs = [(e.raw or e.text, e.text, e.failed) for e in facts.events if e.kind == "bash"]
        times = [e.t for e in facts.events if e.kind == "bash"]
        said = [e.output for e in facts.events if e.kind == "bash"]
        broke = procrunio.track(cfg, seg, runs, times, facts.slash, said)
        if seg.procs_fired or seg.procs_used:
            skillsync.maybe_reconcile(cfg)  # a clean run earns, two failures take it back
    except OSError as exc:
        store.log_error(cfg, "procrun", exc)
        broke = ""
    try:
        known = guardpropose.hint(cfg, seg, failures) if learnio.enabled(cfg) else ""
    except Exception as exc:
        store.log_error(cfg, "guard-hint", exc)
        known = ""
    extra = "\n\n".join(t for t in (repeated, broke, known) if t)
    return (text + "\n\n" + extra if extra else text), commands, searches, failures


def assistant_turns(
    cfg: config.Config, transcript: object, start: int | None = None
) -> tuple[list[tuple[int, str]], int] | None:
    if armsio.running_feature(cfg, "self") is None:
        return None
    facts = digest.facts_from_lines(transcript_lines(transcript, start), os.path.expanduser("~"))
    shown, total = selfmodel.label_turns([e.text for e in facts.events if e.kind == "assistant"])
    return (shown, total) if total else None


def prompt_for(
    cfg: config.Config,
    seg: Segment,
    targets: list[routing.Target],
    text: str,
    stamp: str,
    naming: bool,
    extracting: bool,
    turns: tuple[list[tuple[int, str]], int] | None = None,
) -> str:
    target = targets[0]
    return cardfmt.build_prompt(
        name="Juno",
        seg8=seg.seg8,
        key=str(target["key"]),
        repos=list(target["repos"]),
        tickets=list(target["tickets"]),
        format_text=cardfmt.card_format(
            store.read_text(os.path.join(cfg.vault, "core.md")),
            store.read_text(os.path.join(cfg.vault, "protocol", "handoffs.md")),
        ),
        stamp=stamp,
        digest=text,
        fence="data-" + os.urandom(6).hex(),
        naming=cardwrite.handoff_names(cfg) if naming else None,
        extract_lines=learnio.instructions(cfg, seg, text, turns) if extracting else [],
        state_text=learnio.vault_state(cfg, seg, text, turns) if extracting else "",
    )


def write_valid_card(
    cfg: config.Config,
    seg: Segment,
    targets: list[routing.Target],
    card_text: str,
    stamp: str,
    naming: bool,
    out: dict[str, Any],
    reason: object = None,
) -> list[str]:
    chosen, body = cardfmt.split_file_line(card_text)
    body, out["links_unlinked"] = cardfmt.fix_links(body)
    body = cardfmt.normalise_heading(body, seg.seg8, str(targets[0]["key"]), stamp)
    prefixes = cfg.privacy_prefixes()
    acked = privacyack.hashes(cfg)
    key = str(targets[0]["key"])
    try:
        body = cardfmt.validate_card(body, seg.seg8, key, stamp, prefixes, acked)
    except cardfmt.Failed as exc:
        masked, counts = cardfmt.mask_private(body, seg.seg8, str(exc), prefixes, acked)
        if not counts:
            raise
        body = cardfmt.validate_card(masked, seg.seg8, key, stamp, prefixes, acked)
        out["masked"] = counts
    body = autolink.link_card(cfg, body)
    if not naming and not seg.card_files and key == "-":
        targets = routing.card_targets(seg, vaultfmt.items(vaultfmt.card_field(body, "Repos")))
    if naming:
        slug = cardfmt.valid_slug(chosen, cardwrite.reserved_names(cfg))
        targets = [dict(targets[0], path=f"handoffs/{slug or 'misc'}.md")]
        out["file_choice"] = chosen
    paths = cardwrite.write_card(cfg, seg, targets, body)
    rels = [store.rel(cfg, p) for p in paths]
    compacted = handoffcompact.after_card(cfg, seg, rels)
    if compacted["moved"]:
        out["compacted"] = compacted["moved"]
    card: dict[str, Any] = {"ev": "card", "path": ",".join(rels), "job": True}
    if reason == "compact":
        card["reason"] = reason
    ledgerio.append(cfg, seg.sid, card)
    return rels


def rejected_draft(cfg: config.Config, card_text: str) -> str:
    """The head of a rejected draft for `juno doctor`, or "" when it holds private text."""
    head = " ".join(card_text.split())[: cardfmt.REJECTED_CHARS]
    return "" if privacy.scan(head, cfg.privacy_prefixes(), privacyack.hashes(cfg)) else head


def repair(
    cfg: config.Config, call: Call, card_text: str, budget: float, spent: float, out: dict[str, Any]
) -> tuple[str, float]:
    """One more model call on the rejected card alone; the first answer's extraction is kept."""
    out["repair"] = True
    left = round(budget - spent, 2)
    if left < cfg.get_float("handoff", "min_run_usd"):
        raise cardfmt.Failed(cardfmt.SECOND_PERSON)
    try:
        answer, more = call(
            cfg, cardfmt.repair_prompt(card_text, "data-" + os.urandom(6).hex()), left
        )
    except cardfmt.Failed as exc:
        out["cost_usd"] = round(spent + exc.cost, 4)
        raise cardfmt.Failed(cardfmt.SECOND_PERSON) from None
    out["cost_usd"] = round(spent + more, 4)
    return extract.split_extract(answer)[0], spent + more


def make_card(
    cfg: config.Config, sid: str, job: dict[str, Any], call: Call = modelcall.call_model
) -> dict[str, Any]:
    seg = ledgerio.fold(cfg, sid)
    reason: str | None
    if seg.private:
        reason = "private"
    elif seg.nosave:
        reason = "nosave"
    else:
        reason = None if seg.dirty else "card current"
    if reason:
        return {"status": "skipped", "error": reason, "sections": none_sections()}
    targets = routing.card_targets(seg)
    naming = not seg.card_files and [t["path"] for t in targets] == ["handoffs/misc.md"]
    stamp = routing.local_stamp()
    extracting = learnio.enabled(cfg)
    text, commands, searches, failures = build_with_commands(
        cfg, seg, targets, job.get("transcript")
    )
    turns = assistant_turns(cfg, job.get("transcript"), seg.carded_offset) if extracting else None
    prompt = prompt_for(cfg, seg, targets, text, stamp, naming, extracting, turns)
    budget = cardfmt.number(job.get("max_budget_usd"), 0.0)
    answer, cost = call(cfg, prompt, budget)
    card_text, raw = extract.split_extract(answer) if extracting else (answer, None)
    out: dict[str, Any] = {"status": "ok", "cost_usd": round(cost, 4), "files": [], "error": None}
    sections = none_sections()
    try:
        try:
            out["files"] = write_valid_card(
                cfg, seg, targets, card_text, stamp, naming, out, job.get("reason")
            )
        except cardfmt.Failed as exc:
            if str(exc) != cardfmt.SECOND_PERSON:
                raise
            out["rejected"] = rejected_draft(cfg, card_text)
            card_text, cost = repair(cfg, call, card_text, budget, cost, out)
            out["files"] = write_valid_card(
                cfg, seg, targets, card_text, stamp, naming, out, job.get("reason")
            )
            out.pop("rejected", None)
        sections["card"] = "ok"
    except cardfmt.Failed as exc:
        out.update(status="failed", error=str(exc)[:300])
        sections["card"] = f"dropped:{str(exc)[:80]}"
    if extracting:
        out["prompt_chars"] = len(prompt)
        result, extracted = learnio.apply(
            cfg,
            seg,
            raw,
            text,
            out["files"] or seg.card_files,
            turns=turns,
            commands=commands,
            searches=searches,
            ran=ownruns.runs(transcript_lines(job.get("transcript"), seg.carded_offset), sid),
            failures=failures,
        )
        out.update(result)
        try:
            out["guard_candidates"] = guardpropose.propose(cfg, seg, failures)
        except Exception as exc:
            store.log_error(cfg, "card-learn.guards", exc)
        sections.update(extracted)
    try:
        evidenceio.settle(cfg, seg)
    except Exception as exc:
        store.log_error(cfg, "evidence.settle", exc)
    out["sections"] = sections
    return out


def run_locked(
    cfg: config.Config, sid: str, job: dict[str, Any], call: Call = modelcall.call_model
) -> int:
    start = time.time()
    job.update(status="running", pid=os.getpid(), started=start)
    job.pop("token", None)
    cardjob.write_job(cfg, sid, job)
    row: dict[str, Any] = {
        "t": start,
        "sid": sid,
        "status": "failed",
        "cost_usd": 0.0,
        "error": None,
        "files": [],
        "sections": none_sections(),
    }
    arms = armsio.arms_for(cfg, sid)
    if arms:
        row["arms"] = arms
    try:
        row.update(make_card(cfg, sid, job, call))
    except cardfmt.Failed as exc:
        row.update(error=str(exc)[:300], cost_usd=round(exc.cost, 4))
        row["sections"] = {**none_sections(), "card": f"dropped:{str(exc)[:80]}"}
    except Exception as exc:
        row["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        store.log_error(cfg, "card-run", exc)
    if row["status"] != "skipped":
        hubsio.rebuild(cfg)
        indexsync.note(cfg)  # hub files change outside the gate
    row["thread_scan"] = scan_threads(cfg)
    indexsync.flush()
    row["seconds"] = round(time.time() - start, 1)
    append_run(cfg, row)
    try:
        armseg.sweep(cfg)
    except Exception as exc:
        store.log_error(cfg, "arm-segments", exc)
    job.update(
        status="done" if row["status"] == "ok" else row["status"],
        finished=time.time(),
        error=row["error"],
        files=row["files"],
        cost_usd=row["cost_usd"],
    )
    if row.get("masked"):
        job["masked"] = row["masked"]
    else:
        job.pop("masked", None)
    cardjob.write_job(cfg, sid, job)
    prune_runs(cfg)
    return 0 if row["status"] in ("ok", "skipped") else 1


def scan_threads(cfg: config.Config) -> dict[str, Any]:
    try:
        return dict(threadwatch.scan(cfg))
    except Exception as exc:
        store.log_error(cfg, "thread-scan", exc)
        return {"error": type(exc).__name__}


def run(cfg: config.Config, sid: str, token: str, call: Call = modelcall.call_model) -> int:
    import hmac

    job = cardjob.read_job(cfg, sid)
    if not job.get("token") or not hmac.compare_digest(str(job["token"]), token):
        cardjob.log_decision(cfg, sid, "run", "failed", "token mismatch")
        return 1
    with segment_lock(cfg, sid) as held:
        if held:
            return run_locked(cfg, sid, job, call)
    cardjob.log_decision(cfg, sid, "run", "failed", "lock busy")
    return 1
