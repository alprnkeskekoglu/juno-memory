"""Doctor check: rules of one file that say the same thing in other words (#86).

`rule add` refuses a near duplicate since #86, but copies added before stay: they cost room in
every session they load in and drift apart (one pinned, one not), so it is unclear which one is
in force. Each pair is listed once, compared only within its own file; the check only lists:
removing a rule takes the user's own words.
"""

from collections.abc import Collection, Mapping

from juno.core import dupcand, ruledup
from juno.core.vaultfmt import rule_entries, rule_scope

Check = tuple[str, str, str]
SHOWN = 5


def duplicate_checks(
    files: Mapping[str, str],
    preset: str,
    stopwords: Collection[str],
    acks: str = "",
) -> list[Check]:
    """`acks`: the record of pairs said to be different (`juno rule add --distinct`)."""
    found: list[str] = []
    for name, text in sorted(files.items(), key=lambda kv: (kv[0] != "global.md", kv[0])):
        scope = rule_scope(f"rules/{name}") or name
        said = [entry.text or "" for entry in rule_entries(text)]
        acked = dupcand.parse_acks(acks, f"rules/{name}")
        found += [
            f"{scope} {i} ~ {j}"
            for i, j in ruledup.pairs(text, preset, stopwords)
            if dupcand.pair_key(said[i - 1], said[j - 1]) not in acked
        ]
    if not found:
        return []
    more = f", and {len(found) - SHOWN} more" if len(found) > SHOWN else ""
    plural = "s" if len(found) > 1 else ""
    return [
        (
            "WARN",
            "rules duplicates",
            f"{len(found)} pair{plural} of rules say the same in other words (scope, rule "
            f"numbers): {', '.join(found[:SHOWN])}{more}; when you say so in your own words, keep "
            'one: `juno rule remove --scope <scope> --quote "<your words>" <N>` drops a copy',
        )
    ]
