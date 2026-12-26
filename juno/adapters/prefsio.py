"""Learned preferences (spec 12.15), the write side.

Tier A: `Learner.learn` notes a rule candidate as a preference line when every check passes (it
stays pending for the user otherwise). Tier B: `promote_pass` makes a preference a rule only when
the user was shown its exact text, kept it through the quiet days, nothing argued with it, and the
vault's own core.md opts in. The exposure itself is recorded by the Stop hook (prefseen.py) and
stamped here at the next start. Callers hold vault.lock unless noted."""

import json
import os
import time
from dataclasses import dataclass, field

from juno import config
from juno.adapters import fs, gate, ledgerio, prefsstate, queues
from juno.core import (
    autonomy,
    extract,
    fold,
    jsonl,
    mdscan,
    migrate,
    prefs,
    ruledup,
    rulepolicy,
    selfguard,
)
from juno.core.errors import Refused
from juno.core.ledger import Segment

Item = queues.Item
State = prefsstate.State


def today() -> str:
    return time.strftime("%Y-%m-%d")


def extra(run: str | None, kind: str, cid: str) -> dict[str, object]:
    found: dict[str, object] = {"actor": autonomy.ACTOR, "auto_kind": kind, "candidate": cid}
    if run:
        found["run"] = run
    return found


def commit(
    cfg: config.Config,
    seg: Segment,
    verb: str,
    rel: str,
    text: str,
    kind: str,
    cid: str,
    run: str | None,
) -> bool:
    res = gate.commit(
        cfg,
        seg,
        verb,
        rel,
        text,
        gate.auto_evidence(kind, {"id": cid}),
        extra=extra(run, kind, cid),
        engine=True,
        run_cap=False,
        refresh=False,
    )
    return res.changed


def rules_allow(cfg: config.Config) -> bool:
    """The vault's own `core.md` Rules block says Juno may promote a learned preference."""
    match = migrate.RULES_BLOCK_RE.search(gate.read(cfg, "core.md"))
    return match is not None and migrate.RULES_PROMOTE_MARK in match.group(2)


@dataclass
class Learner:
    cfg: config.Config
    seg: Segment
    run: str = ""
    new: list[prefs.Pref] = field(default_factory=list)
    state: State | None = None

    def _state(self) -> State:
        if self.state is None:
            self.state = prefsstate.load(self.cfg)
            lines = prefsstate.read_lines(self.cfg)
            if prefsstate.sync(self.cfg, self.state, lines, time.time()):
                prefsstate.save(self.cfg, self.state)
        return self.state

    def learn(self, item: Item) -> bool:
        """Note the candidate as a preference; False leaves it pending."""
        if len(self.new) >= prefs.LEARN_PER_PASS:
            return False
        cfg, seg = self.cfg, self.seg
        checked = verify(cfg, item)
        if checked is None:
            return False
        rule, quote, scope, pid, chars = checked
        state = self._state()
        lines = prefsstate.read_lines(cfg)
        key = prefsstate.qkey(quote, cfg)
        rule_keys, quote_keys = prefsstate.known_keys(cfg, lines)
        if (
            fold.fold(rule, prefsstate.preset(cfg)) in rule_keys
            or key in quote_keys
            or key in state["removed"]
            or len([x for x in lines if not x.promoted]) >= prefs.ACTIVE_MAX
        ):
            return False
        cid = str(item["id"])
        line = prefs.render(cid, scope, today(), rule, pid, quote.replace('"', "'"))
        text = gate.read(cfg, prefs.REL)
        if not text:
            commit(cfg, seg, "self", prefs.REL, prefs.HEADER, "prefs", cid, None)
            text = prefs.HEADER
        self.run = self.run or autonomy.run_id()
        if not commit(
            cfg,
            seg,
            "self",
            prefs.REL,
            text.rstrip("\n") + "\n" + line + "\n",
            "prefs",
            cid,
            self.run,
        ):
            return False
        now = time.time()
        state["prefs"][cid] = {
            "learned_t": now,
            "learn_run": self.run,
            "sid": str(item.get("sid") or ""),
            "pid": pid,
            "prompt_chars": chars,
            "verified_t": now,
            "line_sha": prefs.line_sha(line),
            "quote_key": key,
            "scope": scope,
        }
        prefsstate.save(cfg, state)
        self.new.extend(p for p in prefs.parse(line))
        return True


