import hashlib
import re
from collections.abc import Callable, Collection, Mapping
from typing import Any

from juno.core import (
    fold,
    knowblock,
    linekey,
    patterns,
    pitfallfmt,
    procblock,
    trigshape,
    vaultfmt,
)
from juno.core.bashview import bash_parts
from juno.core.inject import CONTEXT_LABEL, RULES_LABEL, neutralize
from juno.core.knowblock import SUMMARY_LINES as SUMMARY_LINES
from juno.core.knowblock import knowledge_block as knowledge_block
from juno.core.procblock import PROCEDURE_BLOCK_CHARS as PROCEDURE_BLOCK_CHARS
from juno.core.procblock import STEP_RE as STEP_RE
from juno.core.procblock import procedure_block as procedure_block
from juno.core.procblock import short as short
from juno.core.procfmt import procedure_text as procedure_text
from juno.core.trigshape import pattern as pattern
from juno.core.view import VaultView

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
KNOWLEDGE_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]{0,99})\.md$")
TRIGGERS_RE = re.compile(r"^triggers:[ \t]*(.*)$", re.I)
WHO_RE = re.compile(r"[^A-Za-z0-9_-]")
PITFALLS_FILE = "pitfalls.md"
PROCEDURE_DIR = "procedures"
PROCEDURE_PREFIX = trigshape.PROCEDURE_PREFIX
KNOWLEDGE_PREFIX = trigshape.KNOWLEDGE_PREFIX
TOPIC_DIR = "topics"
REPO_DIR = "repos"
MAX_TRIGGERS = 20
TRIGGER_CHARS = (2, 60)
SCAN_CHARS = 20000
PATH_KEYS = ("file_path", "path", "notebook_path")
PATTERN_KEYS = {"Glob": "pattern", "Grep": "glob"}
PITFALL_LINE_CHARS = 800
GENERAL_LINES = 5
GENERAL_CHARS = 1200
PITFALL_CAP = 3
PITFALL_PREFIX = "pitfall-"
EVIDENCE_TOKEN = re.compile(r"[\w./-]+")
EVIDENCE_TAIL = re.compile(r";\s*segment\b.*$", re.I)
# Interpreters and tools: their name in a pitfall's evidence says nothing about the error.
EXECUTABLE_RE = re.compile(
    r"^(python[\d.]*|node(js)?|npm|npx|pnpm|yarn|bun|deno|bash|sh|zsh|fish|ruby|perl|php|java"
    r"|go|cargo|uvx?|pip[\d.]*|make|sudo|env|git|gh|juno)$"
)
PHRASE_CHARS = (8, 80)
HYPHEN_WORD = re.compile(r"[^\W_]+(?:-[^\W_]+)+")
SYSTEM_DIRS = frozenset(
    "tmp var usr etc bin sbin opt home dev proc sys lib root srv mnt private users".split()
)
GLOB_MARKS = re.compile(r"[*?\[\]{}]")
# Plain words common enough that hitting them says nothing, alone or together: a pitfall
# fires only when one of its triggers is NOT in this set. Everything else (multi-word terms, flags,
# paths, names with _ . - or digits) counts as specific.
GENERIC_TRIGGERS = frozenset(
    """git gh status run version update upgrade grep juno tests test commit config branch push
    pull log diff add check build install deploy checkout ref tag format zsh bash shell repo
    repos scope file files claude knowledge vault ls cd cat sed echo head tail mcp wc sort uniq
    xargs mkdir touch which""".split()
)

Entry = list[Any]


def topic_slug(name: str) -> str | None:
    """Slug of a rules-relative name like ``topics/git.md``."""
    if not (name.startswith(TOPIC_DIR + "/") and name.endswith(".md")):
        return None
    slug = name[len(TOPIC_DIR) + 1 : -len(".md")]
    return slug if SLUG_RE.match(slug) else None


def topic_relpath(slug: str) -> str:
    return f"rules/{TOPIC_DIR}/{slug}.md"


