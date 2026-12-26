import contextlib
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from juno import config
from juno.adapters import fs, ledgerio, replay, store, writelog
from juno.core import (
    autonomy,
    candidates,
    fold,
    injection,
    mdscan,
    nativememory,
    privacy,
    staged,
    writegate,
)
from juno.core.errors import CAP, EVIDENCE, FORMAT, PATH, Refused
from juno.core.ledger import Segment

BEFORE_MAX = 64 * 1024  # a larger file is undone by lines, as before


@dataclass(frozen=True)
class Result:
    id: str | None
    rel: str
    changed: bool
    notes: tuple[str, ...] = ()  # what else the user should hear about the write


def prefixes(cfg: config.Config) -> list[str]:
    return cfg.privacy_prefixes()


def scan_text(cfg: config.Config, text: str, label: str) -> str:
    value = "\n".join(" ".join(line.split()) for line in fold.nfc(text).strip().splitlines())
    if not value:
        raise Refused(f"{label} is empty", FORMAT)
    return privacy.check(value, label, prefixes(cfg))


def scan_line(cfg: config.Config, text: str, label: str, limit: int = writegate.LINE_MAX) -> str:
    value = privacy.clean_line(text, label, prefixes(cfg))
    if writegate.loose_comment(value):
        raise Refused(f"{label} has half of an HTML comment, which would hide other lines", FORMAT)
    writegate.check_line(value, label, limit)
    return value


def anchor(
    cfg: config.Config, seg: Segment, evidence: str | None, user_only: bool, label: str = "evidence"
) -> str:
    replaying = replay.active()
    if replaying:
        return replaying.anchor
    text = scan_evidence(cfg, evidence, label)
    if text.startswith(autonomy.EVIDENCE_PREFIX):
        raise Refused(
            f"{label} cannot be an automatic settling (auto:); give your own words", EVIDENCE
        )
    if staged.EVIDENCE_RE.match(text):
        raise Refused(
            f"{label} cannot be a staged approval (staged); give your own words", EVIDENCE
        )
    preset = cfg.get_str("language", "preset")
    folded = fold.fold(text, preset)
    if len(text) >= cfg.get_int("caps", "quote_min_chars"):
        for pid, source in seg.quote_sources():
            if folded in fold.fold(source, preset):
                seg.quoted[pid] = text  # the excerpt behind the line keeps this sentence (14.6)
                return f"user {pid}"
    if user_only:
        short = len(text) < cfg.get_int("caps", "quote_min_chars")
        raise Refused(
            f"{label} must be words you typed or chose in this segment "
            f"(at least {cfg.get_int('caps', 'quote_min_chars')} characters, verbatim)"
            + (f": {fold.SHORT_QUOTE_HINT}" if short else ""),
            EVIDENCE,
        )
    kind, _, name = text.partition(":")
    if kind == "repo" and name in seg.repos:
        return f"repo {name}"
    if kind == "ticket" and name.upper() in seg.tickets:
        return f"ticket {name.upper()}"
    raise Refused(
        f"{label} is not anchored in this session: quote words typed or chosen in this "
        "segment, or give repo:<name> or ticket:<KEY> that the session touched",
        EVIDENCE,
    )


def learn_evidence(cfg: config.Config, seg: Segment, evidence: str | None) -> str:
    """Evidence of a `/juno:learn` write: the user typed the command in this segment, or the
    request is quoted in their own words. `anchor` never returns a `learn` string, so no verb
    argument can claim it."""
    if seg.learn_pid is not None and not evidence:
        return f"learn {seg.learn_pid}"
    return anchor(cfg, seg, evidence, user_only=True)


def import_evidence(source: str) -> str:
    """Evidence of the native-memory import. Only juno/cmd/import_memory.py calls this; `anchor`
    never accepts an `import:` string, so no verb argument can claim it."""
    if not nativememory.SOURCE_RE.match(source):
        raise Refused("import evidence must look like import:memory/<project>/<file>.md", EVIDENCE)
    return source


