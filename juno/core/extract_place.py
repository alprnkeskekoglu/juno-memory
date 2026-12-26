import re
from collections import Counter
from collections.abc import Callable, Collection, Mapping
from typing import Any

from juno.core import (
    autolinks,
    dupcand,
    fold,
    itemblock,
    linkline,
    mdscan,
    patterns,
    pitfalldup,
    pitfallfmt,
    privacy,
    sameline,
    threadscan,
    topics,
    vaultfmt,
    writegate,
)
from juno.core.extract import (
    FACTS_CONSIDERED,
    FACTS_PER_FILE,
    FACTS_PER_RUN,
    PITFALLS_CONSIDERED,
    PITFALLS_PER_RUN,
    THREAD_CHARS,
    THREAD_CLOSES,
    THREAD_LINES,
    THREAD_OPENS,
    THREAD_TAG_LINES,
    TITLE_CHARS,
    check_fact,
    clean_triggers,
    pitfall_item,
    thread_tags,
)
from juno.core.textchecks import SECOND_PERSON_RE, anchored, as_list, text_field

GOTCHAS_CAP = 25
CLOSE_REASON_CHARS = (8, 160)
CLOSE_EVIDENCE_CHARS = (4, 200)
KNOWLEDGE_FILE_CHARS = 8000
PITFALLS_HEADER = [
    "# Pitfalls",
    "Claude's own recurring mistakes and the correct behaviour, written by the session-end "
    "card run. Delete a wrong line by hand.",
    "",
]


def new_profile(repo: str, shown_path: str, today: str) -> str:
    return (
        f"---\nrepo: {repo}\npath: {shown_path}\nstack: unknown\nupdated: {today}\n---\n"
        "## Purpose\nNot described yet.\n\n## How to run\nNot described yet.\n\n"
        "## Gotchas\n\n## Links\n\n## Tickets\n"
        "<!-- juno:tickets:start -->\n_No tickets._\n<!-- juno:tickets:end -->\n"
    )


def body_start(text: str) -> int:
    match = re.match(r"^---[ \t]*\n.*?\n---[ \t]*(?:\n|$)", text, re.S)
    return match.end() if match else 0


def set_field(text: str, name: str, value: str) -> str:
    end = body_start(text)
    if not end:
        return text
    head = re.sub(rf"(?m)^{re.escape(name)}:.*$", f"{name}: {value}", text[:end], count=1)
    return head + text[end:]


def add_sources(text: str, card_files: list[str]) -> str:
    end = body_start(text)
    if not end or not card_files:
        return text
    head = text[:end]
    match = re.search(r"(?m)^sources:[ \t]*\[(.*)\][ \t]*$", head)
    if match:
        items = [s.strip() for s in match.group(1).split(",") if s.strip()]
        items += [f for f in card_files if f not in items]
        head = head[: match.start()] + f"sources: [{', '.join(items)}]" + head[match.end() :]
    elif not re.search(r"(?m)^sources:", head):
        close = head.rstrip().rfind("\n")
        head = head[: close + 1] + f"sources: [{', '.join(card_files)}]\n" + head[close + 1 :]
    return head + text[end:]


def add_gotcha(text: str, line: str) -> tuple[str | None, str | None]:
    head = vaultfmt.search_unfenced(re.compile(r"^## Gotchas[ \t]*$\n?", re.M), text)
    if not head:
        return text.rstrip("\n") + "\n\n## Gotchas\n" + line + "\n", None
    nxt = vaultfmt.search_unfenced(re.compile(r"^## ", re.M), text, head.end())
    end = nxt.start() if nxt else len(text)
    lines = mdscan.rows(text[head.end() : end])
    if sum(row.startswith("- ") for row in mdscan.live_rows("\n".join(lines))) >= GOTCHAS_CAP:
        return None, "full"
    if any(x.strip() for x in lines):
        itemblock.insert(lines, [line], 0, len(lines))
    else:
        lines = [line]
    body = "\n".join(lines).rstrip("\n")
    tail = "\n\n" if nxt else "\n"
    return text[: head.end()] + body + tail + text[end:].lstrip("\n"), None


def add_knowledge(text: str, line: str) -> str:
    text, tail = linkline.detach(text)
    lines = mdscan.rows(text)
    if not itemblock.Items(lines).bullets() and lines[-1].strip():
        lines.append("")
    size = len(lines)
    at = itemblock.insert(lines, [line])
    if at < size and lines[at - 1].startswith("# "):
        lines.insert(at, "")
    text = "\n".join(lines).rstrip("\n") + "\n"
    return linkline.attach(text, tail) if tail else text