def split_triggers(raw: str | None, preset: str = "none") -> list[str]:
    found: list[str] = []
    for part in (raw or "").split(","):
        trigger = fold.fold(part, preset)
        if trigger and trigger not in found:
            found.append(trigger)
    return found


def trigger_problem(trigger: str) -> str | None:
    low, high = TRIGGER_CHARS
    if not low <= len(trigger) <= high:
        return f"trigger {trigger!r} must be {low} to {high} characters"
    if not any(ch.isalnum() for ch in trigger):
        return f"trigger {trigger!r} needs a letter or digit"
    if "·" in trigger or any(not ch.isprintable() for ch in trigger):
        return f"trigger {trigger!r} has a '·' or a control character"
    return None


def is_specific(trigger: str) -> bool:
    """Specific by shape: a flag, path, dotted/hyphenated/underscored/digit name or a phrase.

    A plain alphabetic word is never specific by shape, listed in the stoplist or not.
    """
    if trigger in GENERIC_TRIGGERS:
        return False
    words = trigger.split()
    if len(words) > 1:
        return any(w not in GENERIC_TRIGGERS for w in words)
    return any(not ch.isalpha() for ch in trigger)


def plain_triggers_problem(triggers: list[str]) -> str | None:
    """Doctor warning: no trigger is specific by shape and exactly one is a non-stoplist word."""
    if any(pitfall_strong(t, frozenset()) for t in triggers):
        return None
    if sum(pitfall_counts(t) for t in triggers) != 1:
        return None
    return (
        "triggers are plain words (" + ", ".join(triggers) + "); the pitfall fires only when one "
        "is the command's executable or two of them match; add a flag, a path with a directory "
        "part or a file name"
    )


def stoplisted(trigger: str, extra: Collection[str] = ()) -> bool:
    """A `GENERIC_TRIGGERS` word or a `[triggers] stoplist` entry (#67)."""
    return trigger in GENERIC_TRIGGERS or trigger in extra


def triggers_problem(triggers: list[str], extra: Collection[str] = ()) -> str | None:
    if triggers and all(stoplisted(t, extra) for t in triggers):
        return (
            "triggers are all generic words (" + ", ".join(triggers) + "); add a specific one "
            "(a flag, a path, a tool or error term) so the pitfall does not fire on every call"
        )
    return None


def file_triggers(text: str, preset: str = "none") -> list[str]:
    for line in text.splitlines():
        if line.startswith("- "):
            break
        match = TRIGGERS_RE.match(line.strip())
        if match:
            return split_triggers(match.group(1), preset)
    return []


def set_triggers(text: str, scope: str, triggers: list[str]) -> str:
    line = "triggers: " + ", ".join(triggers)
    lines = text.splitlines() if text else [f"# Rules: {scope}", ""]
    for i, current in enumerate(lines):
        if current.startswith("- "):
            break
        if TRIGGERS_RE.match(current.strip()):
            lines[i] = line
            return "\n".join(lines) + "\n"
    at = 1 if lines and lines[0].startswith("#") else 0
    lines.insert(at, line)
    if len(lines) == at + 1 or lines[at + 1].strip():
        lines.insert(at + 1, "")
    return "\n".join(lines) + "\n"


def field_list(value: str | list[str] | None, preset: str) -> list[str]:
    if isinstance(value, list):
        return split_triggers(",".join(str(v) for v in value), preset)
    return split_triggers(value if isinstance(value, str) else "", preset)


def pitfall_line(line: str, preset: str = "none") -> dict[str, Any] | None:
    parts = pitfallfmt.parse(line)
    if parts is None:
        return None
    raw = parts.triggers
    triggers = [] if raw == pitfallfmt.NO_TRIGGERS else split_triggers(raw, preset)
    if raw != pitfallfmt.NO_TRIGGERS and (
        not triggers or any(trigger_problem(t) for t in triggers)
    ):
        return None
    return {
        "text": parts.text,
        "triggers": triggers[:MAX_TRIGGERS],
        "date": parts.date,
        "evidence": parts.evidence,
        "guard": parts.guard,
        "error": parts.error,
    }


