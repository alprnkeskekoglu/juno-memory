"""Staged writes (spec 8.1b): keep a refused write the user's approval alone can fix, offer it,
and replay it through the verb's own `do` when it is approved or settled automatically."""

import contextlib
import importlib
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from juno import config
from juno.adapters import gate, ledgerio, queues, replay
from juno.core import candidates, privacy, sessionkey, staged
from juno.core.digest import clip
from juno.core.errors import CAP, EVIDENCE, PRIVACY, Refused
from juno.core.ledger import Segment

if TYPE_CHECKING:
    import argparse


def fields_of(spec: staged.Spec, args: argparse.Namespace) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for name in spec.fields:
        value = getattr(args, name, None)
        if isinstance(value, (list, tuple)):
            value = [str(v) for v in value] or None
        if value not in (None, ""):
            found[name] = value
    return found


def eligible(verb: str, args: argparse.Namespace) -> bool:
    if getattr(args, "dry_run", False):
        return False
    if verb == "decision":
        return args.supersedes is None
    if verb == "project":
        return args.section != "runtime" and not args.block_file
    return verb in staged.VERBS


def target_of(spec: staged.Spec, fields: dict[str, Any]) -> str:
    return " ".join(staged.strings({n: fields.get(n) for n in spec.target}))


def message(state: str, cid: str, code: str, why: str, held: bool = False) -> str:
    if state == "queued" and held:
        return (
            f"; held as {cid}: written at a session start once threads.md has a free slot "
            "(close answered threads: `juno thread pending`)"
        )
    if state == "queued" and code == EVIDENCE:
        return (
            f"; staged as {cid}: ask the user now and run `juno rule accept {cid}`, or it is "
            "offered at the next session start"
        )
    if state == "queued":
        return f"; staged as {cid}: it is written automatically at the next session start"
    if state == "known":
        return f"; already staged as {cid}"
    return f"; not staged: {why}"


def stage(cfg: config.Config, verb: str, args: argparse.Namespace, error: Refused) -> str:
    """Stage the refused call; the text to add to the refusal line, empty when it is not staged."""
    spec = staged.VERBS.get(verb)
    if spec is None or error.code not in staged.CODES or not eligible(verb, args):
        return ""
    full = error.code == CAP and error.kind in ("file", "tag")
    if full and verb != "thread add":
        return ""  # a full file or tag: approval alone cannot fix it
    sid = cfg.env.get("CLAUDE_CODE_SESSION_ID", "")
    if not sid or not ledgerio.exists(cfg, sid):
        return ""
    seg = ledgerio.fold(cfg, sid)
    fields = fields_of(spec, args)
    texts = staged.strings(fields)
    if seg.nosave or seg.private or not texts:
        return ""
    if any(len(t) > staged.FIELD_CHARS or privacy.scan(t, gate.prefixes(cfg)) for t in texts):
        return ""
    anchor = f"segment {sessionkey.seg8(sid)}"
    if error.code != EVIDENCE and spec.user_only is not None:
        try:
            anchor = gate.anchor(cfg, seg, args.evidence, spec.user_only)
        except Refused:
            return ""
    cid = staged.item_id(verb, fields, cfg.get_str("language", "preset"))
    item: dict[str, Any] = {
        "id": cid,
        "kind": staged.KIND,
        "verb": verb,
        "fields": fields,
        "target": target_of(spec, fields),
        "reason_kind": error.code,
        "reason": clip(str(error), staged.REASON_CHARS),
        "anchor": anchor,
        "sid": sid,
        "seg8": sessionkey.seg8(sid),
    }
    if full:
        item["cap"] = error.kind  # a held thread: a free slot writes it (#75)
    state, why = enqueue(cfg, seg, item)
    return message(state, cid, error.code, why, full) if state else ""


def enqueue(cfg: config.Config, seg: Segment, item: candidates.Item) -> tuple[str, str]:
    """Add `item` to the staged queue: (state, why) as `staged.add` says, ("", "") on an error."""
    now = time.time()
    try:
        with queues.locked(cfg, queues.RULES, 2.0):
            queue = queues.read(cfg, queues.RULES)
            queue[:] = candidates.prune(queue, now)
            state, why = staged.add(queue, item, seg.sid, now)
            queues.write(cfg, queues.RULES, queue)
        if state == "queued":
            ledgerio.record(cfg, seg, {"ev": "staged", "id": item["id"]})
    except OSError, queues.QueueError:
        return "", ""
    return state, why


