"""The judge's part of the weekly report and of doctor (#125), as text."""

from collections.abc import Mapping, Sequence
from typing import Any

from juno.core import judge

SHOWN = 5
MIN_JUDGED = 5  # a used share over fewer answers says little
Row = Mapping[str, Any]


def used_share(entry: Row) -> float | None:
    total = judge.judged(entry)
    return int(entry.get(judge.USED) or 0) / total if total else None


def rows(
    fires: Mapping[str, int], state: Mapping[str, Row], items: Mapping[str, judge.Item]
) -> list[dict[str, Any]]:
    """One row per judged-kind item that fired in the week or has counters, noisiest first."""
    found = []
    for name in sorted({*fires, *state} & set(items)):
        entry = state.get(name) or {}
        entry = entry if entry.get("sha") == items[name].sha else {}
        found.append(
            {
                "name": name,
                "rel": items[name].rel,
                "text": items[name].text[:80],
                "fires": fires.get(name, 0),
                "judged": judge.judged(entry),
                "used": int(entry.get(judge.USED) or 0),
                "share": used_share(entry),
            }
        )
    return sorted(found, key=lambda r: (-r["fires"], r["name"]))


def item_line(row: Row) -> str:
    said = "not judged yet" if not row["judged"] else f"used in {row['used']} of {row['judged']}"
    return f"{row['fires']} injections, {said}: {row['rel']} · {row['text']}"


def share_line(runs: Sequence[Row]) -> str:
    """What the judge added to the card prompts, over the runs that asked it."""
    shares = [
        100 * r["judgements"]["chars"] / r["prompt_chars"]
        for r in runs
        if isinstance(r.get("judgements"), dict) and r.get("prompt_chars")
    ]
    if not shares:
        return "judge share of the card prompt: no data"
    return (
        f"judge share of the card prompt: {sum(shares) / len(shares):.1f}% on average, "
        f"{max(shares):.1f}% at most, over {len(shares)} runs"
    )


def lines(view: Row | None) -> list[str]:
    if not view:
        return ["- no data"]
    found = view["rows"]
    low = sorted(
        (r for r in found if r["judged"] >= MIN_JUDGED), key=lambda r: (r["share"], -r["fires"])
    )
    out = ["- most injections:"]
    out += [f"  - {item_line(r)}" for r in found[:SHOWN] if r["fires"]] or ["  - none"]
    out.append(f"- lowest used share (at least {MIN_JUDGED} judgements):")
    out += [f"  - {item_line(r)}" for r in low[:SHOWN]] or ["  - none"]
    out += [f"- {text}" for text in state_lines(view)]
    return [*out, f"- {share_line(view['runs'])}"]


def contradicted_line(row: Row) -> str:
    if row["fixer"]:
        return f"contradicted in a session, first on the stale fixer's list: {row['rel']}"
    ref = f"{row['rel']}:{row['line'] or '<line>'}"
    text = (
        "contradicted in a session, and the stale fixer has no code to check it against: "
        f"{ref} · {row['text']}; if it is wrong, correct it with `juno fix {ref}`"
    )
    if not row["id"]:
        return text
    return text + f"; if it is right, `juno evidence {row['id']} --confirm --evidence E` settles it"


def state_lines(view: Row) -> list[str]:
    """What is muted, what would be, and what only a person can narrow or correct."""
    out = [
        f"muted ({r['reason'].replace('_', ' ')}; {judge.counts(r)}): {r['rel']} · {r['text']}; "
        f"`juno undo --run {r['run']}` restores it"
        for r in view["muted"]
    ]
    out += [
        f"would be muted ({r['reason'].replace('_', ' ')}; {judge.counts(r)}): "
        f"{r['rel']} · {r['text']}"
        for r in view["due"]
    ]
    out += [
        f"rule topic shown in the wrong places ({judge.counts(r)}), never muted: {r['rel']}; "
        f"proposed: {r['proposal']}"
        for r in view["topics"]
    ]
    out += [contradicted_line(r) for r in view["contradicted"]]
    return [*out, view["precision"]]