def new_knowledge(
    item: dict[str, Any], line: str, repos: list[str], card_files: list[str], today: str
) -> tuple[str | None, str | None]:
    title = text_field(item.get("title"))
    if not TITLE_CHARS[0] <= len(title) <= TITLE_CHARS[1] or privacy.scan(title) or "·" in title:
        return None, "no title"
    known = {r.casefold(): r for r in repos}
    named = [
        known[r.casefold()]
        for r in (str(v) for v in as_list(item.get("repos")))
        if r.casefold() in known
    ]
    fields = [
        "---",
        f"repos: [{', '.join(dict.fromkeys(named))}]",
        "tickets: []",
        f"updated: {today}",
        f"sources: [{', '.join(card_files)}]",
    ]
    triggers = clean_triggers(item.get("triggers"))
    if triggers:
        fields.append(f"triggers: [{', '.join(triggers)}]")
    return "\n".join([*fields, "---", "# " + title, "", line]) + "\n", None


def link_knowledge(text: str, card_files: list[str], exists: Callable[[str], bool]) -> str:
    repos = as_list(vaultfmt.parse_frontmatter(text)[0].get("repos"))
    found = autolinks.wanted([str(r) for r in repos], [], card_files, exists)
    return autolinks.merge_file(text, found)


def place_fact(
    rel: str,
    text: str,
    item: dict[str, Any],
    fact: dict[str, str],
    *,
    sid8: str,
    repos: list[str],
    card_files: list[str],
    today: str,
    profile_path: str,
    exists: Callable[[str], bool],
) -> tuple[str | None, str | None]:
    line = f"- {fact['text'].rstrip('.')} ({fact['evidence']}; segment {sid8})."
    if rel.startswith("projects/"):
        repo = next(r for r in repos if r.casefold() == rel[9:-3].casefold())
        base = text if text.strip() else new_profile(repo, profile_path, today)
        updated, problem = add_gotcha(base, line)
    elif text.strip():
        updated, problem = add_knowledge(text, line), None
    else:
        updated, problem = new_knowledge(item, line, repos, card_files, today)
    if updated is None:
        return None, problem
    if len(updated) > KNOWLEDGE_FILE_CHARS and rel.startswith("knowledge/"):
        return None, "full"
    updated = set_field(updated, "updated", today)
    if rel.startswith("knowledge/"):
        updated = add_sources(updated, card_files)
        updated = link_knowledge(updated, card_files, exists)
    return updated, None


def apply_facts(
    items: list[object],
    digest: str,
    repos: list[str],
    read: Callable[[str], str],
    *,
    sid8: str,
    card_files: list[str],
    today: str,
    profile_path: Callable[[str], str],
    allowed: Callable[[str], bool],
    exists: Callable[[str], bool],
    preset: str = "none",
) -> tuple[dict[str, str], list[dict[str, str]], dict[str, int]]:
    written: list[dict[str, str]] = []
    dropped: Counter[str] = Counter()
    counts: Counter[str] = Counter()
    texts: dict[str, str] = {}
    if len(items) > FACTS_CONSIDERED:
        dropped["capped"] += len(items) - FACTS_CONSIDERED
    for item in items[:FACTS_CONSIDERED]:
        problem, rel, fact = check_fact(item, digest, repos)
        updated: str | None = None
        if problem is None and not allowed(rel):
            problem = "path"
        if problem is None:
            base = texts[rel] if rel in texts else read(rel)
            if any(
                sameline.covers(writegate.claim(x), fact["text"], preset)
                for x in mdscan.live_rows(base)
                if x.startswith("- ")
            ):
                problem = "duplicate"
            elif len(written) >= FACTS_PER_RUN or counts[rel] >= FACTS_PER_FILE:
                problem = "capped"
            else:
                shown = profile_path(rel[9:-3]) if rel.startswith("projects/") else ""
                assert isinstance(item, dict)
                updated, problem = place_fact(
                    rel,
                    base,
                    item,
                    fact,
                    sid8=sid8,
                    repos=repos,
                    card_files=card_files,
                    today=today,
                    profile_path=shown,
                    exists=exists,
                )
        if problem or updated is None:
            dropped[problem or "invalid"] += 1
            continue
        texts[rel] = updated
        counts[rel] += 1
        written.append({"file": rel, "text": fact["text"][:160]})
    return texts, written, dict(dropped)


class Live:
    """The lines of a text while it changes, an empty one for each that was only comment."""

    def __init__(self, text: str, lines: list[str]) -> None:
        self.lines = lines
        self.hidden = {i for i, x in enumerate(mdscan.live_rows(text)) if x != lines[i]}

    def __call__(self) -> list[str]:
        return ["" if i in self.hidden else x for i, x in enumerate(self.lines)]


