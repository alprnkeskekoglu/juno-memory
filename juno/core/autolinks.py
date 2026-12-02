"""Reasoned links the engine adds on its own: only to files that exist, never a duplicate."""

from collections.abc import Callable, Iterable

from juno.core import cardfmt, linkline, links

PROFILE_REASON = "repo profile"
TICKET_REASON = "ticket file"
SOURCE_REASON = "source handoff"

Entry = tuple[str, str]


def wanted(
    repos: Iterable[str],
    tickets: Iterable[str],
    handoffs: Iterable[str],
    exists: Callable[[str], bool],
) -> list[Entry]:
    """The (target, reason) pairs for the repo profiles, tickets and handoffs that exist."""
    rows = [(f"projects/{r}", PROFILE_REASON) for r in repos]
    rows += [(f"tasks/{t}", TICKET_REASON) for t in tickets]
    rows += [(h.removesuffix(".md"), SOURCE_REASON) for h in handoffs if h.startswith("handoffs/")]
    clean = {t: why for t, why in rows if not any(x in t for x in linkline.BAD_TARGET)}
    return [(t, why) for t, why in clean.items() if exists(t + ".md")]


def same(have: str, want: str) -> bool:
    have, want = links.key_of(have).removesuffix(".md"), links.key_of(want)
    return have == want or want.endswith("/" + have)


def missing(entries: list[str], add: list[Entry]) -> list[str]:
    have = []
    for entry in entries:
        found = linkline.ENTRY_RE.match(entry)
        if found:
            have.append(links.link_target(found.group(1)))
    return [f"[[{t}]] ({why})" for t, why in add if not any(same(h, t) for h in have)]


def merge_file(text: str, add: list[Entry]) -> str:
    """The text with the links on its final Links line (made if missing); a line in another
    form is left alone."""
    body, tail = linkline.detach(text)
    entries = linkline.entries_of(tail[1]) if tail else []
    if entries is None or not add:
        return text
    new = missing(entries, add)
    if not new:
        return text
    return linkline.attach(body, (tail[0] if tail else 1, "Links: " + ", ".join(entries + new)))


def merge_card(card: str, add: list[Entry]) -> str:
    """The card with the links on its Links line (made before Decision or Learned if missing);
    unchanged when that line is in another form or the card would pass its size limits."""
    lines = card.rstrip("\n").split("\n")
    at = next((i for i, row in enumerate(lines) if row.startswith("Links:")), None)
    entries = [] if at is None else linkline.entries_of(lines[at])
    if entries is None or not add:
        return card
    new = missing(entries, add)
    if not new:
        return card
    row = "Links: " + ", ".join(entries + new)
    if at is not None:
        lines[at] = row
    else:
        end = next(
            (i for i, r in enumerate(lines) if r.startswith(("**Decision:**", "Learned:"))),
            len(lines),
        )
        lines.insert(end, row)
    out = "\n".join(lines) + "\n"
    if len(out) > cardfmt.CARD_MAX_CHARS or len(lines) > cardfmt.CARD_MAX_LINES:
        return card
    return out
