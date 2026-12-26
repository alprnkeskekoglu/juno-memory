"""`juno procedures`: list, pin, unpin, archive, restore, merges, candidates, coverage and sync.

`list`, `merges`, `candidates`, `coverage` and `sync` write nothing to the vault. `pin`, `unpin`,
`archive` and `restore` change front matter through the gate and need the user's own words as
evidence; `archive` also stores why (`--reason`) and what covers the flow (`--covered-by`), which
the session-end run follows (#82).
"""

import argparse
import json
import os
from collections import Counter
from collections.abc import Mapping
from typing import Any

from juno import config
from juno.adapters import gate, proccurator, procpool, procrunio, procscripts, skillsync, store
from juno.cmd import gateio, proccoverage, write
from juno.cmd import procscript as procscript_cmd
from juno.core import (
    proccurate,
    procearn,
    procfmt,
    procmatch,
    procpurpose,
    procrun,
    procscript,
    prompts,
    vaultfmt,
    writegate,
)
from juno.core.errors import CONFLICT, FORMAT, MISSING, Refused

FIELDS = {"pin": ("pinned", "true"), "unpin": ("pinned", "false")}
FIELDS |= {"archive": ("status", "archived"), "restore": ("status", "active")}
MEANS = {
    "copy": "the session end will not write this flow again (`--reason other` lets it)",
    "obsolete": "the session end will not write this flow again (`--reason other` lets it)",
    "other": "the session end may write this flow again (`--reason copy` stops it)",
}
OUTCOMES = ("ok", "failed", "repaired", "unused")
OK_KINDS = {"ok_skill": "ok by skill", "ok_trigger": "ok by trigger"}
OK_KINDS |= {"ok_unknown": "ok from an unknown source"}


def add_arguments(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="action", required=True)
    lst = sub.add_parser("list", help="every procedure with its level, state and runs")
    lst.add_argument("--json", action="store_true")
    for name in FIELDS:
        one = sub.add_parser(name, help=f"{name} a procedure")
        one.add_argument("slug", nargs="+" if name == "archive" else 1)
        if name == "archive":
            one.add_argument(
                "--reason",
                choices=procfmt.CHOSEN_REASONS,
                help="copy (default) or obsolete: the session end does not write this flow again; "
                "other: it may. On an archived file it only sets the reason",
            )
            one.add_argument(
                "--covered-by",
                metavar="NAME",
                help="the live procedure or skill that covers the flow; when it is a procedure, "
                "the session end updates that one from the next run of the flow",
            )
        gateio.evidence_option(one, "your words asking for it (20+ characters)")
    sub.add_parser(
        "merges", help="pairs alike enough to merge, and pairs with the same purpose (read-only)"
    )
    seen = sub.add_parser("candidates", help="flows that wait to repeat (read-only)")
    seen.add_argument("--json", action="store_true")
    cover = sub.add_parser(
        "coverage", help="per live procedure the installed skill nearest to it (read-only)"
    )
    cover.add_argument("--json", action="store_true")
    procscript_cmd.add_arguments(sub)
    sub.add_parser("sync", help="bring the exported skills in step with the vault now")


def everything(cfg: config.Config) -> list[tuple[str, dict[str, Any], str, str]]:
    """slug, front matter, body and the whole text (what a run's sha is taken of)."""
    folder = os.path.join(cfg.vault, "procedures")
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".md"))
    except OSError:
        return []
    out = []
    for name in names:
        text = store.read_text(os.path.join(folder, name)) or ""
        fields, body = vaultfmt.parse_frontmatter(text)
        out.append((name[:-3], dict(fields), body, text))
    return out


def ok_kind(run: Mapping[str, Any]) -> str:
    """How a clean run got its credit; a row from before that was recorded does not say (#130)."""
    if "src" not in run:
        return "ok_unknown"
    return "ok_skill" if run.get("how") == "skill" else "ok_trigger"


def ok_marks(row: Mapping[str, Any]) -> list[str]:
    return [f"{row[key]} {label}" for key, label in OK_KINDS.items() if row[key]] or ["0 ok"]