def repeated_line(
    lines: list[str],
    item: object,
    value: dict[str, Any],
    shown: Mapping[str, int],
    apart: Collection[int],
    preset: str = "none",
) -> tuple[int | None, str]:
    """The line a proposed pitfall says it repeats (`same_as`), and what became of the claim:
    `merged`, `unknown` (an id the prompt did not show), `distinct` (the user said the two differ),
    `unrelated` (they have nothing in common, `dupcand.related`) or empty without one. A refused
    claim is judged as new."""
    name = dupcand.clean_id(text_field(item.get("same_as"))) if isinstance(item, dict) else ""
    if not name:
        return None, ""
    if name not in shown:
        return None, "unknown"
    index = shown[name]
    if index in apart:
        return None, "distinct"
    if not dupcand.related(
        lines[index], value["text"], value["triggers"], value["evidence"], preset
    ):
        return None, "unrelated"
    return index, "merged"


def merge_note(old: str, new: str, value: dict[str, Any]) -> dict[str, str]:
    """What a merge left out of the vault, for the run row: the line it went into, and the text
    and evidence that are not on it."""
    before, after = dupcand.text_of(old), dupcand.text_of(new)
    if after != before:
        return {"into": after, "replaced": before}
    return {"into": after, "text": value["text"], "evidence": value["evidence"]}


def general_line(line: str) -> bool:
    """A pitfall without triggers, shown at every session start; a first trigger would end that."""
    parts = pitfalldup.split(line)
    return parts is not None and not parts[1]


def no_guard(lines: list[str], index: int | None) -> bool:
    found = pitfallfmt.parse(lines[index]) if index is not None else None
    return found is not None and not found.guard


def apply_pitfalls(
    text: str,
    items: list[object],
    digest: str,
    sid8: str,
    today: str,
    shown: Mapping[str, int] | None = None,
    acked: Collection[dupcand.Pair] = (),
    search: patterns.Search = patterns.search,
    guard_of: Callable[[object], str] = lambda _: "",
    preset: str = "none",
) -> tuple[str | None, list[dict[str, Any]], dict[str, int]]:
    """`shown`: the ids of the lines in the prompt, to their index in `text` (`same_as`);
    `acked`: the pairs of texts said to be different lessons; `guard_of`: the proposed guard when
    a failed command of this segment confirms it. A guard may fill an empty place on a line that is
    there; an `error`, or the first trigger, comes only with a new line, since it changes how the
    line is delivered (no longer at every start)."""
    written: list[dict[str, Any]] = []
    dropped: Counter[str] = Counter()
    if len(items) > PITFALLS_CONSIDERED:
        dropped["capped"] += len(items) - PITFALLS_CONSIDERED
    lines = mdscan.rows(text)
    live = Live(text, lines)
    known = {fold.fold(f["text"].rstrip(".")) for f in topics.pitfall_lines(text)}
    for item in items[:PITFALLS_CONSIDERED]:
        problem, value = pitfall_item(item, digest, search)
        key = fold.fold(value["text"].rstrip(".")) if value else ""
        guard = guard_of(item.get("guard")) if value and isinstance(item, dict) else ""
        apart = dupcand.apart(live(), value["text"], acked) if value else {}
        same = dupcand.find(live(), value["text"], preset, skip=apart) if value else None
        if problem is None and key in known and not (guard and no_guard(lines, same)):
            problem = "duplicate"
        elif problem is None and len(written) >= PITFALLS_PER_RUN:
            problem = "capped"
        if problem or value is None:
            dropped[problem or "invalid"] += 1
            continue
        near, claim = repeated_line(lines, item, value, shown or {}, apart, preset)
        if key in known:  # the text of a line that is there: its guard belongs to that line
            near = same
        note = {"text": value["text"][:160], "triggers": value["triggers"]}
        note |= {"same_as": claim} if claim else {}
        only_claimed = near is not None and near != same
        near = same if near is None else near
        if near is not None:
            old = lines[near]
            lines[near] = pitfalldup.merge(
                old,
                value["text"],
                [] if general_line(old) else value["triggers"],
                value["evidence"],
                sid8,
                today,
                preset,
                guard=guard,
                keep_text=only_claimed,
            )
            note |= merge_note(old, lines[near], value)
            known.add(key)
            written.append(note)
            continue
        trig = ", ".join(value["triggers"]) or "-"
        fields = pitfallfmt.Fields(
            value["text"],
            trig,
            f"{value['evidence']}; segment {sid8}",
            today,
            guard=guard,
            error=value["error"],
        )
        line = pitfallfmt.render(fields)
        if len(line) > topics.PITFALL_LINE_CHARS:  # the lesson matters more than its patterns
            line = pitfallfmt.render(fields._replace(guard="", error=""))
        lines.append(line)
        known.add(key)
        written.append(note)
    if not written:
        return None, written, dict(dropped)
    if not text.strip():
        lines = PITFALLS_HEADER + [row for row in lines if row.startswith("- ")]
    return "\n".join(lines) + "\n", written, dict(dropped)