def pitfall_lines(text: str, preset: str = "none") -> list[dict[str, Any]]:
    found = [
        pitfall_line(line, preset)
        for line in text.splitlines()
        if line.startswith("- ") and len(line) <= PITFALL_LINE_CHARS
    ]
    return [f for f in found if f]


def pitfall_name(text: str, preset: str = "none") -> str:
    digest = hashlib.sha256(fold.fold(text, preset).encode("utf-8")).hexdigest()[:8]
    return PITFALL_PREFIX + digest


def build_entries(files: list[tuple[str, str]], preset: str = "none") -> list[Entry]:
    entries: list[Entry] = []
    for relpath, text in files:
        if relpath == PITFALLS_FILE:
            for found in pitfall_lines(text, preset):
                # A pattern that may not run counts as absent; `juno doctor` names it.
                error, guard = patterns.usable(found["error"]), patterns.usable(found["guard"])
                if found["triggers"] or error or guard:
                    entries.append(
                        [
                            pitfall_name(found["text"], preset),
                            relpath,
                            found["triggers"],
                            found["text"],
                            found["evidence"],
                            error,
                            guard,
                        ]
                    )
            continue
        sub, name = relpath.split("/", 1)
        if sub == PROCEDURE_DIR:
            fields, _ = vaultfmt.parse_frontmatter(text)
            if (
                vaultfmt.is_archived(fields)
                or vaultfmt.is_private(fields)
                or not name.endswith(".md")
            ):
                continue
            triggers = [
                t for t in field_list(fields.get("triggers"), preset) if not trigger_problem(t)
            ][:MAX_TRIGGERS]
            if triggers and SLUG_RE.match(name[:-3]):
                entries.append([PROCEDURE_PREFIX + name[:-3], relpath, triggers])
            continue
        if sub == "rules":
            slug = topic_slug(name)
            if slug:
                entries.append(
                    ["topic-" + slug, relpath, file_triggers(text, preset)[:MAX_TRIGGERS]]
                )
            continue
        fields, _ = vaultfmt.parse_frontmatter(text)
        if vaultfmt.is_archived(fields) or vaultfmt.is_private(fields):
            continue
        triggers = [
            t for t in field_list(fields.get("triggers"), preset) if not trigger_problem(t)
        ][:MAX_TRIGGERS]
        found_name = KNOWLEDGE_RE.match(name)
        if triggers and found_name:
            entries.append([KNOWLEDGE_PREFIX + found_name.group(1), relpath, triggers])
    return [e for e in entries if e[2] or len(e) > 3]


def search_text(text: str, preset: str = "none") -> str:
    """The folded text, plus its stems for a language with a suffix strip (one per line)."""
    folded = fold.fold(text[:SCAN_CHARS], preset)
    extra = fold.stems(folded, fold.stem_preset(text[:SCAN_CHARS], preset))
    return folded + ("\n" + "\n".join(extra) if extra else "")


def path_views(paths: tuple[str, ...], preset: str = "none") -> list[str]:
    """Each path as ``/a/b/name.ext/`` and ``/a/b/name/``: a trigger matches whole segments."""
    views: list[str] = []
    for raw in paths:
        segments = [s for s in fold.fold(raw, preset).split("/") if s]
        if not segments:
            continue
        views.append("/" + "/".join(segments) + "/")
        stem = segments[-1].rpartition(".")[0]
        if stem:
            views.append("/" + "/".join([*segments[:-1], stem]) + "/")
    return views


def path_match(trigger: str, views: list[str]) -> bool:
    core = trigger.strip("/")
    if not core or " " in core:
        return False
    if core.startswith(".") and "/" not in core:
        return any(v.rstrip("/").endswith(core) for v in views)
    return any("/" + core + "/" in v for v in views)


def matched_triggers(entry: Entry, haystack: str, views: list[str] | None = None) -> list[str]:
    return [
        t
        for t in entry[2]
        if (t in haystack and pattern(t).search(haystack)) or path_match(t, views or [])
    ]