def hold_threads(cfg: config.Config, seg: Segment, held: list[dict[str, str]]) -> list[str]:
    """Stage the threads a card run could not open because threads.md (`reason` cap) or the tag
    (`reason` tag) was full, so a free slot writes them (#75); the ids queued."""
    if seg.nosave or seg.private:
        return []
    spec = staged.VERBS["thread add"]
    preset = cfg.get_str("language", "preset")
    out: list[str] = []
    for found in held:
        fields: dict[str, Any] = {"tag": [found["tag"]], "text": found["text"]}
        if privacy.scan(found["text"], gate.prefixes(cfg)) or not found["tag"]:
            continue
        cid = staged.item_id("thread add", fields, preset)
        kind = "file" if found.get("reason") == "cap" else "tag"
        item = {
            "id": cid,
            "kind": staged.KIND,
            "verb": "thread add",
            "fields": fields,
            "target": target_of(spec, fields),
            "reason_kind": CAP,
            "reason": "threads.md is full" if kind == "file" else f"{found['tag']} is full",
            "anchor": f"segment {seg.seg8}",
            "sid": seg.sid,
            "seg8": seg.seg8,
            "cap": kind,
        }
        if enqueue(cfg, seg, item)[0] == "queued":
            out.append(cid)
    return out


def supersede(cfg: config.Config, verb: str, args: argparse.Namespace) -> None:
    """A successful write of the same item closes its staged copy."""
    spec = staged.VERBS.get(verb)
    if spec is None or not eligible(verb, args):
        return
    cid = staged.item_id(verb, fields_of(spec, args), cfg.get_str("language", "preset"))
    with contextlib.suppress(OSError, queues.QueueError):
        if not any(i["id"] == cid for i in queues.pending(cfg, queues.RULES)):
            return
        with queues.locked(cfg, queues.RULES, 2.0):
            queue = queues.read(cfg, queues.RULES)
            if staged.supersede(queue, cid, time.time()):
                queues.write(cfg, queues.RULES, queue)


def run(cfg: config.Config, item: candidates.Item, context: replay.Replay) -> None:
    """The verb's own `do` with the stored fields; raises what the verb refuses."""
    spec = staged.VERBS.get(str(item.get("verb")))
    fields = item.get("fields")
    if spec is None or not isinstance(fields, dict) or not set(fields) <= set(spec.fields):
        raise Refused(f"staged {item['id']} names no known verb or field")
    if any(privacy.scan(t, gate.prefixes(cfg)) for t in staged.strings(fields)):
        raise Refused(f"staged {item['id']} no longer passes the privacy scan", PRIVACY)
    args = SimpleNamespace(**{**spec.defaults, **{n: fields.get(n) for n in spec.fields}})
    module = importlib.import_module(f"juno.cmd.{spec.module}")
    with replay.running(context):
        getattr(module, spec.func)(cfg, args)


def settle(cfg: config.Config, item: candidates.Item, context: replay.Replay) -> str:
    """Replay `item`; "accepted", "pending" (a refusal the user's approval can still fix, the
    item stays queued with the new reason) or "failed"."""
    try:
        run(cfg, item, context)
    except Refused as error:
        item.update(reason_kind=error.code, reason=clip(str(error), staged.REASON_CHARS))
        if item.get("cap") and not (error.code == CAP and error.kind in ("file", "tag")):
            item.pop("cap")  # no longer waiting for a slot: offered like any refused write
        if error.code in staged.CODES:
            item["auto_failed"] = True
            return "pending"
        item.update(status="failed", decided_t=time.time())
        return "failed"
    item.update(status="accepted", decided_t=time.time())
    return "accepted"


def accept(cfg: config.Config, seg: Segment, item: candidates.Item) -> str:
    """The user chose `item` in this segment: write it with that choice as its evidence."""
    proof = gate.staged_evidence(seg, item, cfg.get_str("language", "preset"))
    context = replay.Replay(seg, f"user {proof.split()[-1]}", proof, {"candidate": str(item["id"])})
    state = settle(cfg, item, context)
    cid = item["id"]
    if state == "accepted":
        return f"Juno: staged {cid} accepted"
    return f"Juno: staged {cid} not written ({state}): {item.get('reason')}"
