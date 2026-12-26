import re
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass

from juno.core import fold

TOP_KINDS = {
    "protocol": "protocol",
    "rules": "rule",
    "self": "self",
    "decisions": "decision",
    "knowledge": "knowledge",
    "procedures": "procedure",
    "projects": "project",
    "tasks": "task",
    "handoffs": "handoff",
    "notes": "note",
    "backlog": "backlog",
    "ideas": "idea",
    "archive": "archive",
    "_generated": "generated",
}
ROOT_KINDS = {
    "core.md": "core",
    "juno-brain.toml": "config",
    "inbox.md": "inbox",
    "threads.md": "threads",
    "pitfalls.md": "pitfalls",
    "glossary.md": "glossary",
}
PROTECTED_TOPS = frozenset({"rules", "tasks", "handoffs", "projects", "decisions", "self"})
# glossary.md is the user's synonym list for search (#105): read as settings, never as content.
NEVER_INJECTED_KINDS = frozenset({"archive", "generated", "config", "glossary"})

FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
WIKILINK_RE = re.compile(r"\[\[([^\[\]]+?)\]\]")
FM_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)[ \t]*:(?:[ \t]+(.*)|[ \t]*)$")
PIN_MARK = " · pinned"
RULE_LINE_RE = re.compile(
    r'^- (\d{4}-\d{2}-\d{2}) · (.+?) · src: (?:user (\S{1,8}) · "(.*)"|unquoted|import:\S+)'
    r"( · pinned)?\s*$"
)
CARD_HEAD_RE = re.compile(r"^## (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) · (.+?) · (.+?) · (\S{1,8})[ \t]*$")
THREAD_RE = re.compile(r"^- \[([^\]\n]+)\] (.+)$")
FINISHED_STATUSES = (
    "done",
    "dropped",
    "archived",
    "closed",
    "resolved",
    "cancelled",
    "canceled",
    "completed",
    "bitti",
    "kapandi",
    "tamamlandi",
    "cozuldu",
    "iptal",
)

Fields = dict[str, str | list[str]]


def kind_of(relpath: str) -> str:
    normal = unicodedata.normalize("NFC", relpath).replace("\\", "/").lstrip("/")
    if "/" not in normal:
        return ROOT_KINDS.get(normal, "other")
    return TOP_KINDS.get(normal.split("/", 1)[0].casefold(), "other")


def top_of(relpath: str) -> str:
    return unicodedata.normalize("NFC", relpath).split("/", 1)[0].casefold()


def rule_scope(relpath: str) -> str | None:
    if kind_of(relpath) != "rule" or not relpath.endswith(".md"):
        return None
    parts = relpath.split("/")
    if len(parts) == 3 and parts[1] in ("repos", "topics"):
        kind = "repo" if parts[1] == "repos" else "topic"
        return f"{kind}:{parts[2][:-3]}"
    if len(parts) != 2:
        return None
    name = parts[1][:-3]
    return "global" if name == "global" else "ticket:" + name


def unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def strip_comment(value: str) -> str:
    value = value.strip()
    if value.startswith(('"', "'")):
        quote = value[0]
        end = value.find(quote, 1)
        return value[: end + 1] if end > 0 else value
    return re.split(r"[ \t]+#", value, maxsplit=1)[0].strip()


def split_inline(inner: str) -> list[str]:
    """Items of an inline list body; a comma inside a quoted item does not split it."""
    items: list[str] = []
    pos = 0
    while pos < len(inner):
        while pos < len(inner) and inner[pos] in " \t":
            pos += 1
        stop = inner.find(",", pos)
        stop = len(inner) if stop < 0 else stop
        quote = inner[pos : pos + 1]
        close = inner.find(quote, pos + 1) if quote in ("'", '"') else -1
        if close > 0:
            end = inner.find(",", close)
            end = len(inner) if end < 0 else end
            if not inner[close + 1 : end].strip():
                items.append(inner[pos + 1 : close])
                pos = end + 1
                continue
        items.append(unquote(inner[pos:stop]))
        pos = stop + 1
    return [i for i in items if i.strip()]


def parse_frontmatter(text: str) -> tuple[Fields, str]:
    lines = text.removeprefix("\ufeff").split("\n")
    first = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first is None or lines[first].rstrip() != "---":
        return {}, text
    end = next(
        (i for i in range(first + 1, len(lines)) if lines[i].rstrip() in ("---", "...")), None
    )
    if end is None:
        return {}, text
    body = "\n".join(lines[end + 1 :])
    return parse_fields(lines[first + 1 : end]), body