def plain_pitfalls_warning(text: str, preset: str = "none") -> str | None:
    """Doctor warning naming the pitfalls.md lines whose only trigger is a plain word."""
    rows = [
        n
        for n, x in enumerate(text.splitlines(), 1)
        if x.startswith("- ")
        and (f := pitfall_line(x, preset))
        and plain_triggers_problem(f["triggers"])
    ]
    if not rows:
        return None
    shown = ", ".join(map(str, rows[:5])) + (", ..." if len(rows) > 5 else "")
    return (
        f"pitfalls.md: {len(rows)} line{'s' if len(rows) > 1 else ''} ({shown}) with only a "
        "plain-word trigger; it fires only when that word is the command's executable or a "
        "second trigger matches; add a flag, a path with a directory part or a file name"
    )


def is_exe(trigger: str, execs: frozenset[str]) -> bool:
    return trigger in execs and trigger not in GENERIC_TRIGGERS


def lone_hyphen(trigger: str) -> bool:
    """A single hyphenated word (tool, plugin or repository name), not a flag or a path."""
    return bool(HYPHEN_WORD.fullmatch(trigger))


def system_dir(trigger: str) -> bool:
    """A bare system directory like ``/tmp``: it matches any path under it."""
    return "/" in trigger and trigger.strip("/") in SYSTEM_DIRS


def pitfall_strong(trigger: str, execs: frozenset[str]) -> bool:
    """Fires a pitfall alone: not a tool executable, a bare system directory or a lone
    hyphenated word, even when the call runs it as its own executable."""
    if EXECUTABLE_RE.match(trigger) or lone_hyphen(trigger):
        return False
    if is_exe(trigger, execs):
        return True
    return is_specific(trigger) and not system_dir(trigger)


def pitfall_counts(trigger: str) -> bool:
    return not (trigger in GENERIC_TRIGGERS or EXECUTABLE_RE.match(trigger) or system_dir(trigger))


def pitfall_score(found: list[str], execs: frozenset[str] = frozenset()) -> int:
    return sum(3 if pitfall_strong(t, execs) else 1 for t in found)


def pitfall_fires(
    found: list[str], execs: frozenset[str] = frozenset(), repeated: bool = False
) -> bool:
    """One strong trigger, or two counted ones; a lone hyphenated word also fires when the call
    repeats the pitfall's error."""
    if any(pitfall_strong(t, execs) for t in found):
        return True
    counted = [t for t in found if pitfall_counts(t)]
    return len(counted) >= 2 or (repeated and any(lone_hyphen(t) for t in counted))


Judge = Callable[[Entry, list[str], str], bool]


def matches(
    entries: list[Entry],
    text: str,
    preset: str = "none",
    execs: frozenset[str] = frozenset(),
    paths: tuple[str, ...] = (),
    judge: Judge | None = None,
    judge_text: str | None = None,
) -> list[Entry]:
    """Entries a call matches. `judge` has the last word on a topic rule, knowledge item or
    procedure (entry, matched triggers, folded text) unless a trigger matched a whole path
    segment, which is specific enough; for a procedure only a trigger that is not a plain word
    (a directory named `review` says nothing about a review flow) and a knowledge item's only a
    trigger not `trigshape.generic` (#80). The judge reads `judge_text` when given: a tool
    call's command words without its tool name. Paths are never judged, so a Read, Edit or Grep
    matched only by generic triggers does not fire. A pitfall is judged by `pitfall_fires`."""
    if not entries or not (text or paths):
        return []
    haystack = search_text(text, preset)
    judged = haystack if judge_text is None else search_text(judge_text, preset)
    views = path_views(paths, preset)
    hits: list[Entry] = []
    spots: list[int] = []
    scores: list[int] = []
    for entry in entries:
        found = matched_triggers(entry, haystack, views)
        if not found:
            continue
        if len(entry) > 3:
            repeated = any(map(lone_hyphen, found)) and repeats(
                entry, " ".join([text, *paths]), preset
            )
            if not pitfall_fires(found, execs, repeated):
                continue
            spots.append(len(hits))
            scores.append(pitfall_score(found, execs))
        elif (
            judge is not None
            and not any(path_match(t, views) for t in trigshape.path_proof(entry[0], found))
            and not judge(entry, found, judged)
        ):
            continue
        hits.append(entry)
    ranked = sorted(range(len(spots)), key=lambda i: -scores[i])
    picked = [hits[spots[i]] for i in ranked]
    for spot, entry in zip(spots, picked, strict=True):
        hits[spot] = entry
    return hits


