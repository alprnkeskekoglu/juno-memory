"""State of the evidence behind vault lines (`core/evidence`, #129): `evidence.json` holds the
excerpts per write id, `evidence-doubts.json` the doubtful lines. The vault never holds either.

`gate.commit` calls `follow` after every write, so an excerpt goes where its line goes: a changed
or merged line inherits it, a forgotten one archives it, an undo brings it back."""

import contextlib
import json
import os
import time
from collections.abc import Collection, Iterable
from typing import Any

from juno import config
from juno.adapters import fs, ledgerio, store, usageio, writelog
from juno.core import evidence, linekey, sessionkey, writegate
from juno.core.ledger import Segment

FILE = "evidence.json"
DOUBTS_FILE = "evidence-doubts.json"
LOCK_FILE = "evidence.lock"
LOCK_SECONDS = 2.0
TAIL_BYTES = 2 * 1024 * 1024  # of the transcript a write looks at
RUNS_KEPT = 400
SAID = ("pitfall", "knowledge", "project", "fix", "merge")  # verbs whose text a session vouches for
Entry = dict[str, Any]
RUNS: dict[tuple[str, int, int], list[evidence.Run]] = {}


def load(cfg: config.Config, name: str, key: str) -> dict[str, Entry]:
    rows = store.read_json_dict(os.path.join(cfg.state, name)).get(key)
    return {k: v for k, v in rows.items() if isinstance(v, dict)} if isinstance(rows, dict) else {}


def writes(cfg: config.Config) -> dict[str, Entry]:
    """Write id -> `{t, sid8, rel, transcript, lines: {key: {text, excerpts, by?}}}`; `by` is the
    write that took the line away."""
    found = load(cfg, FILE, "writes")
    return {w: e for w, e in found.items() if isinstance(e.get("lines"), dict)}


def doubts(cfg: config.Config) -> dict[str, Entry]:
    """Line key -> `{id, rel, reasons, t}`, or `{confirmed}` after the user confirmed the line."""
    return load(cfg, DOUBTS_FILE, "lines")


def save(cfg: config.Config, name: str, key: str, rows: dict[str, Entry]) -> None:
    path = os.path.join(cfg.state, name)
    if os.path.exists(path) and not store.read_json_dict(path):
        with contextlib.suppress(OSError):
            os.replace(path, path + ".broken")  # never overwrite what could still be repaired
    fs.ensure_private_dir(cfg.state)
    text = json.dumps({"v": 1, key: rows}, ensure_ascii=False, sort_keys=True) + "\n"
    fs.atomic_write(path, text.encode("utf-8"), 0o600)


def locked(cfg: config.Config) -> contextlib.AbstractContextManager[None]:
    fs.ensure_private_dir(cfg.state)
    return fs.locked(os.path.join(cfg.state, LOCK_FILE), LOCK_SECONDS)


def runs_of(seg: Segment, whole: bool = False) -> list[evidence.Run]:
    """The main chain's Bash calls of the segment, or of the whole session."""
    from juno.adapters import cardrun
    from juno.core import digest

    path = seg.transcript
    try:
        size = os.path.getsize(path) if path else 0
    except OSError:
        return []
    start = 0 if whole else max(seg.carded_offset or 0, size - TAIL_BYTES)
    stamp = (str(path), start, size)
    if stamp not in RUNS:
        facts = digest.facts_from_lines(cardrun.transcript_lines(path, start), "")
        RUNS.clear()
        RUNS[stamp] = [
            evidence.Run(e.raw or e.text, e.failed, e.output)
            for e in facts.events
            if e.kind == "bash"
        ][-RUNS_KEPT:]
    return RUNS[stamp]


def excerpt_of(cfg: config.Config, seg: Segment, line: str, proof: str) -> Entry | None:
    """The excerpt a new line rests on: the command and its error, else the user's words, else the
    evidence as it was given."""
    prefixes, home = cfg.privacy_prefixes(), os.path.expanduser("~")
    text = evidence.cited(line)
    pid = evidence.SRC_USER_RE.search(line) or evidence.SRC_USER_RE.search(proof)
    sources = seg.quote_sources()
    if not text and not pid:
        text = proof
    runs = runs_of(seg) if text else []
    at = evidence.match(runs, text, linekey.statement(line)) if runs else None
    if at is not None:
        found = evidence.run_excerpt(runs[at], prefixes, home)
        return {"text": found} | ({"failed": True} if runs[at].failed else {})
    folded = " ".join(text.casefold().split())
    for source_pid, typed in sources:
        flat = " ".join(typed.casefold().split())
        if (len(folded) >= 8 and folded in flat) or (not text and pid and pid[1] == source_pid):
            return {"text": evidence.words_excerpt(typed, text, prefixes, home)}
    if not text:
        return None
    return {"text": evidence.clip(evidence.clean(text, prefixes, home), evidence.EXCERPT_CHARS)}