def block_list(lines: list[str], start: int) -> tuple[list[str], bool, int]:
    items: list[str] = []
    bad = False
    j = start
    while j < len(lines):
        nxt = lines[j].rstrip("\r")
        stripped = nxt.strip()
        if not stripped or stripped.startswith("#"):
            j += 1
            continue
        if bad:
            if nxt[0] in " \t":
                j += 1
                continue
            break
        if stripped.startswith("- ") or stripped == "-":
            items.append(unquote(strip_comment(stripped[1:])))
            j += 1
        elif nxt[0] in " \t":
            bad = True
            j += 1
        else:
            break
    return items, bad, j


def item_end(lines: list[str], index: int, text: str) -> int:
    """Where the front matter field at `index` ends when `text` replaces it: a bare `triggers:`
    has its items on the lines below, and they go when the new line holds the whole list."""
    old, new = FM_KEY_RE.match(lines[index]), FM_KEY_RE.match(text)
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), 0)
    if not (old and new and lines[0].rstrip() == "---" and index < end):
        return index + 1
    if strip_comment(old[2] or "") or old[1] != new[1] or not (new[2] or "").startswith("["):
        return index + 1
    items, bad, stop = block_list(lines[:end], index + 1)
    while stop > index + 1 and not lines[stop - 1].lstrip().startswith("-"):
        stop -= 1  # a comment below the list is not one of its items
    return stop if items and not bad else index + 1


def parse_fields(lines: list[str]) -> Fields:
    fields: Fields = {}
    i = 0
    while i < len(lines):
        line = lines[i].rstrip("\r")
        i += 1
        if not line.strip() or line.lstrip().startswith("#") or line[0] in " \t":
            continue
        match = FM_KEY_RE.match(line)
        if not match:
            continue
        key = match.group(1).lower()
        raw = strip_comment(match.group(2) or "")
        if raw in ("|", ">", "|-", ">-", "|+", ">+") or raw[:1] in ("{", "&", "*", "!"):
            while i < len(lines) and (not lines[i].strip() or lines[i][0] in " \t"):
                i += 1
            continue
        if raw == "":
            items, bad, i = block_list(lines, i)
            if items and not bad:
                fields[key] = items
            continue
        links = WIKILINK_RE.findall(raw)
        if links:
            fields[key] = [f"[[{x}]]" for x in links]
        elif raw.startswith("[") and raw.endswith("]"):
            inner = raw[1:-1].strip()
            fields[key] = split_inline(inner)
        else:
            fields[key] = unquote(raw)
    return fields


def field_str(fields: Fields, name: str) -> str:
    value = fields.get(name)
    return value.strip().casefold() if isinstance(value, str) else ""


def field_items(fields: Fields, name: str) -> list[str]:
    value = fields.get(name)
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [p.strip() for p in value.split(",") if p.strip()] if isinstance(value, str) else []


def is_private(fields: Fields) -> bool:
    return field_str(fields, "visibility") == "private"


IGNORED_PRIVACY_KEYS = ("private", "gizli")
IGNORED_PRIVACY_TAGS = ("private", "gizli")
TRUTHY = ("true", "yes", "on", "1", "evet")


def ignored_privacy_key(fields: Fields) -> str | None:
    """The privacy-looking frontmatter key Juno does not read, or None."""
    if is_private(fields):
        return None
    for key in IGNORED_PRIVACY_KEYS:
        if field_str(fields, key) in TRUTHY:
            return f"{key}: {field_str(fields, key)}"
    tags = fields.get("tags")
    for tag in tags if isinstance(tags, list) else [tags or ""]:
        if str(tag).strip().lstrip("#").casefold() in IGNORED_PRIVACY_TAGS:
            return f"tags: {str(tag).strip()}"
    return None


def is_finished(status: str) -> bool:
    """True for a closed ticket or task status, in any case and with or without Turkish marks."""
    return fold.ascii_fold(status, "tr").strip() in FINISHED_STATUSES


def is_archived(fields: Fields) -> bool:
    return field_str(fields, "status") == "archived"


def hidden_reason(relpath: str, text: str, retired: set[str] | None) -> str | None:
    kind = kind_of(relpath)
    if kind in NEVER_INJECTED_KINDS:
        return kind
    if retired and relpath in retired:
        return "retired"
    fields, _ = parse_frontmatter(text)
    if is_archived(fields):
        return "archived"
    if is_private(fields):
        return "private"
    return None


def fence_mask(lines: list[str]) -> list[bool]:
    """True for every fence line and every line inside a fenced code block."""
    mask: list[bool] = []
    inside = False
    for line in lines:
        fence = bool(FENCE_RE.match(line))
        if fence:
            inside = not inside
        mask.append(inside or fence)
    return mask


