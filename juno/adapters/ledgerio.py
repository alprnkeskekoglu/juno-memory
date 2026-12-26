import contextlib
import hashlib
import json
import os
import time

from juno import config
from juno.adapters import fs, repos, store
from juno.core import ledger, sessionkey
from juno.core.ledger import SIGNALS, Record, Segment


def stamp() -> float:
    return round(time.time(), 3)


def rules_from(cfg: config.Config) -> ledger.Rules:
    return ledger.Rules(
        meaningful_tool_calls=cfg.get_int("thresholds", "meaningful_tool_calls"),
        meaningful_user_turns=cfg.get_int("thresholds", "meaningful_user_turns"),
        dirty_user_turns=cfg.get_int("thresholds", "dirty_user_turns"),
        dirty_tool_calls=cfg.get_int("thresholds", "dirty_tool_calls"),
        preset=cfg.get_str("language", "preset"),
        signals=tuple(s for s in cfg.get_list("thresholds", "meaningful_signals") if s in SIGNALS),
        tickets=repos.tickets_from(cfg),
    )


def ledger_dir(cfg: config.Config) -> str:
    return os.path.join(cfg.state, "ledgers")


def ledger_path(cfg: config.Config, sid: object) -> str | None:
    found = sessionkey.key(sid)
    if found is None:
        return None
    return os.path.join(ledger_dir(cfg), f"{found}.jsonl")


def unrecorded_marker(cfg: config.Config, sid: object) -> str | None:
    """A flag outside the state dir: set when a prompt could not be recorded there."""
    sid = sessionkey.key(sid)
    if sid is None:
        return None
    key = hashlib.sha1(f"{cfg.state}\0{sid}".encode(), usedforsecurity=False).hexdigest()[:20]
    return os.path.join(cfg.env.get("TMPDIR") or "/tmp", f"juno-unrecorded-{os.getuid()}-{key}")


def unrecorded_markers(cfg: config.Config, sid: object) -> list[str]:
    """Every place the flag lives: the hook and the verb may see different TMPDIR values."""
    path = unrecorded_marker(cfg, sid)
    if path is None:
        return []
    return list(dict.fromkeys([path, os.path.join("/tmp", os.path.basename(path))]))


def mark_unrecorded(cfg: config.Config, sid: object) -> None:
    """The prompt may have carried [nosave]; fold() treats the segment as nosave from now on."""
    for path in unrecorded_markers(cfg, sid):
        with contextlib.suppress(OSError):
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))


def append(cfg: config.Config, sid: object, record: Record) -> Record | None:
    path = ledger_path(cfg, sid)
    if path is None:
        return None
    fs.ensure_private_dir(os.path.dirname(path))
    record = dict(record)
    record.setdefault("t", stamp())
    record, data, shrunk = ledger.encode_capped(record)
    if shrunk:
        store.bump_counter(cfg, "ledger_truncated")
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    return record


def lines_of(path: str) -> list[bytes]:
    return (fs.read_bytes(path) or b"").splitlines()


def fold(cfg: config.Config, sid: object) -> Segment:
    path = ledger_path(cfg, sid)
    if path is None:
        return Segment(str(sid), rules_from(cfg))
    seg = ledger.fold_lines(sessionkey.key(sid) or "", lines_of(path), rules_from(cfg))
    seg.nosave = seg.nosave or any(os.path.exists(p) for p in unrecorded_markers(cfg, sid))
    return seg


def first_start(cfg: config.Config, sid: object) -> Record | None:
    """The segment's first `start` record: what the session began with, whatever it resumed as."""
    path = ledger_path(cfg, sid)
    try:
        with open(path or "", "rb") as handle:
            for line in handle:
                if b'"start"' not in line:
                    continue
                with contextlib.suppress(ValueError):
                    rec = json.loads(line)
                    if isinstance(rec, dict) and rec.get("ev") == "start":
                        return rec
    except OSError:
        pass
    return None


def record(cfg: config.Config, seg: Segment, rec: Record) -> Record | None:
    written = append(cfg, seg.sid, rec)
    if written:
        seg.apply(written)
    return written


def exists(cfg: config.Config, sid: object) -> bool:
    path = ledger_path(cfg, sid)
    return path is not None and os.path.isfile(path)


def ledger_ids(cfg: config.Config) -> list[str]:
    try:
        names = os.listdir(ledger_dir(cfg))
    except OSError:
        return []
    stems = [n[:-6] for n in names if n.endswith(".jsonl")]
    return [s for s in stems if sessionkey.key(s) == s]


def mtime(cfg: config.Config, sid: str) -> float:
    path = ledger_path(cfg, sid)
    try:
        return os.stat(path).st_mtime if path else 0.0
    except OSError:
        return 0.0


def maybe_live(cfg: config.Config, seg: Segment, stamp: float, now: float) -> bool:
    """No `end` since the segment's last start and quiet for less than `stub_open_seconds`:
    its session may still be open (idle, not ended), so nothing cards or archives it yet."""
    return seg.ended is None and now - stamp < cfg.get_int("thresholds", "stub_open_seconds")


def live_seg8s(cfg: config.Config, now: float | None = None) -> set[str]:
    """The seg8 of every segment that `maybe_live` holds open."""
    now = time.time() if now is None else now
    window = cfg.get_int("thresholds", "stub_open_seconds")
    found: set[str] = set()
    for sid in ledger_ids(cfg):
        stamp = mtime(cfg, sid)
        if now - stamp < window and maybe_live(cfg, fold(cfg, sid), stamp, now):
            found.add(sessionkey.seg8(sid))
    return found


def synthetic_report(cfg: config.Config) -> dict[str, int]:
    found = {"ledgers": 0, "prompts": 0, "records": 0}
    for sid in ledger_ids(cfg):
        path = ledger_path(cfg, sid)
        raw = fs.read_bytes(path) if path else None
        if raw is None:
            continue
        _, dropped, pids = ledger.scan_synthetic(raw.decode("utf-8", "replace"))
        if dropped:
            found["ledgers"] += 1
            found["prompts"] += len(pids)
            found["records"] += dropped
    return found


def purge_synthetic(cfg: config.Config) -> dict[str, object]:
    done: dict[str, object] = {"ledgers": 0, "prompts": 0, "records": 0, "busy": []}
    busy: list[str] = []
    for sid in ledger_ids(cfg):
        path = ledger_path(cfg, sid)
        if path is None:
            continue
        for _ in range(3):
            raw = fs.read_bytes(path)
            if raw is None:
                break
            kept, dropped, pids = ledger.scan_synthetic(raw.decode("utf-8", "replace"))
            if not dropped:
                break
            store.backup(cfg, path)
            if os.path.getsize(path) != len(raw):
                continue
            fs.atomic_write(path, ("\n".join(kept) + "\n" if kept else "").encode(), 0o600)
            done["ledgers"] = int(str(done["ledgers"])) + 1
            done["prompts"] = int(str(done["prompts"])) + len(pids)
            done["records"] = int(str(done["records"])) + dropped
            break
        else:
            busy.append(sessionkey.seg8(sid))
    done["busy"] = busy
    return done
