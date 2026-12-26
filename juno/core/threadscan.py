import re
import time
from collections.abc import Callable

from juno.core import mdscan, sameline, vaultfmt

REF_RE = re.compile(r"(?<![\w/-])(?:([A-Za-z0-9][A-Za-z0-9._-]{0,79})#|PR\s*#?)(\d{1,7})\b")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
SINCE_RE = re.compile(r"· since (\d{4}-\d{2}-\d{2})\s*$")
LIST_RE = re.compile(r"^\[(.*)\]$")
TERMINAL = ("MERGED", "CLOSED")
TASK_REPOS = 3

Lookup = Callable[[str, str], dict[str, str] | None]
Ref = tuple[tuple[list[str], str | None], str]


def thread_lines(text: str) -> list[str]:
    rows = (row.rstrip() for row in mdscan.live_rows(text))
    return [row for row in rows if vaultfmt.THREAD_RE.match(row)]


def parse(line: str) -> tuple[list[str], str, str | None]:
    match = vaultfmt.THREAD_RE.match(line)
    assert match is not None
    tags = [t.strip() for t in match.group(1).split(",") if t.strip()]
    since = SINCE_RE.search(line)
    return tags, match.group(2), since.group(1) if since else None


OLDEST = 3
FULL_SIGNAL = "threads.md is full"
TICKET_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,9}-\d{1,7}\b")
CHECK_RE = re.compile(r"\bAC\s?(\d{1,3})\b")


def same_check(old: str, new: str, tags: list[str] | None = None) -> bool:
    """Both name the same ticket key (in the text, or a ticket-shaped shared `tags`) and the same
    acceptance check (`AC5`): one question about one check, however it is worded (#75). A shared
    ticket alone is not enough: `reword` would replace a different question on that ticket. Nor is
    one check of several: the others would go."""
    keys = {t for t in tags or [] if TICKET_RE.fullmatch(t)}
    tickets = (set(TICKET_RE.findall(old)) | keys) & (set(TICKET_RE.findall(new)) | keys)
    checks = set(CHECK_RE.findall(old))
    return bool(tickets and checks) and checks == set(CHECK_RE.findall(new))


def oldest(lines: list[str], count: int = OLDEST) -> list[str]:
    """The `count` thread lines with the oldest `since` date (undated last), oldest first."""
    dated = [
        (m.group(1) if (m := SINCE_RE.search(x)) else "9999", n, x) for n, x in enumerate(lines)
    ]
    return [x for _, _, x in sorted(dated)[:count]]


def near_index(lines: list[str], tags: list[str], text: str, preset: str = "none") -> int | None:
    """Index of the open thread line sharing a tag whose text says the same (`sameline`), else of
    one that asks about the same ticket's same acceptance check."""
    wanted = {t.casefold() for t in tags}
    check = None
    for index, line in enumerate(lines):
        match = vaultfmt.THREAD_RE.match(line.rstrip())
        shared = [t.strip() for t in match.group(1).split(",")] if match else []
        shared = [t for t in shared if t.casefold() in wanted]
        if not match or not shared:
            continue
        body = SINCE_RE.sub("", match.group(2)).rstrip()
        if sameline.compare(body, text, preset):
            return index
        if check is None and same_check(body, text, shared):
            check = index
    return check


def open_already(line: str, text: str, preset: str = "none") -> bool:
    """Whether the thread line asks all that `text` asks, so a reword would take words away."""
    match = vaultfmt.THREAD_RE.match(line.rstrip())
    body = SINCE_RE.sub("", match.group(2)).rstrip() if match else ""
    return sameline.covers(body, text, preset)


def reword(line: str, text: str) -> str:
    """The same thread line (tags, since) with its text replaced."""
    match = vaultfmt.THREAD_RE.match(line.rstrip())
    assert match is not None
    since = SINCE_RE.search(match.group(2))
    tail = f" · since {since.group(1)}" if since else ""
    return f"- [{match.group(1)}] {text}{tail}"


STALE_DAYS = 7


def stale_lines(lines: list[str], now: float, days: int = STALE_DAYS) -> list[str]:
    """Thread lines whose `since` date is at least `days` days old."""
    out = []
    for line in lines:
        match = SINCE_RE.search(line)
        if match and age_signal(match.group(1), now, days):
            out.append(line)
    return out


def task_repos(raw: str) -> list[str]:
    match = LIST_RE.match(raw)
    names = [n.strip().strip("'\"") for n in (match.group(1) if match else raw).split(",")]
    return [n for n in names if NAME_RE.match(n)][:TASK_REPOS]


def ticket_signals(
    tags: list[str], is_ticket: Callable[[str], bool], status_of: Callable[[str], str]
) -> list[str]:
    found = []
    for tag in tags:
        if is_ticket(tag):
            status = status_of(tag).strip().casefold()
            if vaultfmt.is_finished(status):
                found.append(f"ticket {tag.upper()} is {status}")
    return found


def age_signal(since: str | None, now: float, days: int) -> str | None:
    try:
        start = time.mktime(time.strptime(since, "%Y-%m-%d")) if since else None
    except ValueError:
        start = None
    if not days or start is None or now - start < days * 86400:
        return None
    return f"open for {int((now - start) // 86400)} days (since {since})"


def refs(
    text: str,
    tags: list[str],
    is_ticket: Callable[[str], bool],
    repos_of: Callable[[str], list[str]],
) -> list[Ref]:
    found: list[Ref] = []
    for repo, number in REF_RE.findall(text):
        if repo:
            pair: tuple[list[str], str | None] = ([repo], None)
        else:
            ticket = next((t for t in tags if is_ticket(t)), None)
            repos = repos_of(ticket) if ticket else [t for t in tags if NAME_RE.match(t)][:1]
            pair = (repos, ticket)
        if pair[0] and (pair, number) not in found:
            found.append((pair, number))
    return found


def pr_signals(found: list[Ref], lookup: Lookup) -> list[str]:
    signals: list[str] = []
    for (repos, ticket), number in found:
        hit: tuple[str, str] | None = None
        for repo in repos:
            pr = lookup(repo, number)
            if (
                pr
                and pr.get("state")
                and (ticket is None or ticket.casefold() in pr.get("title", "").casefold())
            ):
                hit = (repo, pr["state"])
                break
        if hit is None or hit[1] not in TERMINAL:
            return []
        signals.append(f"PR {hit[0]}#{number} {hit[1].lower()}")
    return signals