def rows(cfg: config.Config) -> list[dict[str, Any]]:
    plan = proccurator.current(cfg)
    review = procrunio.reviewing(cfg)
    runs, led = procrunio.load(cfg), procrunio.led_rows(cfg)
    exported = skillsync.load(cfg)["skills"]
    missing = procrunio.meta(cfg).get("missing") or {}
    out = []
    found = everything(cfg)
    worth = procrunio.standings(cfg, {slug: text for slug, _, _, text in found})
    for slug, fields, body, text in found:
        mine = runs.get(slug, [])
        count = Counter(str(r.get("outcome")) for r in mine)
        span = procscript.scriptable(procscript.steps_of(body), mine)
        kinds = Counter(ok_kind(r) for r in mine if r.get("outcome") == "ok")
        if vaultfmt.is_archived(fields):
            state = "archived"
        elif slug in review:
            state = "review"
        elif slug in plan.stale:
            state = "stale"
        else:
            state = "active"
        out.append(
            {
                "slug": slug,
                "state": state,
                "verified": str(fields.get("verified") or "-"),
                "pinned": str(fields.get("pinned") or "").casefold() == "true",
                "skill": slug in exported,
                **{outcome: count[outcome] for outcome in (*OUTCOMES, procrun.IRRELEVANT)},
                **{kind: kinds[kind] for kind in OK_KINDS},
                "led": dict(proccurate.led_by(led.get(slug, []))),
                "propose_archive": plan.propose[slug].why if slug in plan.propose else "",
                "archived_reason": procfmt.archived_reason(fields) if state == "archived" else "",
                "covered_by": str(fields.get(procfmt.COVERED_BY) or ""),
                "earned": worth[slug].level == procearn.EARNED,
                "provisional": worth[slug].level == procearn.PROVISIONAL,
                "scriptable": list(range(span.first, span.last + 1)) if span else [],
                "script": procscripts.look(cfg, slug, text).state,
                "missing": list(missing.get(slug) or []),
            }
        )
    return out


def show(cfg: config.Config, args: argparse.Namespace) -> int:
    found = rows(cfg)
    if args.json:
        print(json.dumps(found, indent=2))
        return 0
    if not found:
        print("no procedures yet: /juno:learn saves one")
        return 0
    for r in found:
        cover = f", covered by {r['covered_by']}" if r["covered_by"] else ""
        why = f" ({r['archived_reason']}{cover})" if r["archived_reason"] else ""
        marks = [r["state"] + why, f"verified {r['verified']}"]
        marks += ok_marks(r) + [f"{r[outcome]} {outcome}" for outcome in OUTCOMES[1:]]
        marks += [f"{count} led by {skill}" for skill, count in r["led"].items()]
        marks += [f"{r[procrun.IRRELEVANT]} {procrun.IRRELEVANT}"] * bool(r[procrun.IRRELEVANT])
        marks += ["earned"] * r["earned"] + ["provisional"] * r["provisional"]
        marks += ["pinned"] * r["pinned"] + ["skill"] * r["skill"]
        if r["script"]:
            marks.append(f"script {r['script']}")
        elif r["scriptable"] and r["state"] != "archived":
            some = f"steps {r['scriptable'][0]} to {r['scriptable'][-1]}"
            marks.append(f"scriptable ({some}): `juno procedures script {r['slug']}`")
        if r["propose_archive"]:
            marks.append(f"archive it? {r['propose_archive']}")
        if r["missing"]:
            marks.append("missing here: " + ", ".join(r["missing"]))
        print(f"procedures/{r['slug']}.md · " + " · ".join(marks))
    return 0