def verify(cfg: config.Config, item: Item) -> tuple[str, str, str, str, int] | None:
    """Every check of spec 12.15 section 4; (rule, quote, scope, pid, prompt chars) or None."""
    scope = str(item.get("scope") or "")
    if (
        item.get("kind")
        or item.get("batch")
        or not (scope == "global" or scope.startswith("repo:"))
    ):
        return None
    rulepolicy.parse_scope(scope)
    sid, pid = item.get("sid"), str(item.get("pid") or "")
    if not sid or not pid or not ledgerio.exists(cfg, sid):
        return None
    source = ledgerio.fold(cfg, sid)
    if source.nosave or source.private:
        return None
    preset = prefsstate.preset(cfg)
    rule = " ".join(fold.nfc(str(item.get("rule") or "")).split())
    quote = " ".join(fold.nfc(str(item.get("quote") or "")).split())
    typed = source.prompts
    if not autonomy.verbatim(quote, typed, pid, preset):
        return None
    prompt = next((t for p, t in typed.items() if p[:8] == pid), "")
    if len(prompt) > prefs.PASTE_MAX or not fold.has_cue(
        quote, cfg.language_list("decision_cues"), preset
    ):
        return None
    if not 10 <= len(rule) <= prefs.RULE_MAX or not 1 <= len(quote) <= prefs.QUOTE_MAX:
        return None
    if "·" in rule or "·" in quote or prefs.meta(rule):
        return None
    rule, quote = gate.scan_line(cfg, rule, "rule"), gate.scan_line(cfg, quote, "quote")
    ctx = extract.RuleContext([], [], list(source.tickets))
    problem = fold.quote_problem(
        quote, rule, preset, cfg.language_list("stopwords"), cfg.get_int("caps", "quote_min_chars")
    )
    if problem or selfguard.content_problem(rule, quote) or extract.has_ticket_key(ctx, rule):
        return None
    return rule, quote, scope, pid, len(prompt)


def side_of(pref: prefs.Pref) -> prefs.Side:
    return prefs.Side(pref.scope, pref.rule, pref.quote)


def hold_of(
    cfg: config.Config,
    pref: prefs.Pref,
    entry: prefsstate.Entry,
    state: State,
    lines: list[prefs.Pref],
) -> str:
    """Why a preference must not be promoted any more (C3, C4, C5), or ''."""
    if entry.get("promote_run") and not pref.promoted:
        return prefs.HOLD_UNDONE
    if pref.promoted:
        return ""
    if pref.sha != entry.get("line_sha"):
        return prefs.HOLD_FIXED
    learned = prefs.number(entry.get("learned_t"))
    preset = prefsstate.preset(cfg)
    stop, cues = cfg.language_list("stopwords"), cfg.language_list("user_cues")
    mine = side_of(pref)
    later = prefsstate.rule_sides(cfg, learned, pref.id)
    for other in lines:
        theirs = state["prefs"].get(other.id)
        if other.id != pref.id and theirs and prefs.number(theirs.get("learned_t")) > learned:
            later.append((other.id, side_of(other)))
    for cid, side in later:
        if prefs.contradicts(mine, side, preset, stop, cues):
            return prefs.HOLD_CONTRA + cid
    return ""


def reacted_after_display(cfg: config.Config, pref: prefs.Pref, entry: prefsstate.Entry) -> bool:
    """C6 again at every start: a prompt typed in the segment of the display after the stamp
    still counts while that ledger exists."""
    sid = entry.get("shown_sid")
    if not entry.get("shown_t") or not isinstance(sid, str) or not ledgerio.exists(cfg, sid):
        return False
    source = ledgerio.fold(cfg, sid)
    preset = prefsstate.preset(cfg)
    stop, cues = cfg.language_list("stopwords"), cfg.language_list("user_cues")
    for rec in source.pref_seen:
        if pref.id in (rec.get("ids") or []):
            later = source.typed_after(int(prefs.number(rec.get("turn"))))
            if any(prefs.reacts(side_of(pref), text, preset, stop, cues) for _, text in later):
                return True
    return False


def refresh(cfg: config.Config, now: float) -> tuple[State, list[prefs.Pref]]:
    """Reconcile state with the file and apply the holds; saved when anything changed."""
    state = prefsstate.load(cfg)
    lines = prefsstate.read_lines(cfg)
    changed = prefsstate.sync(cfg, state, lines, now)
    for pref in lines:
        entry = state["prefs"].get(pref.id)
        if entry is None or entry.get("held"):
            continue
        hold = hold_of(cfg, pref, entry, state, lines)
        if not hold and not pref.promoted and reacted_after_display(cfg, pref, entry):
            hold = prefs.HOLD_REACTED
        if hold:
            entry["held"] = hold
            changed = True
    if changed:
        prefsstate.save(cfg, state)
    return state, lines


def seen_sids(cfg: config.Config) -> list[str]:
    raw = fs.read_bytes(os.path.join(cfg.state, prefs.SEEN_FILE))
    sids: list[str] = []
    for line in jsonl.rows(raw):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        sid = rec.get("sid") if isinstance(rec, dict) else None
        if isinstance(sid, str) and sid not in sids:
            sids.append(sid)
    return sids


