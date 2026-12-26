"""The files a Gotchas overflow move writes to (#85, #117): the knowledge files a repo has, whether
a queued target is still what the plan saw, and the new text of each. Reads only; the move itself
is adapters/overflowio.py."""

import time

from juno import config
from juno.adapters import gate, knowledgetriggers, triggervet
from juno.adapters.vaultview import DiskVault
from juno.core import (
    candidates,
    itemblock,
    knowunits,
    linkline,
    mdscan,
    movedates,
    overflow,
    overflowdup,
    overflowgroup,
    rulepolicy,
    stale,
    topics,
    vaultfmt,
    writegate,
)
from juno.core.errors import CONFLICT, FORMAT, LENGTH, MISSING, Refused
from juno.core.extract_place import KNOWLEDGE_FILE_CHARS
from juno.core.overflowgroup import GROW, HAND, NEW, Group, Known

ORIGIN = "overflow"  # the `origin:` field of a file a move made; only such a file grows by itself


def vetted(cfg: config.Config, triggers: list[str]) -> list[str]:
    found = rulepolicy.clean_triggers(",".join(triggers), cfg.get_str("language", "preset"))
    return triggervet.vet(cfg, found).kept[: topics.MAX_TRIGGERS]


def known_files(view: DiskVault, repo: str, preset: str) -> list[Known]:
    """The visible knowledge files about the repo. A file shared with another repo takes no
    line, but a line it holds is still a repeat."""
    found: list[Known] = []
    for name in view.names("knowledge"):
        rel = f"knowledge/{name}"
        text = view.readable(rel)
        if text is None:
            continue
        fields, body = vaultfmt.parse_frontmatter(text)
        repos = [r.casefold() for r in stale.file_repos("knowledge", fields, name)]
        if (
            not topics.KNOWLEDGE_RE.match(name)
            or view.hidden(rel, text)
            or repo.casefold() not in repos
        ):
            continue
        made = vaultfmt.field_str(fields, "origin") == ORIGIN or movedates.auto_ids(fields)
        found.append(
            Known(
                rel,
                topics.field_list(fields.get("triggers"), preset),
                knowunits.without_comments(mdscan.rows(body)),
                len(text),
                auto=bool(made),
                # A `summary:` is shown in place of the lines: one added there would never be seen.
                own=len(repos) == 1 and not vaultfmt.field_str(fields, "summary"),
                open=not vaultfmt.field_str(fields, "summary"),
            )
        )
    return found


def lines_of(item: candidates.Item, found: list[Group]) -> list[str]:
    return [x for g in found for x in g.lines] + [x for x, _ in overflow.drops_in(item)]


def groups_of(item: candidates.Item, repo: str) -> list[Group]:
    """The queued groups, checked; an item queued before #117 has two-line groups and no `into`,
    and the user may still accept it."""
    found: list[Group] = []
    for raw in item.get("groups") or []:
        if not isinstance(raw, dict):
            raise Refused(f"candidate {item['id']} has a malformed group", FORMAT)
        rel, topic = str(raw.get("file") or ""), str(raw.get("topic") or "")
        into = str(raw.get("into") or NEW)
        lines = [x for x in raw.get("lines") or [] if isinstance(x, str) and x.startswith("- ")]
        triggers = [t for t in raw.get("triggers") or [] if isinstance(t, str)]
        named = f"knowledge/{topic if into == HAND else f'{repo}-{topic}'}.md"
        if (
            rel != named
            or not topics.KNOWLEDGE_RE.match(rel[len("knowledge/") :])
            or into not in overflow.INTO
            or not lines
            or not triggers
        ):
            raise Refused(f"candidate {item['id']} names an invalid move to {rel}", FORMAT)
        found.append(Group(rel, topic, triggers, lines, into))
    if not found and not overflow.drops_in(item):
        raise Refused(f"candidate {item['id']} moves no lines", MISSING)
    return found