def error_parts(evidence: str) -> tuple[str, str]:
    """The evidence's error: everything after the first ``: `` and the part after the last."""
    text = EVIDENCE_TAIL.sub("", evidence)
    _, sep, rest = text.partition(": ")
    return (rest if sep else text), (text.rpartition(": ")[2] if sep else "")


def evidence_tokens(evidence: str, preset: str = "none", fix: str = "") -> list[str]:
    """Distinctive tokens of the error part of the evidence: no executable names, no token the
    pitfall's own fix text also uses (the evidence often quotes the fix command)."""
    own = {t.strip("./-") for t in EVIDENCE_TOKEN.findall(fold.fold(fix, preset))}
    found: list[str] = []
    for token in EVIDENCE_TOKEN.findall(fold.fold(error_parts(evidence)[0], preset)):
        token = token.strip("./-")
        if (
            len(token) >= 6
            and re.search(r"[_./\d-]", token)
            and not EXECUTABLE_RE.match(token)
            and token not in own
            and token not in found
        ):
            found.append(token)
    return found


def repeats(entry: Entry, text: str, preset: str = "none") -> bool:
    """True when the call repeats the pitfall's error: its last error phrase or a distinctive
    token of the error part."""
    if len(entry) < 5:
        return False
    haystack = search_text(text, preset)
    phrase = fold.fold(error_parts(entry[4])[1], preset)
    low, high = PHRASE_CHARS
    if low <= len(phrase) <= high and " " in phrase and phrase in " ".join(haystack.split()):
        return True
    return any(
        t in haystack and pattern(t).search(haystack)
        for t in evidence_tokens(entry[4], preset, entry[3])
    )


def tool_parts(
    tool: object, tool_in: dict[str, Any]
) -> tuple[str, frozenset[str], tuple[str, ...]]:
    """What a tool call says (text), its executables and the paths it names."""
    parts = [str(tool or "")]
    execs: frozenset[str] = frozenset()
    paths: list[str] = []
    if tool == "Bash" and isinstance(tool_in.get("command"), str):
        text, execs, paths_found = bash_parts(tool_in["command"])
        parts.append(text)
        paths += paths_found
    paths += [tool_in[k] for k in PATH_KEYS if isinstance(tool_in.get(k), str)]
    pattern_in = tool_in.get(PATTERN_KEYS.get(str(tool), ""))
    if isinstance(pattern_in, str):
        parts.append(pattern_in)
        paths.append(GLOB_MARKS.sub("", pattern_in))
    return "\n".join(parts), execs, tuple(paths)


def who(agent: object) -> str:
    if not agent:
        return "main"
    return "a-" + WHO_RE.sub("", str(agent))[:64]


def topic_block(view: VaultView, name: str, relpath: str) -> str:
    texts = [] if view.hidden(relpath) else vaultfmt.rule_texts(view.read(relpath))
    if not texts:
        return ""
    head = f"[topic {name[len('topic-') :]} · {relpath}]"
    return "\n".join([head] + ["- " + neutralize(t) for t in texts])


def pitfall_block(view: VaultView, text: str) -> str:
    if view.hidden(PITFALLS_FILE):
        return ""
    return f"[Pitfall · {PITFALLS_FILE}] {neutralize(text)}"


