import re
from collections.abc import Callable, Iterable
from typing import NamedTuple

REF_RE = re.compile(
    r"https?://(?P<host>[^\s/]+)/(?P<path>\S*?)/(?:-/)?(?:pull|pulls|pull-requests|merge_requests)"
    r"/(?P<url>\d{1,7})\b"
    r"|\b(?:PR|MR|pull request|merge request)\s*[#!]?\s*(?P<word>\d{1,7})\b"
    r"|\b(?:gh|glab)\s+(?:pr|mr)\s+[a-z]+\s+(?P<cmd>\d{1,7})\b"
    r"|(?<![\w/.#-])(?:(?P<owner>[A-Za-z0-9][\w.-]{0,38})/)?"
    r"(?P<repo>[A-Za-z][\w.-]{0,79})#(?P<named>\d{1,7})\b",
    re.I,
)
CLAIM_RE = re.compile(r"\b(merged|landed|shipped|closed)\b", re.I)
UNSAID_RE = re.compile(
    r"(?:\b(?:not|never|no longer|to be|will|once|until|unless|before|if|when|awaiting)"
    "|n[\u2019']t)"
    r"\s+(?:(?:yet|been|be|being|get|gets|got|it|is|was|this|that|the pr|automatically)\s+){0,3}"
    r"(?:merged|landed|shipped|closed)\b"
    r"|\bun-(?:merged|closed)\b"
    r'|"?\b(?:merged|closed)"?\s*[:=]\s*(?:false|null|no)\b',
    re.I,
)
CLAUSE_RE = re.compile(r"[;\n]|[.!?](?=\s|$)")
COMMAND_RE = re.compile(r"^\$ (?P<cmd>.*?)(?P<err> \(error\))?\n  (?P<out>.*)$", re.M)
ACTION_RE = re.compile(r"\b(?:gh|glab)\s+(?:pr|mr)\s+(merge|close)\b", re.I)
FORGE_RE = re.compile(r"\b(?:gh|glab)\s+(?:pr|mr)\b", re.I)
QUEUED_RE = re.compile(r"\bmerge queue\b|\bwill be (?:automatically )?merged\b", re.I)
REPORT_RE = re.compile(
    r'"state"\s*:\s*"(merged|closed)"|\bstate:\s*(merged|closed)\b|"(merged)"\s*:\s*true\b'
    r"|\b(merged|closed) pull request\b|\balready (merged|closed)\b",
    re.I,
)
BOUNDARIES = "Commits, pushes and PRs:\n"
LIVE = {"MERGED": {"merged"}, "CLOSED": {"closed"}, "OPEN": set()}

Lookup = Callable[[str, str, str], str | None]


class Ref(NamedTuple):
    number: str
    owner: str
    repo: str


def refs(text: str) -> list[Ref]:
    """The PR references in `text`: a PR URL (owner and repo kept for a github.com one),
    `PR #N` / `pull request #N`, `[owner/]repo#N`, or a `gh pr <verb> N` command."""
    found: list[Ref] = []
    for m in REF_RE.finditer(text):
        owner = repo = ""
        if m["url"]:
            parts = m["path"].split("/")
            if m["host"].casefold() == "github.com" and len(parts) == 2:
                owner, repo = parts
        elif m["named"]:
            owner, repo = m["owner"] or "", m["repo"]
        number = str(int(m["url"] or m["word"] or m["cmd"] or m["named"]))
        if Ref(number, owner, repo) not in found:
            found.append(Ref(number, owner, repo))
    return found


def kinds(text: str) -> set[str]:
    """The states `text` says a PR reached ("merged": merged, landed or shipped; "closed"),
    leaving out denials, futures and conditions ("not merged yet", "to be merged", "once
    merged", `"merged": false`)."""
    said = CLAIM_RE.findall(UNSAID_RE.sub(" ", text))
    return {"closed" if word.casefold() == "closed" else "merged" for word in said}