def vouched(seg: Segment, verb: str, extra: dict[str, Any], proof: str) -> bool:
    """The write states something this session saw; an automatic settling, a move or the stale
    fixer only handles lines others wrote. `[nosave]` and private segments leave nothing."""
    if seg.nosave or seg.private or verb not in SAID or extra.get("of"):
        return False
    actor = str(extra.get("actor") or "")
    return actor in ("", "job:card") and not proof.startswith(("auto:", "import:"))


def follow(
    cfg: config.Config,
    seg: Segment,
    wid: str,
    verb: str,
    rel: str,
    old: str,
    new: str,
    proof: str,
    extra: dict[str, Any],
) -> None:
    """Keep the excerpts of `rel` with its lines after the write `wid`."""
    if not evidence.tracked(rel) or not cfg.get_bool("evidence", "store"):
        return
    before, after = evidence.lines_of(old), evidence.lines_of(new)
    gone = [k for k in before if k not in after]
    vouch = vouched(seg, verb, extra, proof)
    had = set(before.values())
    changed = [k for k, x in after.items() if k not in before or (vouch and x not in had)]
    undone = str(extra.get("of") or "")
    if not gone and not changed and not undone:
        return
    fresh = {k: excerpt_of(cfg, seg, after[k], proof) for k in changed} if vouch else {}
    now = round(time.time(), 3)
    with locked(cfg):
        rows = writes(cfg)
        if undone:
            undo(rows, wid, undone)
            save(cfg, FILE, "writes", rows)
            return
        parents = ancestry(old, new, verb)
        inherited = {
            k: [x for p in {k, *parents.get(k, ())} for x in held(rows, p, str(extra.get("link")))]
            for k in changed
        }
        archive(rows, gone, wid)
        lines: dict[str, Entry] = {}
        for k in changed:
            item = fresh.get(k)
            own = [{**item, "id": wid, "t": now, "sid8": seg.seg8}] if item else []
            for x in own:
                x |= {"transcript": seg.transcript} if seg.transcript else {}
            kept = evidence.merged([*inherited[k], own])
            if kept:
                text = evidence.clip(linekey.statement(after[k]), evidence.TEXT_CHARS)
                archive(rows, [k], wid)  # the newer write carries the line from here on
                lines[k] = {"text": text, "excerpts": kept}
        if lines:
            rows[wid] = {"t": now, "sid8": seg.seg8, "rel": rel, "lines": lines}
        save(cfg, FILE, "writes", rows)
        carry_doubts(cfg, rel, changed, parents, vouch and extra.get("actor") == "job:card")
        if vouch:
            newer(cfg, rows, rel, [after[k] for k in changed if k not in before], after)


def ancestry(old: str, new: str, verb: str) -> dict[str, set[str]]:
    """New line key -> the keys of the lines it replaced: those of its own hunk; for a merge every
    line that went."""
    found: dict[str, set[str]] = {}
    hunks = writegate.hunks(old, new)
    kept = set(evidence.lines_of(new))
    every = {k for h in hunks for k in evidence.lines_of("\n".join(h.old))} - kept
    for hunk in hunks:
        gone = set(evidence.lines_of("\n".join(hunk.old))) - kept
        for k in evidence.lines_of("\n".join(hunk.new)):
            found[k] = every if verb == "merge" else gone
    return found


def held(rows: dict[str, Entry], k: str, link: str) -> list[list[Entry]]:
    """The excerpts of a live line, or of one the linked write just took out of another file."""
    out = []
    for entry in rows.values():
        line = entry["lines"].get(k)
        if isinstance(line, dict) and line.get("by") in (None, link):
            out.append([x for x in line.get("excerpts") or [] if isinstance(x, dict)])
    return out


def archive(rows: dict[str, Entry], gone: Iterable[str], wid: str) -> None:
    for k in gone:
        for entry in rows.values():
            if isinstance(line := entry["lines"].get(k), dict) and not line.get("by"):
                line["by"] = wid