def check_target(cfg: config.Config, g: Group, known: dict[str, Known]) -> None:
    """The target is what the plan saw: free, or a visible file of this repo; and what Juno adds
    to by itself is still a file a move made."""
    have = gate.read(cfg, g.file)
    if g.into == NEW:
        if have:
            raise Refused(f"{g.file} exists now; reject this move and wait for a new one", CONFLICT)
        return
    found = known.get(g.file)
    if found is None or not found.own or (g.into == GROW and not found.auto):
        raise Refused(
            f"{g.file} is gone, hidden or no longer a file this move may add to; reject it and "
            "wait for a new proposal",
            CONFLICT,
        )
    if overflowgroup.too_long(len(have), g.lines):
        raise Refused(f"{g.file} is too full for this move now; wait for a new proposal", LENGTH)


def check_drops(cfg: config.Config, item: candidates.Item, repo: str) -> None:
    """A repeated line leaves the profile only while the other copy is there and can be shown."""
    drops = [(line, rel) for line, rel in overflow.drops_in(item) if rel]
    if not drops:
        return
    preset = cfg.get_str("language", "preset")
    known = {k.file: k for k in known_files(DiskVault(cfg), repo, preset)}
    for line, rel in drops:
        have = overflowdup.Lines([known[rel]], preset).find(line) if rel in known else None
        if have is None or have[0] != overflowdup.SAME:
            raise Refused(f"{rel} no longer shows a line this move calls a repeat", CONFLICT)


def body_of(cfg: config.Config, repo: str, profile: list[str], g: Group, src: str) -> str:
    """The text of the group's file with its lines in it."""
    today = time.strftime("%Y-%m-%d")
    if g.into == NEW:
        head = writegate.frontmatter(
            {
                "title": f"{repo} {g.topic}",
                "topic": f"{repo}-{g.topic}",
                "repos": f"[{repo}]",
                **movedates.moved_provenance(profile, g.lines, src, today),
                "origin": ORIGIN,
            }
        )
        text = f"{head}\n# {repo}-{g.topic}\n\n" + "\n".join(g.lines) + "\n"
        return knowledgetriggers.with_triggers(text, vetted(cfg, g.triggers))
    old, tail = linkline.detach(gate.read(cfg, g.file))
    lines = mdscan.rows(old)
    for item in g.lines:  # under no heading or lead-in of the file but its own
        itemblock.insert(lines, mdscan.rows(item))
    text = writegate.join(lines)
    fields, _ = vaultfmt.parse_frontmatter(text)
    for name, value in movedates.absorbed(fields, profile, g.lines, src, today).items():
        text = writegate.with_field(text, name, value) if value else without_field(text, name)
    # Only what the move adds is vetted: a loud trigger the file already had is not its business.
    have = knowledgetriggers.merged_triggers(cfg, text, [])
    if fresh := [t for t in g.triggers if t not in have]:
        merged = knowledgetriggers.merged_triggers(cfg, text, vetted(cfg, fresh))
        text = knowledgetriggers.with_triggers(text, merged)
    return linkline.attach(text, tail) if tail else text


def without_field(text: str, name: str) -> str:
    lines = mdscan.rows(text)
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), 0)
    return writegate.join(
        [x for i, x in enumerate(lines) if not (i < end and x.startswith(name + ":"))]
    )


def bodies(
    cfg: config.Config, repo: str, profile: str, found: list[Group], src: str
) -> list[tuple[str, str]]:
    """The new text of every target; raises `Refused` for a move that cannot be made now."""
    preset = cfg.get_str("language", "preset")
    grown = any(g.into != NEW for g in found)
    files = known_files(DiskVault(cfg), repo, preset) if grown else []
    known = {k.file: k for k in files}
    out: list[tuple[str, str]] = []
    for g in found:
        check_target(cfg, g, known)
        body = body_of(cfg, repo, profile.split("\n"), g, src)
        if len(body) > KNOWLEDGE_FILE_CHARS:
            raise Refused(
                f"{g.file} would be over {KNOWLEDGE_FILE_CHARS} characters; reject this move and "
                "wait for a new one",
                LENGTH,
            )
        old = gate.read(cfg, g.file)
        gate.model_safe(gate.exact_links(cfg, g.file, body), old, g.file)  # before any write
        out.append((g.file, body))
    return out