def claims(text: str) -> dict[str, tuple[set[str], list[Ref]]]:
    """The states a ticket row claims, per PR number, with the references naming it. A claim
    belongs to the PRs of its own clause, else to those of the clause before it, else to every
    PR of the row: "PR #41 merged; PR #42 opened" claims only #41."""
    every = refs(text)
    found: dict[str, tuple[set[str], list[Ref]]] = {}
    carried: list[Ref] = []
    for clause in CLAUSE_RE.split(text):
        own = refs(clause)
        said = kinds(clause)
        for ref in (own or carried or every) if said else []:
            states, named = found.setdefault(ref.number, (set(), []))
            states.update(said)
            named.append(ref)
        carried = own or carried
    return found


def reported(output: str) -> set[str]:
    """The PR states a command output reports in a forge's own words: `"state":"MERGED"`,
    `state: CLOSED`, `"merged": true`, "Merged pull request", "already merged". Free text
    ("Merged the config loaders", "shipped to staging") reports nothing."""
    found = {next(g for g in m.groups() if g).casefold() for m in REPORT_RE.finditer(output)}
    return {"merged"} if "merged" in found else found


def events(digest: str) -> dict[str, set[str]]:
    """The merge and close events the digest shows, per PR number. Only commands count: a
    merge or close command that did not fail and did not only queue the merge (`--auto`, a
    merge queue), or a command whose output reports the state (`reported`). A `gh pr`
    command with no PR number stands for the digest's only PR. What the assistant or the
    user wrote ("passed", "not merged yet") is not an event."""
    numbers = {ref.number for ref in refs(digest)}
    lone = list(numbers) if len(numbers) == 1 else []
    shown: dict[str, set[str]] = {}
    failed: set[str] = set()

    def add(text: str, states: set[str]) -> None:
        named = [ref.number for ref in refs(text)]
        for number in named or (lone if FORGE_RE.search(text) else []):
            shown.setdefault(number, set()).update(states)

    def action(command: str) -> set[str] | None:
        verb = ACTION_RE.search(command)
        if verb is None:
            return None
        if "--auto" in command:
            return set()
        return {"merged" if verb[1].casefold() == "merge" else "closed"}

    for m in COMMAND_RE.finditer(digest):
        if m["err"]:
            failed.add(m["cmd"])
            continue
        states = action(m["cmd"])
        if states is None:
            states = reported(m["out"])
        elif QUEUED_RE.search(m["out"]):
            states = set()
        if states:
            add(m["cmd"] if refs(m["cmd"]) else m["cmd"] + " " + m["out"], states)
    start = digest.find(BOUNDARIES)
    section = digest[start + len(BOUNDARIES) :].split("\n\n")[0] if start >= 0 else ""
    for row in section.splitlines():
        command = row[2:]
        states = action(command)
        if states and command not in failed:
            add(command, states)
    return shown


def place(refs_of: Iterable[Ref]) -> tuple[str, str] | None:
    """The one (owner, repo) the references give a PR, owner "" when only the repo is named;
    None when none or several."""
    named = list(refs_of)
    full = {(r.owner, r.repo) for r in named if r.owner and r.repo}
    if full:
        return full.pop() if len(full) == 1 else None
    bare = {r.repo for r in named if r.repo}
    return ("", bare.pop()) if len(bare) == 1 else None


def unshown(text: str, digest: str, live: Lookup | None = None) -> list[str]:
    """The PR numbers whose merged or closed state the row `text` claims without support: the
    live state from `live(owner, repo, number)` when it gives one (an OPEN PR is never merged,
    whatever the digest says), else a merge or close event in the digest (`events`). A merged
    PR supports "closed"; a PR closed unmerged does not support "merged"."""
    claimed = claims(text)
    if not claimed:
        return []
    shown = events(digest)
    known = refs(digest)
    missing: list[str] = []
    for number, (said, named) in claimed.items():
        state = None
        if live is not None:
            where = place(named + [r for r in known if r.number == number])
            state = live(where[0], where[1], number) if where else None
        have = LIVE.get(state, set()) if state else shown.get(number, set())
        if not ("merged" in have or (said == {"closed"} and "closed" in have)):
            missing.append(number)
    return missing