def undo(rows: dict[str, Entry], wid: str, undone: str) -> None:
    """The excerpts `undone` archived live again; its own go with its lines."""
    for entry in rows.values():
        for line in entry["lines"].values():
            if isinstance(line, dict) and line.get("by") == undone:
                del line["by"]
    for line in rows.get(undone, {"lines": {}})["lines"].values():
        if isinstance(line, dict):
            line.setdefault("by", wid)


def carry_doubts(
    cfg: config.Config, rel: str, changed: list[str], parents: dict[str, set[str]], job: bool
) -> None:
    """A moved line keeps its mark in the new file, and a rewording by the card run does not clear
    one; a correction by the user or the stale fixer does."""
    marks = doubts(cfg)
    touched = False
    for k in changed:
        source = marks.get(k) or next(
            (marks[p] for p in sorted(parents.get(k, ())) if job and p in marks), None
        )
        if source and source.get("reasons") and (k not in marks or source.get("rel") != rel):
            marks[k] = {**source, "rel": rel}
            touched = True
    if touched:
        save(cfg, DOUBTS_FILE, "lines", marks)


def id_of(cfg: config.Config, rows: dict[str, Entry], k: str) -> str:
    """The write that a line comes from: by its excerpt, else by the write log."""
    live = [w for w, e in rows.items() if k in e["lines"] and not e["lines"][k].get("by")]
    if live:
        return max(live, key=lambda w: float(rows[w].get("t") or 0))
    for rec in reversed(writelog.read(cfg)):
        if rec.get("verb") == "undo" or not evidence.tracked(str(rec.get("file"))):
            continue
        for hunk in writegate.decode(rec.get("hunks")):
            if k in evidence.lines_of("\n".join(hunk.new)):
                return str(rec.get("id"))
    return ""


def mark(
    cfg: config.Config, rows: dict[str, Entry], rel: str, k: str, reason: str, again: bool = True
) -> bool:
    """Call the line with the key `k` doubtful. A profile line is not marked: packs inject it
    without a suffix. `again`: also after the user confirmed it, because this is news."""
    if rel.startswith("projects/"):
        return False
    marks = doubts(cfg)
    entry = marks.get(k) or {}
    if reason in (entry.get("reasons") or ()) or (entry.get("confirmed") and not again):
        return False
    wid = str(entry.get("id") or "") or id_of(cfg, rows, k)
    if not wid:
        return False
    reasons = [*(entry.get("reasons") or ()), reason]
    marks[k] = {"id": wid, "rel": rel, "reasons": reasons, "t": round(time.time(), 3)}
    save(cfg, DOUBTS_FILE, "lines", marks)
    return True


def newer(
    cfg: config.Config, rows: dict[str, Entry], rel: str, added: list[str], after: dict[str, str]
) -> None:
    preset, stop = cfg.get_str("language", "preset"), cfg.language_list("stopwords")
    fresh = {linekey.key(x) for x in added}
    for line in added:
        for k, other in after.items():
            if k not in fresh and evidence.disputes(
                linekey.statement(line), linekey.statement(other), preset, stop
            ):
                mark(cfg, rows, rel, k, evidence.NEWER)


def settle(cfg: config.Config, seg: Segment) -> None:
    """At session end: mark the session's lines whose failure was never resolved or that the user
    disputed after they were written; a failure that was resolved since clears its mark."""
    if seg.nosave or seg.private:
        return
    mine = {w: e for w, e in writes(cfg).items() if e.get("sid8") == seg.seg8}
    if not mine:
        return
    said = typed_after(cfg, seg.sid)
    preset, stop = cfg.get_str("language", "preset"), cfg.language_list("stopwords")
    prefixes, home = cfg.privacy_prefixes(), os.path.expanduser("~")
    runs: list[evidence.Run] | None = None
    from juno.core import digest, fold

    cues = cfg.language_list("user_cues")
    with locked(cfg):
        rows = writes(cfg)
        for wid, entry in mine.items():
            for k, line in entry["lines"].items():
                if line.get("by"):
                    continue
                text, own = str(line.get("text")), line.get("excerpts") or []
                about = evidence.words(text, preset, stop)
                if any(
                    fold.has_cue(p, cues, preset)
                    and len(about & evidence.words(p, preset, stop)) >= 2
                    for p in said.get(wid, ())
                ):
                    mark(cfg, rows, entry["rel"], k, evidence.CORRECTED, again=False)
                broke = [x["text"] for x in own if x.get("failed") and x.get("id") == wid]
                if not broke:
                    continue
                runs = runs_of(seg, whole=True) if runs is None else runs
                shown = [evidence.run_excerpt(r, prefixes, home) if r.failed else "" for r in runs]
                at = [i for i, x in enumerate(shown) if x == broke[-1]]
                if not at or digest.DENIAL_RE.search(runs[at[-1]].output[:300]):
                    continue  # a refused call is no failure that a later one resolves
                if evidence.unresolved(runs, at[-1]):
                    mark(cfg, rows, entry["rel"], k, evidence.UNRESOLVED, again=False)
                else:
                    clear(cfg, [k], evidence.UNRESOLVED)


