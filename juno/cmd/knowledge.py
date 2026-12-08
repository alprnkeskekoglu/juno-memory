import argparse
import re
from collections.abc import Mapping
from urllib.parse import urlsplit

from juno import config
from juno.adapters import gate, knowledgetriggers, queues, triggervet
from juno.cmd import fix, gateio, linkargs, write
from juno.core import (
    candidates,
    consolidate,
    linkline,
    privacy,
    rulepolicy,
    topics,
    vaultfmt,
    writegate,
)
from juno.core.errors import CAP, CONFLICT, EVIDENCE, FORMAT, MISSING, USAGE, Refused
from juno.core.ledger import Segment

URL_RE = re.compile(r"^https?://[^\s·]{4,200}$")
MAX_URLS = 2
SECOND_LEVEL = frozenset({"co", "com", "org", "net", "gov", "edu", "ac"})


def registrable_domain(url: str) -> str:
    # Approximation, no public-suffix list: last two labels, three under co.uk-style suffixes.
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    labels = host.split(".")
    if host.replace(".", "").isdigit() or len(labels) <= 2:
        return host
    if len(labels[-1]) == 2 and labels[-2] in SECOND_LEVEL:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def add_arguments(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="action", required=True)
    add = sub.add_parser("add", help="add a durable fact to knowledge/<topic>.md")
    add.add_argument("--topic", required=True, help="topic slug; one file per topic")
    add.add_argument("--source", choices=("session", "web"), default="session")
    add.add_argument(
        "--url",
        action="append",
        help="a page the fact came from (--source web); repeat once for a second source",
    )
    add.add_argument("--evidence", help="needed for --source session")
    linkargs.add_option(add)
    add.add_argument("text", help="one fact that stays true for a month")
    trig = sub.add_parser("triggers", help="set the triggers of a knowledge file")
    trig.add_argument("file", help="knowledge/<topic>.md")
    trig.add_argument(
        "--set",
        required=True,
        help='comma separated, e.g. "a, b, c" (a lone value starting with -- needs --set=VALUE)',
    )
    gateio.evidence_option(trig)
    move = sub.add_parser(
        "move", help="move Gotchas lines of a profile into knowledge/<repo>-<topic>.md"
    )
    move.add_argument("ref", help="projects/<repo>.md:<line>[,<line>...] (see juno consolidate)")
    move.add_argument("--topic", required=True, help="topic slug; the file is <repo>-<topic>.md")
    move.add_argument("--triggers", required=True, help='comma separated, e.g. "a, b, c"')
    move.add_argument(
        "--was",
        action="append",
        required=True,
        help="a fragment of each line as it is now, one per line, in the order of the lines",
    )
    gateio.evidence_option(move)


def provenance(cfg: config.Config, seg: Segment, args: argparse.Namespace) -> str:
    if args.source == "web":
        urls = args.url or []
        if not urls or any(
            not URL_RE.match(u) or privacy.scan(u, gate.prefixes(cfg)) for u in urls
        ):
            raise Refused(
                "--source web needs --url https://... without secrets or personal data", USAGE
            )
        if len(urls) > MAX_URLS:
            raise Refused(f"at most {MAX_URLS} --url values", CAP)
        if len({registrable_domain(u) for u in urls}) < len(urls):
            raise Refused("two --url values need different registrable domains", USAGE)
        return "web " + ", ".join(urls)
    if not args.evidence:
        raise Refused("--evidence is required for --source session", EVIDENCE)
    return gate.anchor(cfg, seg, args.evidence, user_only=False)


def do(cfg: config.Config, args: argparse.Namespace) -> int:
    seg = write.guard(cfg)
    topic = writegate.check_slug(args.topic, "topic")
    text = gate.scan_line(cfg, args.text, "fact")
    src = provenance(cfg, seg, args)
    specs, canon = linkargs.prepare(cfg, args.link)
    day = write.today()
    rel = f"knowledge/{topic}.md"
    line = f"- {text} · src: {src} · {day}"
    head = writegate.frontmatter(
        {"topic": topic, "sources": f"[{src}]", "valid_from": day, "verified": day}
    )
    base = f"{head}\n# {topic}\n\n"
    with write.locked(cfg):
        old, tail = linkline.detach(gate.read(cfg, rel))
        new, _ = writegate.add_item(old, line, write.preset(cfg), base=base)
        if tail:
            new = linkline.attach(new, tail)
        if specs:
            new = linkline.with_links(new, specs, canon)
        res = gate.commit(cfg, seg, "knowledge", rel, new, src)
    return gateio.report(res, "fact written to")


