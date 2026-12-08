import argparse
import os
import re
from collections.abc import Mapping

from juno import config
from juno.adapters import gate, store
from juno.cmd import gateio, linkargs, write
from juno.core import fold, linkline, writegate
from juno.core.errors import CONFLICT, LENGTH, Refused

MIN_CHARS = 20
SCAN_FILES = 50


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--slug", help="file name part (default: from the text)")
    parser.add_argument("--repos", help="comma separated repos")
    parser.add_argument("--tickets", help="comma separated ticket keys")
    linkargs.add_option(parser)
    parser.add_argument("text", help="the situational finding, written once")


def todays_duplicate(cfg: config.Config, day: str, text: str) -> str | None:
    directory = os.path.join(cfg.vault, "notes")
    if os.path.islink(directory) or not os.path.isdir(directory):
        return None
    preset = write.preset(cfg)
    for name in sorted(os.listdir(directory))[-SCAN_FILES:]:
        if name.startswith(day) and name.endswith(".md"):
            body = store.read_text(os.path.join(directory, name)).split("---\n")[-1]
            if writegate.duplicate([body.strip()], text, preset):
                return f"notes/{name}"
    return None


SLUG_MAX = 40


def word_slug(slug: str) -> str:
    """At most SLUG_MAX characters, cut at a word boundary (`...-nor` read like a typo)."""
    if len(slug) <= SLUG_MAX:
        return slug.strip("-")
    cut = slug[: SLUG_MAX + 1]
    head = cut[: cut.rfind("-")] if "-" in cut else slug[:SLUG_MAX]
    return head.strip("-")


def do(cfg: config.Config, args: argparse.Namespace) -> int:
    seg = write.guard(cfg)
    text = gate.scan_text(cfg, args.text, "note")
    if len(text) < MIN_CHARS:
        raise Refused(f"note must be at least {MIN_CHARS} characters", LENGTH)
    writegate.check_length(text, "note")
    slug = args.slug or word_slug(fold.slug(text, write.preset(cfg))) or "note"
    writegate.check_slug(slug)
    specs, canon = linkargs.prepare(cfg, args.link)
    day = write.today()
    rel = f"notes/{day}-{slug}.md"
    head = writegate.frontmatter(
        {
            "date": day,
            "repos": gateio.listing(gateio.names(args.repos, "repo")),
            "tickets": gateio.listing(gateio.names(args.tickets, "ticket")),
            "source": seg.sid[:8],
        }
    )
    content = head + "\n" + text + "\n"
    if specs:
        content = linkline.with_links(content, specs, canon)
    with write.locked(cfg):
        if gate.read(cfg, rel):
            raise Refused(
                f"{rel} exists; notes are written once (use another --slug or fix)", CONFLICT
            )
        same = todays_duplicate(cfg, day, text)
        if same and specs:
            if any(canon(target) == same for target, _ in specs):
                raise Refused("a file cannot link to itself", CONFLICT)
            new = linkline.with_links(gate.read(cfg, same) or "", specs, canon)
            res = gate.commit(cfg, seg, "link", same, new, f"segment {seg.sid[:8]}")
            return gateio.report(res, "already recorded; links written to")
        if same:
            print(f"Juno: already recorded in {same}; nothing written")
            return 0
        res = gate.commit(cfg, seg, "note", rel, content, f"segment {seg.sid[:8]}")
    code = gateio.report(res, "note written to")
    hint = decision_hint(text, gateio.names(args.tickets, "ticket"))
    if hint:
        print(hint)
    return code


DECISION_RE = re.compile(r"\b(decided|decisions?|we chose|agreed)\b", re.IGNORECASE)


def decision_hint(text: str, tickets: list[str]) -> str:
    """A ticket's decisions belong in its decision record, which the ticket pack shows; a note
    is a one-off finding. On a real vault plan decisions were kept as notes and never shown."""
    if not tickets or not DECISION_RE.search(text):
        return ""
    key = tickets[0]
    return (
        f"Juno: a decision for {key} belongs in "
        f'`juno decision --topic {key} --evidence E "<line>"` '
        f"(decisions/{key}.md, shown in the {key} pack); this note is kept as written"
    )


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return gateio.run_verb(args, env, do)