def search_unfenced(pattern: re.Pattern[str], text: str, pos: int = 0) -> re.Match[str] | None:
    """First match of a multiline `pattern` that does not start inside a fenced code block."""
    lines = text.splitlines(keepends=True)
    mask = fence_mask(lines)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))
    for match in pattern.finditer(text, pos):
        row = bisect_right(starts, match.start()) - 1
        if not (mask[row] if row < len(mask) else False):
            return match
    return None


def section(text: str, name: str) -> str:
    lines = text.split("\n")
    mask = fence_mask(lines)
    want = re.compile(r"##\s+" + re.escape(name) + r"\s*")
    start = next((i for i, x in enumerate(lines) if not mask[i] and want.fullmatch(x)), None)
    if start is None:
        return ""
    end = next(
        (
            i
            for i in range(start + 1, len(lines))
            if not mask[i] and re.match(r"#{1,2}\s", lines[i])
        ),
        len(lines),
    )
    return "\n".join(lines[start + 1 : end]).strip()


@dataclass(frozen=True)
class RuleEntry:
    number: int
    line: str
    date: str | None
    text: str | None
    pid: str | None
    quote: str | None
    pinned: bool = False


def rule_entries(text: str) -> list[RuleEntry]:
    found: list[RuleEntry] = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.startswith("- "):
            continue
        match = RULE_LINE_RE.match(line)
        if match:
            found.append(
                RuleEntry(
                    number,
                    line,
                    match[1],
                    match[2],
                    match[3] or None,
                    match[4] or None,
                    bool(match[5]),
                )
            )
        else:
            found.append(RuleEntry(number, line, None, None, None, None))
    return found


def rule_texts(text: str) -> list[str]:
    return [e.text for e in rule_entries(text) if e.text]


def pinned_rule_texts(text: str) -> list[str]:
    return [e.text for e in rule_entries(text) if e.text and e.pinned]


def set_pinned(line: str, pinned: bool) -> str:
    """The rule line with the pin mark added or removed; other text is unchanged."""
    bare = line.rstrip()
    bare = bare.removesuffix(PIN_MARK)
    return bare + PIN_MARK if pinned else bare


def injected_rules(text: str) -> str:
    return "\n".join("- " + t for t in rule_texts(text))


def card_field(body: str, name: str) -> str | None:
    match = re.search(r"^" + name + r":[ \t]*(.*)$", body, re.MULTILINE)
    return match.group(1).strip() if match else None


def items(value: str | None) -> list[str]:
    return [x.strip() for x in (value or "").split(",") if x.strip() and x.strip() != "-"]


def parse_cards(text: str, relpath: str) -> list[dict[str, object]]:
    heads = list(re.finditer(r"^#{1,2} .*$", text, re.MULTILINE))
    cards: list[dict[str, object]] = []
    for i, head in enumerate(heads):
        line = head.group(0)
        if not line.startswith("## "):
            continue
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        body = text[head.start() : end].strip()
        match = CARD_HEAD_RE.match(line)
        card: dict[str, object] = {
            "path": relpath,
            "head": line,
            "body": body,
            "valid": bool(match),
        }
        if match:
            card.update(
                time=match.group(1),
                key=match.group(2),
                label=match.group(3),
                seg=match.group(4),
                repos=items(card_field(body, "Repos")),
                tickets=items(card_field(body, "Tickets")),
                learned=card_field(body, "Learned"),
                auto=re.search(r"^auto:\s*true\s*$", body, re.MULTILINE) is not None,
            )
        cards.append(card)
    return cards


def card_owned(card: dict[str, object], kind: str, key: str) -> bool:
    """A ticket card whose heading key is the ticket. A card that only lists the key on its
    `Tickets:` line (any key a main-session tool call showed) comes after these in a pack.
    Repo cards keep their order: work in a ticket file on a repo is that repo's work too."""
    return kind != "ticket" or str(card.get("key", "")).upper() == key


def card_mentions(card: dict[str, object], kind: str, key: str) -> bool:
    tickets = card.get("tickets")
    repos = card.get("repos")
    if kind == "ticket":
        listed = [str(t).upper() for t in tickets] if isinstance(tickets, list) else []
        return str(card.get("key", "")).upper() == key or key in listed
    return isinstance(repos, list) and key in repos


def thread_lines(text: str, key: str, budget: int, limit: int) -> str:
    picked: list[str] = []
    for line in text.splitlines():
        match = THREAD_RE.match(line.rstrip())
        if not match or len(picked) >= limit:
            continue
        tags = [t.strip().casefold() for t in match.group(1).split(",")]
        if key.casefold() in tags and sum(len(p) + 1 for p in picked) + len(line) <= budget:
            picked.append(line.rstrip())
    return "\n".join(picked)


def decision_current(text: str) -> str:
    _, body = parse_frontmatter(text)
    return section(body, "Current")