def typed_after(cfg: config.Config, sid: str) -> dict[str, list[str]]:
    """Write id -> the prompts the user typed after it, from the session's ledger."""
    path = ledgerio.ledger_path(cfg, sid)
    found: dict[str, list[str]] = {}
    for line in ((fs.read_bytes(path) if path else None) or b"").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        if rec.get("ev") == "vault_write":
            found.setdefault(str(rec.get("id")), [])
        elif rec.get("ev") == "prompt" and isinstance(rec.get("text"), str):
            for texts in found.values():
                texts.append(rec["text"])
    return found


def disputed(cfg: config.Config, rel: str, shown: Collection[str]) -> None:
    """The session-end judge saw these injected lines of `rel` contradicted (#125)."""
    if not cfg.get_bool("evidence", "store"):
        return
    with locked(cfg):
        rows = writes(cfg)
        for line in shown:
            mark(cfg, rows, rel, linekey.key(line), evidence.CONTRADICTED)


def clear(cfg: config.Config, keys: Collection[str], reason: str = "") -> int:
    """Take the mark (or one reason of it) off lines. The caller holds the lock."""
    marks = doubts(cfg)
    done = 0
    for k in keys:
        reasons = marks.get(k, {}).get("reasons") or []
        if not reasons or (reason and reason not in reasons):
            continue
        left = [r for r in reasons if reason and r != reason]
        if left:
            marks[k]["reasons"] = left
        elif reason:
            del marks[k]
        else:
            marks[k] = {"confirmed": round(time.time(), 3), "rel": marks[k].get("rel")}
        done += not left
    if done or reason:
        save(cfg, DOUBTS_FILE, "lines", marks)
    return done


def confirm(cfg: config.Config, wid: str) -> int:
    with locked(cfg):
        return clear(cfg, [k for k, d in doubts(cfg).items() if d.get("id") == wid])


def supported(cfg: config.Config, lines: Collection[str]) -> int:
    """The stale fixer found these lines true in the repo's default branch."""
    marks = doubts(cfg)
    keys = [k for x in lines if (k := linekey.key(x)) in marks]
    if not keys:
        return 0
    with locked(cfg):
        return clear(cfg, keys)


def suffixes(cfg: config.Config) -> dict[str, dict[str, str]]:
    """File -> line key -> the suffix a doubtful line is injected with. Empty unless
    `[evidence] suffix` is on."""
    found: dict[str, dict[str, str]] = {}
    if cfg.get_bool("evidence", "suffix"):
        for k, d in doubts(cfg).items():
            if d.get("reasons") and writegate.WRITE_ID_RE.match(str(d.get("id"))):
                found.setdefault(str(d.get("rel")), {})[k] = linekey.suffix(str(d["id"]))
    return found


def note_shown(cfg: config.Config, sid: str, text: str) -> None:
    ids = dict.fromkeys(linekey.SHOWN_RE.findall(text))
    usageio.write_rows(cfg.state, sid, [{"rel": "", "ev": "doubt_shown", "item": i} for i in ids])


def note_opened(cfg: config.Config, wid: str) -> None:
    sid = sessionkey.key(cfg.env.get("CLAUDE_CODE_SESSION_ID")) or ""
    usageio.write_rows(cfg.state, sid, [{"rel": "", "ev": "evidence", "item": wid}])


def rate(cfg: config.Config, now: float) -> tuple[int, int]:
    return evidence.rate(usageio.every_row(cfg.state), now)


def prune(cfg: config.Config, now: float) -> None:
    """Drop entries whose lines all left the vault more than `[retention] evidence_days` ago."""
    cutoff = now - cfg.get_int("retention", "evidence_days") * 86400
    with locked(cfg):
        rows = writes(cfg)
        kept = {
            w: e
            for w, e in rows.items()
            if float(e.get("t") or 0) >= cutoff
            or any(isinstance(x, dict) and not x.get("by") for x in e["lines"].values())
        }
        if len(kept) != len(rows):
            save(cfg, FILE, "writes", kept)