def change(cfg: config.Config, args: argparse.Namespace) -> int:
    seg = write.guard(cfg)
    evidence = gate.anchor(cfg, seg, args.evidence, user_only=True)
    known = {slug for slug, _, _ in procpool.files(cfg)}
    texts: dict[str, str] = {}
    for slug in args.slug:
        if slug not in known:  # a file may have any name, one that is not there may not
            raise Refused(f"no procedures/{slug[:80]}.md: juno procedures list shows them", MISSING)
        rel = f"procedures/{slug}.md"
        texts[rel] = store.read_text(gate.vault_file(cfg, rel))
    archiving = args.action == "archive"
    fields = archive_fields(cfg, args) if archiving else {}
    name, value = FIELDS[args.action]
    for rel, text in texts.items():
        new = writegate.set_field(text, name, value)
        if args.action == "restore":
            new = writegate.without_fields(new, procfmt.REASON, procfmt.COVERED_BY)
        for key, given in reasons(text, fields).items() if archiving else ():
            new = writegate.with_field(new, key, given)
        with write.locked(cfg):
            res = gate.commit(cfg, seg, "procedure", rel, new, evidence)
        gateio.report(res, f"{args.action}: ")
        if args.action == "restore":  # a fresh signal: not archived again tomorrow
            proccurator.touch(cfg, args.slug[0])
        if archiving and not args.reason:
            reason = procfmt.archived_reason(vaultfmt.parse_frontmatter(new)[0])
            print(f"Juno: reason {reason}: {MEANS[reason]}")
    return 0


def archive_fields(cfg: config.Config, args: argparse.Namespace) -> dict[str, str]:
    """The front matter `--reason` and `--covered-by` ask for; an empty reason when none is."""
    out = {procfmt.REASON: args.reason or ""}
    cover = " ".join((args.covered_by or "").split())
    if not cover:
        return out
    if not prompts.SKILL_NAME_RE.fullmatch(cover):
        raise Refused("--covered-by is a procedure slug or a skill name", FORMAT)
    if cover in args.slug:
        raise Refused(f"{cover} cannot cover itself", CONFLICT)
    if cover not in procpool.pool(cfg):
        if store.read_text(gate.vault_file(cfg, f"procedures/{cover}.md")):
            raise Refused(f"procedures/{cover}.md is archived; name a live one", CONFLICT)
        print(f"Juno: no procedure named {cover}: stored as the name of a skill")
    return {**out, procfmt.COVERED_BY: cover}


def reasons(text: str, fields: dict[str, str]) -> dict[str, str]:
    """`copy` when no reason is given, but never over one the user gave an archived file. `idle` is
    the curator's own guess, and a user who archives the file knows better."""
    had = vaultfmt.parse_frontmatter(text)[0]
    said = procfmt.one_name(had.get(procfmt.REASON)).casefold()
    kept = vaultfmt.is_archived(had) and said in procfmt.CHOSEN_REASONS
    given = fields[procfmt.REASON] or ("" if kept else "copy")
    return {k: v for k, v in {**fields, procfmt.REASON: given}.items() if v}


def merges(cfg: config.Config, args: argparse.Namespace) -> int:
    live = list(procpool.pool(cfg).items())  # in file name order
    pairs, same = [], []
    for i, (one, a) in enumerate(live):
        for two, b in live[i + 1 :]:
            found = procmatch.verdict(a, b)
            if found:
                pairs.append((procmatch.Near(two, *found), one))
            elif purpose := procpurpose.shared(a, b):
                same.append((one, two, purpose))
    if not pairs:
        print("no procedures alike enough to merge")
    for near, one in sorted(pairs, key=lambda p: -p[0].score):
        print(
            f"procedures/{one}.md ~ procedures/{near.slug}.md ({procmatch.why(near)}): merge "
            "with /juno:learn into one slug, then `juno procedures archive <the other> "
            "--covered-by <that slug>`"
        )
    if same:
        print("same purpose, other commands (listed only; archive one when the other is enough):")
    for one, two, purpose in same:
        print(f"procedures/{one}.md ~ procedures/{two}.md ({purpose})")
    return 0


def sync(cfg: config.Config, args: argparse.Namespace) -> int:
    report = skillsync.reconcile(cfg)
    print(
        f"skills: {len(report.written)} written, {len(report.removed)} removed"
        + (f", {len(report.skipped)} folders not Juno's" if report.skipped else "")
    )
    for slug in report.drifted:
        what = f"scripts/{slug}.py" if slug in report.scripts else "SKILL.md"
        kept = os.path.join(cfg.state, "backups", "skills")
        print(f"{slug}: {what} was changed in the skill folder; that copy is in {kept}")
    return 0


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    action = args.action
    lists = {"candidates": proccoverage.candidates, "coverage": proccoverage.coverage}
    lists |= {"script": procscript_cmd.do}
    body = {"list": show, "merges": merges, "sync": sync, **lists}.get(action, change)
    return gateio.run_verb(args, env, body)
