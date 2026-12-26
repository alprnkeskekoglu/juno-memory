import argparse
import os
import time
from collections.abc import Mapping

from juno import config
from juno.adapters import cardrun, gate, proccurator, procpool, store, triggervet
from juno.cmd import gateio, write
from juno.core import (
    digest,
    procarchive,
    procfmt,
    procids,
    procmatch,
    procverify,
    skillcover,
    topics,
    trigshape,
    vaultfmt,
    writegate,
)
from juno.core.errors import CAP, CONFLICT, FORMAT, LENGTH, Refused
from juno.core.ledger import Segment

MIN_STEPS, MAX_STEPS = 2, 12
# the plugin's own skill names: an exported `juno-<slug>` skill must not read like one of them
RESERVED = frozenset({"juno", "learn", "audit", "backlog", "research", "voice-import"})


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--slug", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--triggers", help="comma-separated words or commands that inject it")
    parser.add_argument("--repos", help="comma-separated repos it is specific to")
    parser.add_argument(
        "--learn",
        action="store_true",
        help="written by /juno:learn: evidence is the typed command (or --evidence, the user's "
        "own words); marks origin and how sure the flow is",
    )
    parser.add_argument(
        "--origin",
        help="with --learn: session (default), notes, 'web <url>' or 'folder <path>'",
    )
    parser.add_argument(
        "--new", action="store_true", help="write even when another procedure is alike"
    )
    parser.add_argument(
        "--when", help="one line, 20-200 chars: when the flow applies (a skill's description)"
    )
    parser.add_argument(
        "--pitfall", action="append", default=[], help="a known failure and its fix (repeat, <=5)"
    )
    parser.add_argument(
        "--verify", action="append", default=[], help="how to tell it worked (repeat, <=3)"
    )
    gateio.evidence_option(
        parser,
        "words you typed or chose this segment, or repo:<name> / ticket:<KEY>; with --learn "
        "it may be left out when the user typed /juno:learn",
        required=False,
    )
    parser.add_argument("steps", nargs="+", help="one argument per step; rewrites an existing file")


def do(cfg: config.Config, args: argparse.Namespace) -> int:
    seg = write.guard(cfg)
    slug = writegate.check_slug(args.slug)
    if not MIN_STEPS <= len(args.steps) <= MAX_STEPS:
        raise Refused(f"a procedure has {MIN_STEPS}-{MAX_STEPS} steps", LENGTH)
    ids = procids.repeated(args.steps)  # a repeated run id is written as `<run-id>` (#92)
    title = gate.scan_line(cfg, procids.substitute(args.title, ids), "title")
    steps = [gate.scan_line(cfg, procids.substitute(s, ids), "step") for s in args.steps]
    triggers = topics.split_triggers(args.triggers, write.preset(cfg))
    for trigger in triggers:
        problem = topics.trigger_problem(trigger)
        if problem:
            raise Refused(problem, FORMAT)
    vetted = triggervet.vet(cfg, triggers) if triggers else triggervet.Vetted([])
    triggers = vetted.kept
    problem = trigshape.plain_only_problem(triggers)
    if problem:
        raise Refused(problem, FORMAT)
    if len(triggers) > topics.MAX_TRIGGERS:
        raise Refused(f"at most {topics.MAX_TRIGGERS} triggers", CAP)
    repos = [r.strip() for r in (args.repos or "").split(",") if r.strip()]
    if not all(topics.KNOWLEDGE_RE.match(r + ".md") for r in repos):
        raise Refused("--repos takes repo names, comma-separated", FORMAT)
    if slug in RESERVED:
        raise Refused(f"slug {slug} is reserved for one of Juno's own skills", FORMAT)
    origin, verified, warning = "", "", ""
    if args.learn:
        evidence = gate.learn_evidence(cfg, seg, args.evidence)
        kind, _, ref = " ".join((args.origin or "session").split()).partition(" ")
        if kind not in procfmt.ORIGINS or (kind in ("web", "folder")) != bool(ref):
            raise Refused("--origin is session, notes, 'web <url>' or 'folder <path>'", FORMAT)
        origin = f"{kind} {gate.scan_line(cfg, ref, 'origin')}" if ref else kind
        verified = "user" if kind in ("session", "notes") else "none"
        if origin == "session":
            warning = failed_step(seg, [procids.restore(s, ids) for s in steps])
            verified = "none" if warning else verified
    elif args.origin:
        raise Refused("--origin goes with --learn", FORMAT)
    else:
        evidence = gate.anchor(cfg, seg, args.evidence, user_only=False)
    when, pitfalls, checks = extras(
        cfg,
        procids.substitute(args.when, ids) if args.when else None,
        [procids.substitute(p, ids) for p in args.pitfall],
        [procids.substitute(c, ids) for c in args.verify],
    )
    rel = f"procedures/{slug}.md"
    old = store.read_text(gate.vault_file(cfg, rel))
    had = vaultfmt.parse_frontmatter(old)[0] if old else {}
    live = bool(old) and not vaultfmt.is_archived(had)
    was_origin, was, pinned = procfmt.kept(had)
    if not args.learn:  # a plain update proves nothing new and takes nothing away
        origin, verified = was_origin, procfmt.rewritten(was, "")
    text = procfmt.procedure_text(
        title, write.today(), seg.seg8, steps, triggers, repos, origin, verified,
        when, pitfalls, checks, pinned,
    )  # fmt: skip
    writegate.check_length(text, "procedure")
    with write.locked(cfg):
        if not args.new and not os.path.exists(gate.vault_file(cfg, rel)):
            mine = procmatch.Proc([title, *steps], repos, triggers)
            near = procmatch.nearest(mine, procpool.pool(cfg, slug))
            if near:
                raise Refused(
                    f"procedures/{near.slug}.md is alike ({procmatch.why(near)}): update it with "
                    f"--slug {near.slug}, or pass --new for a separate procedure",
                    CONFLICT,
                )
        res = gate.commit(cfg, seg, "procedure", rel, text, evidence)
    triggervet.report(vetted)
    if not live:
        mine = procmatch.Proc([title, *steps], repos, triggers)
        archive_note(cfg, slug, old, mine)
        cover_note(cfg, seg, mine)
    if ids:
        print(f"Juno: an id repeated across steps is written as {', '.join(ids.values())}")
    if warning:
        print(f"Juno: {warning}; saved as verified: none")
    return gateio.report(res, "procedure written to")


