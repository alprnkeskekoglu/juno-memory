"""`juno procedures script <slug>`: a script for the fixed steps of a procedure (#133).

Without an option it writes a draft to the state folder and shows it; nothing in the vault or the
skill folder changes. `--accept <sha>` stores exactly the draft that was shown, on the user's own
words, and `--remove` drops a stored one. Nothing else in Juno accepts a script: not the card run,
the curator, the stale fixer or a job.
"""

import argparse
import os
import re

from juno import config
from juno.adapters import fs, gate, procrunio, procscripts, replay, skillsync, store
from juno.cmd import gateio, write
from juno.core import guardconsent, privacy, procfmt, procscript, skillfmt, vaultfmt, writegate
from juno.core.errors import CONFLICT, EVIDENCE, FORMAT, MISSING, PRIVACY, SESSION, Refused
from juno.core.ledger import Segment

VERB = "script"
SCRIPT_WORDS = ("script", "scripti", "betik", "betigi")  # as `guardconsent.plain` writes them
SHA_CHARS = 12  # of the sha `--accept` needs at least


def add_arguments(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    one = sub.add_parser("script", help="draft, accept or remove a script for the fixed steps")
    one.add_argument("slug")
    what = one.add_mutually_exclusive_group()
    what.add_argument("--accept", metavar="SHA", help="store the draft with this sha256")
    what.add_argument("--remove", action="store_true", help="remove the stored script")
    gateio.evidence_option(one, "your words asking for --accept or --remove", required=False)


def procedure(cfg: config.Config, slug: str) -> str:
    text = store.read_text(gate.vault_file(cfg, f"procedures/{writegate.check_slug(slug)}.md"))
    if not text:
        raise Refused(f"no procedures/{slug}.md: juno procedures list shows them", MISSING)
    return text


def drafted(cfg: config.Config, slug: str, text: str) -> tuple[procscript.Span, str]:
    """The script for the steps as they are and as they ran, or why there is none."""
    fields, body = vaultfmt.parse_frontmatter(text)
    if vaultfmt.is_archived(fields):
        raise Refused(f"procedures/{slug}.md is archived", CONFLICT)
    steps = procscript.steps_of(body)
    rows = procrunio.load(cfg).get(slug, [])
    if procscripts.look(cfg, slug, text).state == procscripts.UNACCEPTED:
        span = procscript.written_for(steps, procfmt.script_of(fields))  # show the stored one
    else:
        span = procscript.scriptable(steps, rows)
    if span is None:
        raise Refused(why_not(slug, steps, len(procscript.recorded(rows))), CONFLICT)
    script = procscript.text_of(span)
    for number, line in enumerate(script.splitlines(), 1):
        kind = privacy.scan(line, gate.prefixes(cfg))
        if kind:
            raise Refused(
                f"line {number} of the draft looks like it contains private data ({kind}); change "
                "the step: credentials come from the environment or the tool's own settings",
                PRIVACY,
                kind,
            )
    if gate.model_safe(script, "", procscripts.rel_of(slug)) != script:
        raise Refused("a step has invisible characters; write it again", FORMAT)
    return span, script


def why_not(slug: str, steps: list[str], runs: int) -> str:
    held = [f"step {n}: {why}" for n, s in enumerate(steps, 1) if (why := procscript.held(s))]
    if procscript.windows(steps):
        why = (
            f"{runs} of {procscript.RUNS} clean runs are recorded"
            if runs < procscript.RUNS
            else f"the last {procscript.RUNS} clean runs did not run them the same way"
        )
    else:
        why = f"fewer than {procscript.LEAST} steps in a row can be scripted"
    more = "; " + "; ".join(held) if held else ""
    return f"procedures/{slug}.md is not scriptable: {why}{more}"


def draft(cfg: config.Config, slug: str) -> int:
    span, script = drafted(cfg, slug, procedure(cfg, slug))
    path, sha = procscripts.draft_path(cfg, slug), skillfmt.sha(script)
    fs.ensure_private_dir(os.path.dirname(path))
    if fs.read_bytes(path) != script.encode("utf-8"):  # shown again, it keeps its time
        fs.atomic_write(path, script.encode("utf-8"), 0o600)
    print(f"draft for steps {span.first} to {span.last} of procedures/{slug}.md: {path}\n")
    print(script)
    print(f"sha256 {sha}")
    print("Nothing is stored or exported yet. Read it. To keep it, type or choose:")
    print(f"{slug} \u00b7 Accept the script")
    print("and then, with those words (20 or more characters, typed after this draft):")
    print(f'juno procedures script {slug} --accept {sha[:SHA_CHARS]} --evidence "<your words>"')
    return 0


def user(cfg: config.Config, args: argparse.Namespace) -> tuple[Segment, str]:
    if replay.active():
        raise Refused("a script is accepted only by the user, in their own words", SESSION)
    seg = write.guard(cfg)
    return seg, gate.anchor(cfg, seg, args.evidence, user_only=True)


def require_consent(cfg: config.Config, seg: Segment, slug: str, evidence: str) -> None:
    """The quoted words came after the draft was shown and name the procedure or the script, and
    what the user last said about it since does not decline it (`guardconsent`, as for a guard)."""
    shown = os.path.getmtime(procscripts.draft_path(cfg, slug))
    prompts = [text for pid, text in seg.prompts.items() if seg.prompt_t.get(pid, 0.0) > shown]
    answers = [text for key, text in seg.answers.items() if seg.answer_t.get(key, 0.0) > shown]
    preset = cfg.get_str("language", "preset")
    ids = (slug, slug.replace("-", " "), *SCRIPT_WORDS)
    named = re.compile(r"(?<![a-z0-9])(?:" + "|".join(map(re.escape, ids)) + r")(?![a-z0-9])")
    quote = guardconsent.plain(evidence, preset)
    texts = [guardconsent.plain(text, preset) for text in (*prompts, *answers)]
    if not any(quote in text and named.search(text) for text in texts) or guardconsent.declined(
        (prompts, answers), ids, preset=preset
    ):
        raise Refused(
            f"--evidence must be what the user typed or chose after the draft of {slug} was shown, "
            "naming the procedure or the script and accepting it; ask with AskUserQuestion, one "
            f"option being `{slug} \u00b7 Accept the script`",
            EVIDENCE,
        )


def accept(cfg: config.Config, args: argparse.Namespace) -> int:
    seg, evidence = user(cfg, args)
    slug, given = args.slug, args.accept.strip().casefold()
    rel, stored = f"procedures/{slug}.md", procscripts.rel_of(slug)
    with write.locked(cfg):
        text = procedure(cfg, slug)
        raw = fs.read_bytes(procscripts.draft_path(cfg, slug))
        if raw is None:
            raise Refused(f"no draft: juno procedures script {slug} shows one", MISSING)
        require_consent(cfg, seg, slug, args.evidence)
        sha = fs.sha256(raw)
        if len(given) < SHA_CHARS or not sha.startswith(given):
            raise Refused("that is not the draft's sha256; show it again and read it", CONFLICT)
        _, script = drafted(cfg, slug, text)
        if script.encode("utf-8") != raw:
            raise Refused(
                "the draft or the steps changed since it was shown; show it again and read it",
                CONFLICT,
            )
        if procscripts.is_link(cfg, slug):
            raise Refused(f"{stored} is a link; delete it yourself first", CONFLICT)
        procscripts.accept(cfg, slug, sha)
        new = writegate.with_field(text, procfmt.SCRIPT, sha)
        first = gate.commit(cfg, seg, VERB, stored, script, evidence)
        extra: dict[str, object] = {"link": first.id} if first.id else {}
        second = gate.commit(cfg, seg, VERB, rel, new, evidence, extra=extra or None)
        if not first.changed and not second.changed:  # stored already, now accepted here too
            skillsync.reconcile(cfg)
            print(f"Juno: the stored script of {rel} is accepted on this machine")
            return 0
    return gateio.report(first if first.changed else second, "script written to")


def remove(cfg: config.Config, args: argparse.Namespace) -> int:
    seg, evidence = user(cfg, args)
    slug = writegate.check_slug(args.slug)
    rel, stored = f"procedures/{slug}.md", procscripts.rel_of(slug)
    if procscripts.is_link(cfg, slug):
        raise Refused(f"{stored} is a link; delete it yourself first", CONFLICT)
    with write.locked(cfg):
        text = store.read_text(gate.vault_file(cfg, rel))
        first = None
        if procfmt.SCRIPT in vaultfmt.parse_frontmatter(text)[0]:
            new = writegate.without_fields(text, procfmt.SCRIPT)
            first = gate.commit(cfg, seg, VERB, rel, new, evidence)
        if procscripts.stored(cfg, slug) is not None:
            extra: dict[str, object] = {"link": first.id} if first and first.id else {}
            gone = gate.commit(
                cfg, seg, VERB, stored, "", evidence, extra=extra or None, delete=True
            )
            first = first or gone
    if first is None:
        raise Refused(f"procedures/{slug}.md has no script", MISSING)
    return gateio.report(first, "script removed from")


def do(cfg: config.Config, args: argparse.Namespace) -> int:
    if args.accept:
        return accept(cfg, args)
    return remove(cfg, args) if args.remove else draft(cfg, args.slug)