def triggers_check(cfg: config.Config, raw: str) -> list[str]:
    vetted = triggervet.vet(cfg, rulepolicy.clean_triggers(raw, write.preset(cfg)))
    triggervet.report(vetted)
    found = vetted.kept
    if len(found) > topics.MAX_TRIGGERS:
        raise Refused(f"{len(found)} triggers (cap {topics.MAX_TRIGGERS})", CAP)
    return found


def do_triggers(cfg: config.Config, args: argparse.Namespace) -> int:
    seg = write.guard(cfg)
    rel = args.file
    head, _, name = rel.partition("/")
    if head != "knowledge" or not topics.KNOWLEDGE_RE.match(name):
        raise Refused("give a knowledge file as knowledge/<topic>.md", USAGE)
    found = triggers_check(cfg, args.set)
    src = gate.anchor(cfg, seg, args.evidence, user_only=False)
    with write.locked(cfg):
        old = gate.read(cfg, rel)
        if not old:
            raise Refused(f"{rel} does not exist", MISSING)
        res = gate.commit(
            cfg, seg, "knowledge", rel, knowledgetriggers.with_triggers(old, found), src
        )

    def settle(queue: list[queues.Item]) -> None:
        queue[:] = [i for i in queue if not (candidates.is_triggers(i) and i.get("file") == rel)]

    queues.update(cfg, queues.RULES, settle)
    return gateio.report(res, "triggers set in")


# The line's own date: a ` · YYYY-MM-DD` field, never a date written inside its text.
LINE_DATE_RE = re.compile(r" · (20\d\d-[01]\d-[0-3]\d)(?= · |$)")


def moved_provenance(
    profile: list[str], moved: list[str], src: str, today: str
) -> tuple[str, str, list[str]]:
    """valid_from, verified and sources of a file made from moved Gotchas lines: the lines keep
    the age and provenance they had in the profile (a move is not a new check)."""
    fields, _ = vaultfmt.parse_frontmatter("\n".join(profile))
    verified = vaultfmt.field_str(fields, "verified") or today
    dates = [d for line in moved for d in LINE_DATE_RE.findall(line.rstrip())]
    valid_from = min([*dates, verified])
    sources = [*vaultfmt.field_items(fields, "sources"), src]
    return valid_from, verified, list(dict.fromkeys(x for x in sources if x))


def do_move(cfg: config.Config, args: argparse.Namespace) -> int:
    """Gotchas lines out of a profile into a triggered knowledge file: one write, one undo."""
    repo, numbers = consolidate.split_move_ref(args.ref)
    if len(args.was) != len(numbers):
        raise Refused(f"give one --was per line ({len(numbers)}), in the order of the lines", USAGE)
    seg = write.guard(cfg)
    slug = writegate.check_slug(args.topic, "topic")
    found = triggers_check(cfg, args.triggers)
    src = gate.anchor(cfg, seg, args.evidence, user_only=False)
    profile = f"projects/{repo}.md"
    rel = f"knowledge/{repo}-{slug}.md"
    if not topics.KNOWLEDGE_RE.match(rel.partition("/")[2]):
        raise Refused(f"{rel} is not a valid knowledge file name", FORMAT)
    with write.locked(cfg):
        if gate.read(cfg, rel):
            raise Refused(f"{rel} already exists; pick another --topic", CONFLICT)
        moved: list[str] = []
        lines: list[str] = []
        for number, was in zip(numbers, args.was, strict=True):
            _, lines, _ = fix.locate(cfg, f"{profile}:{number}", was, forget=True)
        for number in numbers:
            line = lines[number - 1]
            if (
                not line.startswith("- ")
                or consolidate.section_of(lines, number - 1) != "## Gotchas"
            ):
                raise Refused(
                    f"line {number} of {profile} is not a bullet under ## Gotchas", FORMAT
                )
            moved.append(line)
        valid_from, verified, sources = moved_provenance(lines, moved, src, write.today())
        head = writegate.frontmatter(
            {
                "title": f"{repo} {slug}",
                "topic": f"{repo}-{slug}",
                "repos": f"[{repo}]",
                "sources": f"[{', '.join(sources)}]",
                "valid_from": valid_from,
                "verified": verified,
            }
        )
        body = f"{head}\n# {repo}-{slug}\n\n" + "\n".join(moved) + "\n"
        for number in sorted(numbers, reverse=True):
            del lines[number - 1]
        res = gate.commit(cfg, seg, "move", profile, writegate.join(lines), src)
        gate.commit(
            cfg,
            seg,
            "move-knowledge",
            rel,
            knowledgetriggers.with_triggers(body, found),
            src,
            extra={"link": res.id},
            run_cap=False,
        )
    return gateio.report(res, f"{len(numbers)} lines moved to {rel} from")


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    return gateio.run_verb(
        args, env, {"triggers": do_triggers, "move": do_move}.get(args.action, do)
    )