def archive_note(cfg: config.Config, slug: str, old: str, mine: procmatch.Proc) -> None:
    """The user's own write is never held back by an archived file; it names the one it matches."""
    if old:
        reason = procfmt.archived_reason(vaultfmt.parse_frontmatter(old)[0])
        print(f"Juno: procedures/{slug}.md was archived ({reason}); this write brings it back")
        proccurator.touch(cfg, slug)
        return
    found = procarchive.hits(mine, procpool.archived(cfg), procpool.pool(cfg))
    if found:
        hit = max(found, key=lambda h: h.near.score)
        print(
            f"Juno: the archived procedures/{hit.slug}.md is alike ({procmatch.why(hit.near)}; "
            f"archived as {hit.item.reason}); to have that one back instead: "
            f'`juno procedures restore {hit.slug} --evidence "<your words>"`'
        )


def cover_note(cfg: config.Config, seg: Segment, mine: procmatch.Proc) -> None:
    """The user asked, so it is written; a skill that covers the flow is named (#131). What the
    session-end run kept of the flow is settled with it."""
    from juno.adapters import proccandio, skillcatalog  # late: only a new procedure reads them

    try:
        proccandio.forget(cfg, mine, time.time())
    except Exception as exc:  # the procedure is written: nothing here may fail the verb
        store.log_error(cfg, "procedure-candidates", exc)
    found = skillcatalog.covering(
        cfg, skillcatalog.loaded(cfg, [*seg.repos, *mine.repos]), mine.texts[1:]
    )
    if found:
        print(
            f"Juno: warning: the installed skill {found[0].skill} already covers this flow "
            f"({skillcover.share_text(found[0])}); archive the procedure when the skill is enough"
        )


def extras(
    cfg: config.Config, when: str | None, pitfalls: list[str], checks: list[str]
) -> tuple[str, list[str], list[str]]:
    """The checked `--when`, `--pitfall` and `--verify` values."""
    low, high = procfmt.WHEN_CHARS
    line = gate.scan_line(cfg, when, "when", high) if when else ""
    if line and len(line) < low:
        raise Refused(f"--when is one line of {low}-{high} characters", LENGTH)
    if len(pitfalls) > procfmt.MAX_PITFALLS or len(checks) > procfmt.MAX_CHECKS:
        raise Refused(
            f"at most {procfmt.MAX_PITFALLS} --pitfall and {procfmt.MAX_CHECKS} --verify", CAP
        )
    return (
        line,
        [gate.scan_line(cfg, p, "pitfall", 200) for p in pitfalls],
        [gate.scan_line(cfg, c, "verify", 200) for c in checks],
    )


def failed_step(seg: Segment, steps: list[str]) -> str:
    """A step whose last run in this session failed, as a warning; "" when none did."""
    lines = cardrun.transcript_lines(seg.transcript)
    facts = digest.facts_from_lines(lines, os.path.expanduser("~"))
    ran = [(e.text, e.failed) for e in facts.events if e.kind == "bash"]
    for step in steps:
        last = procverify.last_run(step, ran)
        if last is not None and last[1]:
            return f"the last run of step '{step[:60]}' failed in this session"
    return ""


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return gateio.run_verb(args, env, do)