def auto_evidence(kind: str, item: Mapping[str, Any]) -> str:
    """Evidence of an automatic settling. Only juno/adapters/autosettle.py,
    juno/adapters/prefsio.py and juno/adapters/proccurator.py (archiving) call this; `anchor`
    refuses every `auto:` string, so no verb argument
    can claim it."""
    try:
        return autonomy.evidence(kind, str(item.get("id")))
    except ValueError as error:
        raise Refused(str(error)) from None


def staged_evidence(seg: Segment, item: Mapping[str, Any], preset: str = "none") -> str:
    """Evidence of a staged write the user chose in this segment. Only juno/adapters/staging.py
    calls this; `anchor` refuses every `staged rNNNNNN:` string, so no verb argument claims it."""
    cid = str(item.get("id"))
    for pid, text in seg.quote_sources():
        if candidates.chosen([(pid, text)], cid, preset):
            return staged.evidence(cid, pid)
    raise Refused(f"the user did not choose {cid} in this segment", EVIDENCE)


def scan_evidence(cfg: config.Config, text: str | None, label: str) -> str:
    value = " ".join(fold.nfc(text).split())
    if not value:
        raise Refused(f"{label} is required", EVIDENCE)
    return privacy.check(value, label, prefixes(cfg))


def vault_file(cfg: config.Config, rel: str) -> str:
    path = store.vault_file(cfg, rel)
    if path is None:
        raise Refused(
            f"{rel} is not a plain vault path (outside the vault or through a symlink)", PATH
        )
    return path


def read(cfg: config.Config, rel: str) -> str:
    return store.read_text(vault_file(cfg, rel))


def run_limit(cfg: config.Config, seg: Segment) -> int:
    return cfg.get_int("caps", "run_max") + seg.cap_raised


def check_run_cap(cfg: config.Config, seg: Segment) -> None:
    limit = run_limit(cfg, seg)
    if writelog.live_count(writelog.read(cfg), seg.sid) >= limit:
        raise Refused(
            f"this session already made {limit} vault writes (the cap is {limit}); it can be "
            'raised only with `juno cap raise --by N --evidence "<user\'s words>"` after the '
            "user approves, or by [caps] run_max in juno.toml",
            CAP,
        )


def exact_links(cfg: config.Config, rel: str, text: str) -> str:
    """Bare links to a shared file name written as the path Juno resolves (`exactlinks`)."""
    if "[[" not in text or not rel.endswith(".md"):
        return text
    # Imported here: links pulls in urllib, which the hooks never load.
    from juno.adapters import linksio
    from juno.core import exactlinks, links

    if not exactlinks.applies(rel):
        return text

    names = [relpath for relpath, _, _ in linksio.walk(cfg.vault)]
    return exactlinks.exact(text, links.build_index([*names, rel]))[0]


def model_safe(new_text: str, old: str, rel: str) -> str:
    """The new lines without invisible format characters; refused when one carries an
    instruction aimed at the model, since every vault line comes back as CONTEXT."""
    before = set(mdscan.rows(old))
    lines = new_text.split("\n")
    for i, line in enumerate(lines):
        if line in before:
            continue
        lines[i] = injection.clean(line)
        kind = injection.find(lines[i])
        if kind:
            raise Refused(
                f"a new line in {rel} reads like an instruction to the model ({kind}); "
                "vault lines come back as CONTEXT, so state the fact, or quote the text "
                "in backticks when the note is about it",
                FORMAT,
            )
    return "\n".join(lines)


def exact_before(raw: str, new: str) -> dict[str, object]:
    """What the lines of the new text cannot say of the old one, so that `juno undo` gives the
    bytes back: no newline at the end. {} for a plain file, the usual case."""
    end = writegate.open_end(raw)
    if not end or (new and not new.endswith("\n")):
        return {}
    return {"open_end": end} if len(raw.encode("utf-8")) > BEFORE_MAX else {"before": raw}