def stamp_pass(cfg: config.Config, state: State, lines: list[prefs.Pref]) -> bool:
    """Turn recorded exposures into `shown_t`: the line is unchanged since, the user typed at
    least one prompt after the reply, and none of them disputes it (C6). The index keeps the
    sessions still waiting for a later prompt."""
    by_id = {p.id: p for p in lines}
    preset = prefsstate.preset(cfg)
    stop, cues = cfg.language_list("stopwords"), cfg.language_list("user_cues")
    changed, waiting = False, []
    for sid in seen_sids(cfg):
        if not ledgerio.exists(cfg, sid):
            continue
        source = ledgerio.fold(cfg, sid)
        if source.private or source.nosave:
            continue
        for rec in source.pref_seen:
            later = source.typed_after(int(prefs.number(rec.get("turn"))))
            raw = rec.get("sha")
            shas: dict[str, str] = raw if isinstance(raw, dict) else {}
            for cid in rec.get("ids") or []:
                entry, pref = state["prefs"].get(cid), by_id.get(cid)
                if not entry or not pref or entry.get("shown_t") or entry.get("held"):
                    continue
                if pref.sha != shas.get(cid) or pref.sha != entry.get("line_sha"):
                    continue
                if not later:
                    waiting.append(sid)
                elif any(
                    prefs.reacts(side_of(pref), text, preset, stop, cues) for _, text in later
                ):
                    entry["held"] = prefs.HOLD_REACTED
                    changed = True
                else:
                    entry.update(shown_t=prefs.number(rec.get("t")), shown_sid=sid)
                    changed = True
    index = os.path.join(cfg.state, prefs.SEEN_FILE)
    if os.path.exists(index):
        keep = [json.dumps({"t": time.time(), "sid": s}) for s in dict.fromkeys(waiting)]
        text = "\n".join(keep) + "\n" if keep else ""
        fs.atomic_write(index, text.encode(), 0o600)
    return changed


def injectable(state: State, lines: list[prefs.Pref]) -> list[prefs.Pref]:
    out = []
    for pref in lines:
        entry = state["prefs"].get(pref.id)
        if entry and entry.get("verified_t") and not entry.get("held") and not pref.promoted:
            out.append(pref)
    return out


def start_block(cfg: config.Config, state: State, lines: list[prefs.Pref], repos: list[str]) -> str:
    return prefs.block(
        injectable(state, lines),
        repos,
        cfg.get_int("caps", "prefs_lines"),
        cfg.get_int("caps", "prefs_chars"),
    )


def unshown(state: State, lines: list[prefs.Pref], skip: set[str]) -> list[prefs.Pref]:
    found = [p for p in injectable(state, lines) if p.id not in skip]
    found = [p for p in found if not state["prefs"][p.id].get("shown_t")]
    found.sort(key=lambda p: (p.date, p.number), reverse=True)
    return found[: prefs.NOTICE_OLDER]


def due_t(cfg: config.Config, pref: prefs.Pref, entry: prefsstate.Entry) -> float:
    days = prefs.due_days(
        pref.scope,
        cfg.get_int("autonomy", "promote_days"),
        cfg.get_int("autonomy", "promote_days_global"),
    )
    return prefs.number(entry.get("shown_t")) + days * prefs.DAY


def waiting(cfg: config.Config, pref: prefs.Pref, entry: prefsstate.Entry, now: float) -> str:
    """'' when the preference may be promoted now, else what it waits for."""
    if entry.get("held"):
        return "held: " + str(entry["held"])
    if pref.promoted:
        return "promoted"
    if not entry.get("verified_t"):
        return "not verified"
    if not entry.get("shown_t"):
        return "not shown to the user yet"
    if now < due_t(cfg, pref, entry):
        return "quiet period until " + time.strftime(
            "%Y-%m-%d", time.localtime(due_t(cfg, pref, entry))
        )
    scope = rulepolicy.parse_scope(pref.scope)
    try:
        present = rulepolicy.check_caps(
            scope.name,
            scope.relpath,
            gate.read(cfg, scope.relpath),
            cfg.get_int("caps", scope.cap_key),
            cfg.get_int("caps", "global_rules_chars"),
            pref.rule,
            prefsstate.preset(cfg),
            cfg.language_list("stopwords"),
        )
    except ruledup.NearDuplicate as near:
        found = near.near.index
        return (
            f"a rule in other words is already in the rules file: rule {found} of {scope.relpath}"
        )
    except Refused as error:
        return f"caps: {error}"
    if present:
        return "the rule is already in the rules file"
    return "" if not prefs.meta(pref.rule) else "held: meta"