def general_block(
    view: VaultView, preset: str = "none", marks: Mapping[str, str] | None = None
) -> str:
    """`marks`: line key (`core/linekey`) -> the suffix of a doubtful line."""
    text = view.read(PITFALLS_FILE)
    if not text or view.hidden(PITFALLS_FILE, text):
        return ""
    found = [
        f
        for f in pitfall_lines(text, preset)
        if not f["triggers"] and not patterns.usable(f["error"])
    ]
    ranked = sorted(enumerate(found), key=lambda p: (p[1]["date"], p[0]), reverse=True)
    head = f"[Pitfalls · {PITFALLS_FILE}]"
    lines: list[str] = []
    used = len(CONTEXT_LABEL) + len(head) + 3
    for _, f in ranked[:GENERAL_LINES]:
        mark = marks.get(linekey.key(f["text"])) if marks else ""
        line = "- " + neutralize(f["text"]) + (f" ({mark})" if mark else "")
        if used + len(line) + 1 > GENERAL_CHARS:
            break
        lines.append(line)
        used += len(line) + 1
    return CONTEXT_LABEL + ":\n" + "\n".join([head, *lines]) if lines else ""


def render(
    view: VaultView,
    hits: list[Entry],
    claim: Callable[[str], bool],
    budget: int,
    used: int = 0,
    again: frozenset[str] = frozenset(),
    review: frozenset[str] = frozenset(),
    skills: Mapping[str, str] | None = None,
    found: Mapping[str, list[str]] | None = None,
    marks: Mapping[str, Any] | None = None,
    lines: dict[str, list[str]] | None = None,
) -> str:
    """`skills`: procedure slug -> the model-invocable skill that holds its current steps.
    `found`: item name -> the triggers that matched; `marks`: item name -> a suffix its text
    carries, or line key -> suffix for a knowledge file (`adapters/itemgate`). `lines` is filled
    before the claim: knowledge item -> the keys of the vault lines its block shows."""
    rules: list[str] = []
    notes: list[str] = []
    pitfalls = 0
    files = sum(h[0].startswith(KNOWLEDGE_PREFIX) for h in hits)
    room = (
        knowblock.KNOWLEDGE_CHARS
    )  # for all knowledge files of the call; one leaves its rest to the next
    for hit in hits:
        name, relpath = hit[0], hit[1]
        if len(hit) > 3 and pitfalls >= PITFALL_CAP:
            continue
        is_topic = name.startswith("topic-")
        if is_topic:
            block = topic_block(view, name, relpath)
        elif name.startswith(PROCEDURE_PREFIX):
            slug = name[len(PROCEDURE_PREFIX) :]
            block = procblock.block(view, relpath, (skills or {}).get(slug, ""))
            if block and slug in review:
                block = block.replace("] ", "] (needs review: its last runs failed) ", 1)
        elif len(hit) > 3:
            block = pitfall_block(view, hit[3])
        else:
            fired = (found or {}).get(name, ())
            doubts = (marks or {}).get(name)
            share = min(budget - used, max(knowblock.FILE_CHARS, room // max(files, 1)))
            block, keys = knowblock.block(view, relpath, fired, doubts, budget=share)
            files -= 1
            if lines is not None:
                lines[name] = keys
        if block and len(hit) > 3 and (marks or {}).get(name):
            block += f" ({(marks or {})[name]})"
        label = RULES_LABEL if is_topic else CONTEXT_LABEL
        extra = len(block) + 1 + (len(label) + 2 if not (rules if is_topic else notes) else 0)
        if not block or used + extra > budget:
            continue
        if not (claim(name) or (name in again and claim(name + ".again"))):
            continue
        pitfalls += len(hit) > 3
        room -= len(block) if name.startswith(KNOWLEDGE_PREFIX) else 0
        (rules if is_topic else notes).append(block)
        used += extra
    parts: list[str] = []
    if rules:
        parts.append(RULES_LABEL + ":\n" + "\n".join(rules))
    if notes:
        parts.append(CONTEXT_LABEL + ":\n" + "\n".join(notes))
    return "\n".join(parts)


def ordered(hits: list[Entry]) -> list[Entry]:
    return [h for h in hits if h[0].startswith("topic-")] + [
        h for h in hits if not h[0].startswith("topic-")
    ]