def close_proposal(lines: list[str], raw: object, digest: str) -> dict[str, str] | None:
    """A thread the segment shows resolved: a candidate for the user to decide, never a close."""
    if not isinstance(raw, dict):
        return None
    line = text_field(raw.get("line"))
    reason = text_field(raw.get("reason"))
    evidence = text_field(raw.get("evidence"))
    if not any(row.rstrip() == line for row in lines if row.startswith("- ")):
        return None
    if not (
        CLOSE_REASON_CHARS[0] <= len(reason) <= CLOSE_REASON_CHARS[1]
        and CLOSE_EVIDENCE_CHARS[0] <= len(evidence) <= CLOSE_EVIDENCE_CHARS[1]
    ):
        return None
    if privacy.scan(reason) or privacy.scan(evidence) or not anchored(evidence, digest):
        return None
    return {"line": line, "reason": reason, "evidence": evidence}


def open_check(
    lines: list[str], item: object, tags: dict[str, str], preset: str = "none"
) -> tuple[str, str, str]:
    """(reason, tag, text) for a proposed open thread: reason "" when it may be written, else
    the first check it fails: format, privacy, length, duplicate, tag (per-tag cap), cap (#75)."""
    if not isinstance(item, dict):
        return "format", "", ""
    tag = tags.get(text_field(item.get("tag")).casefold()) or ""
    text = text_field(item.get("text"))
    if not tag or "·" in text or "[" in text or SECOND_PERSON_RE.search(text):
        return "format", tag, text
    if privacy.scan(text):
        return "privacy", tag, text
    if not THREAD_CHARS[0] <= len(text) <= THREAD_CHARS[1]:
        return "length", tag, text
    open_lines = [row for row in lines if row.startswith("- ")]
    if any(
        tag.casefold() in thread_tags(row) and threadscan.open_already(row, text, preset)
        for row in open_lines
    ):
        return "duplicate", tag, text
    if sum(1 for row in open_lines if tag.casefold() in thread_tags(row)) >= THREAD_TAG_LINES:
        return "tag", tag, text
    if len(open_lines) >= THREAD_LINES:
        return "cap", tag, text
    return "", tag, text


def near_open(
    lines: list[str], item: object, tags: dict[str, str], preset: str = "none"
) -> tuple[int, str] | None:
    if not isinstance(item, dict):
        return None
    tag = tags.get(text_field(item.get("tag")).casefold())
    text = text_field(item.get("text"))
    bad = "·" in text or "[" in text or privacy.scan(text) or SECOND_PERSON_RE.search(text)
    if not tag or not THREAD_CHARS[0] <= len(text) <= THREAD_CHARS[1] or bad:
        return None
    index = threadscan.near_index(lines, [tag], text, preset)
    if index is None or threadscan.open_already(lines[index], text, preset):
        return None
    return index, threadscan.reword(lines[index], text)


def apply_threads(
    text: str,
    threads: dict[str, Any],
    tags: dict[str, str],
    today: str,
    digest: str = "",
    preset: str = "none",
) -> tuple[str | None, dict[str, Any]]:
    """`dropped` counts every proposal not used and `dropped_reasons` says why; an open dropped
    only because threads.md or its tag is full is kept in `held` so the caller can
    stage it instead of losing it ({tag, text, reason}, #75)."""
    out: dict[str, Any] = {"opened": [], "closed": [], "proposals": [], "dropped": 0, "held": []}
    reasons: Counter[str] = Counter()
    opens, closes = as_list(threads.get("open")), as_list(threads.get("close"))
    lines = mdscan.rows(text)
    live = Live(text, lines)
    reasons["close"] += max(0, len(closes) - THREAD_CLOSES)
    for raw in closes[:THREAD_CLOSES]:
        proposal = close_proposal(live(), raw, digest)
        if proposal is None:
            reasons["close"] += 1
        else:
            out["proposals"].append(proposal)
    out["updated"] = []
    for n, item in enumerate(opens):
        spot = near_open(live(), item, tags, preset) if n < THREAD_OPENS else None
        reason, tag, body = ("", "", "") if spot else open_check(live(), item, tags, preset)
        if spot is not None:
            lines[spot[0]] = spot[1]
            out["updated"].append(spot[1])
        elif reason in ("cap", "tag"):
            reasons[reason] += 1
            out["held"].append({"tag": tag, "text": body, "reason": reason})
        elif reason or n >= THREAD_OPENS:
            reasons[reason or "count"] += 1
        else:
            line = f"- [{tag}] {body} · since {today}"
            lines.append(line)
            out["opened"].append(line)
    out["dropped_reasons"] = dict(sorted((k, v) for k, v in reasons.items() if v))
    out["dropped"] = sum(reasons.values())
    if not (out["opened"] or out["closed"] or out["updated"]):
        return None, out
    if not text.strip():
        lines = ["# Threads", "", *lines]
    return "\n".join(lines) + "\n", out