def commit(
    cfg: config.Config,
    seg: Segment,
    verb: str,
    rel: str,
    new_text: str,
    evidence: str,
    card: bool = False,
    extra: dict[str, object] | None = None,
    delete: bool = False,
    engine: bool = False,
    run_cap: bool = True,
    refresh: bool = True,
    model_check: bool = True,
    follow: bool = True,
    wid: str = "",
) -> Result:
    """`wid`: an id made before the write, for rows that name it already; without `follow` the
    caller moves the excerpts itself (both: `adapters/moveio.py`)."""
    replaying = replay.active()
    if replaying:
        evidence = replaying.evidence
        extra = {**(extra or {}), **replaying.extra}
        if replaying.auto:
            engine, run_cap, refresh = True, False, False
    rel = store.spelled(cfg, rel)
    path = vault_file(cfg, rel)
    existed = os.path.isfile(path)
    store.keep_letters(path, rel)
    old, raw = store.read_text(path), (fs.read_bytes(path) or b"").decode("utf-8")
    if not delete and verb != "undo" and model_check:
        new_text = exact_links(cfg, rel, new_text)
        new_text = model_safe(new_text, old, rel)
    left = ""
    if delete:  # `new_text` is then what the file still held; an undo of an earlier write needs it
        left, new_text = new_text, ""
    undo = verb == "undo"
    if new_text == (raw if undo else old) and not delete:
        return Result(None, rel, False)
    if run_cap and not engine and not (extra and "of" in extra):
        check_run_cap(cfg, seg)
    written = new_text if undo else writegate.as_it_ends(raw, old, new_text)
    before = exact_before(raw, written)
    store.backup(cfg, path)
    if delete:
        os.unlink(path)
    else:
        fs.atomic_write(path, written.encode("utf-8"))
    wid = wid or writelog.new_id()
    writelog.append(
        cfg,
        {
            "id": wid,
            "sid": seg.sid,
            "seg": seg.seg8,
            "t": round(time.time(), 3),
            "verb": verb,
            "file": rel,
            "created": not existed,
            "evidence": evidence,
            "after": fs.sha256(written.encode("utf-8")),
            "hunks": writegate.encode(writegate.hunks(raw + writegate.open_end(raw), written)),
            **({"cut": "\n"} if writegate.odd(raw + written) else {}),
            **before,
            **({"left": writegate.as_it_ends(raw, old, left)} if left and not undo else {}),
            **({"engine": True} if engine else {}),
            **(extra or {}),
        },
    )
    rec: dict[str, object] = {"ev": "vault_write", "id": wid, "verb": verb, "file": rel}
    if engine:
        rec["engine"] = True
    if card:
        rec["card"] = rel
    ledgerio.record(cfg, seg, rec)
    if refresh:
        from juno.adapters import status  # late: status reads the gate's cap

        with contextlib.suppress(OSError):
            status.update(cfg, seg)
    if replaying:
        replaying.wrote.append(wid)
    from juno.adapters import indexsync  # late: index imports the vault view

    indexsync.note(cfg)
    if follow:
        follow_evidence(cfg, seg, wid, verb, rel, old, new_text, evidence, extra)
    if rel.startswith("procedures/"):
        sync_skills(cfg)
    if rel == "pitfalls.md":
        from juno.adapters import guardio  # late: pitfalls only

        return Result(wid, rel, True, tuple(guardio.follow(cfg, old, new_text, verb == "undo")))
    return Result(wid, rel, True)


def follow_evidence(
    cfg: config.Config,
    seg: Segment,
    wid: str,
    verb: str,
    rel: str,
    old: str,
    new: str,
    proof: str,
    extra: dict[str, object] | None,
) -> None:
    """The excerpts behind the changed lines (#129); the vault write stands whatever happens."""
    from juno.adapters import evidenceio  # late: only a write pays for it

    try:
        evidenceio.follow(cfg, seg, wid, verb, rel, old, new, proof, dict(extra or {}))
    except Exception as exc:
        store.log_error(cfg, "evidence", exc)


def sync_skills(cfg: config.Config) -> None:
    """A procedure write, fix, forget or undo updates its exported skill at once."""
    from juno.adapters import skillsync  # late: only a procedure write pays for it

    try:
        skillsync.reconcile(cfg)
    except OSError as exc:
        store.log_error(cfg, "skill-sync", exc)