def start_pass(
    cfg: config.Config, seg: Segment, promote_on: bool, now: float | None = None
) -> tuple[State, list[prefs.Pref], list[str]]:
    """The preference work of one start, under the vault lock: reconcile, stamp exposures, apply
    the holds and promote what is due (at most two, only when `promote_on`). Returns the state,
    the lines as they are afterwards and the first-reply notices of the promotions."""
    now = time.time() if now is None else now
    notices: list[str] = []
    try:
        with fs.locked(os.path.join(cfg.state, "vault.lock"), 0.3):
            state, lines = refresh(cfg, now)
            if stamp_pass(cfg, state, lines):
                prefsstate.save(cfg, state)
            kinds = autonomy.enabled_kinds(True, cfg.get_list("autonomy", "kinds"))
            if promote_on and "promote" in kinds and rules_allow(cfg):
                for pref in lines:
                    entry = state["prefs"].get(pref.id)
                    if len(notices) >= prefs.PROMOTE_PER_PASS:
                        break
                    if entry and not waiting(cfg, pref, entry, now):
                        notices.append(promote(cfg, seg, state, pref, entry, now))
            lines = prefsstate.read_lines(cfg)
    except TimeoutError:
        return prefsstate.load(cfg), prefsstate.read_lines(cfg), []
    return state, lines, [n for n in notices if n]


def promote(
    cfg: config.Config,
    seg: Segment,
    state: State,
    pref: prefs.Pref,
    entry: prefsstate.Entry,
    now: float,
) -> str:
    scope = rulepolicy.parse_scope(pref.scope)
    text = gate.read(cfg, scope.relpath)
    day = today()
    line = rulepolicy.rule_line(day, pref.rule, pref.pid, pref.quote)
    run = autonomy.run_id()
    if not commit(
        cfg,
        seg,
        "rule-add",
        scope.relpath,
        rulepolicy.append_line(text, scope.name, line, None),
        "promote",
        pref.id,
        run,
    ):
        return ""
    entry.update(
        promoted_t=now,
        promote_run=run,
        line_sha=prefs.line_sha(prefs.promoted_line(pref.line, day)),
    )
    prefsstate.save(cfg, state)  # saved before the mark: a failed mark then holds it as undone
    marked = prefs.promoted_line(pref.line, day)
    full = mdscan.rows(gate.read(cfg, prefs.REL))
    full[pref.number - 1] = marked
    commit(cfg, seg, "self", prefs.REL, "\n".join(full) + "\n", "promote", pref.id, run)
    shown = time.strftime("%Y-%m-%d", time.localtime(prefs.number(entry.get("shown_t"))))
    days = round((now - prefs.number(entry.get("shown_t"))) / prefs.DAY)
    return prefs.promoted_notice(pref, scope.relpath, shown, days, run)


def overview(cfg: config.Config, now: float | None = None) -> list[dict[str, str]]:
    """One row per preference line for `juno prefs`, the doctor and the report; read-only (a
    hold that was not saved yet is computed, not written)."""
    now = time.time() if now is None else now
    state = prefsstate.load(cfg)
    lines = prefsstate.read_lines(cfg)
    rows = []
    for pref in lines:
        entry = state["prefs"].get(pref.id)
        if entry is None:
            rows.append(
                {
                    "id": pref.id,
                    "scope": pref.scope,
                    "date": pref.date,
                    "rule": pref.rule,
                    "state": "no state (not verified)",
                    "due": "",
                }
            )
            continue
        if not entry.get("held") and not pref.promoted:
            hold = hold_of(cfg, pref, entry, state, lines)
            if hold:
                entry = {**entry, "held": hold}
        why = waiting(cfg, pref, entry, now)
        due = ""
        if entry.get("shown_t") and not entry.get("held") and not pref.promoted:
            due = time.strftime("%Y-%m-%d", time.localtime(due_t(cfg, pref, entry)))
        kind = "promoted" if pref.promoted else "shown" if entry.get("shown_t") else "learned"
        rows.append(
            {
                "id": pref.id,
                "scope": pref.scope,
                "date": pref.date,
                "rule": pref.rule,
                "state": why or "due: promoted at the next start",
                "kind": "held" if entry.get("held") else kind,
                "due": due,
            }
        )
    return rows


def switches(cfg: config.Config) -> list[str]:
    """What keeps promotion off, in words."""
    off = []
    if not cfg.get_bool("autonomy", "auto"):
        off.append("[autonomy] auto is off")
    if "promote" not in cfg.get_list("autonomy", "kinds"):
        off.append("[autonomy] kinds lacks promote")
    if not rules_allow(cfg):
        off.append(
            "core.md Rules block lacks the promotion sentence (juno doctor shows it); "
            "preferences stay CONTEXT"
        )
    return off
