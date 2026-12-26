"""What `juno search` answers with: every typed wording, its glossary and synonym wordings, merged.
`juno selftest` asks through the same function, so the two can never drift apart (#122)."""

from collections.abc import Sequence
from typing import Any, NamedTuple

from juno import config
from juno.adapters import glossaryio, indexquery
from juno.core import search as core


class Answer(NamedTuple):
    hits: list[dict[str, Any]]
    corrections: dict[str, list[str]]  # typed word: near words searched with it
    stems: dict[str, list[str]]  # typed word: Turkish stems searched for it
    english: dict[str, list[str]]  # typed word: glossary words added
    synonyms: dict[str, list[str]]  # typed term: user glossary words added
    unmatched: list[str]  # with one wording: its words that no result holds
    empty: list[str]  # typed wordings that found nothing themselves


def ask(
    cfg: config.Config,
    db: str,
    queries: Sequence[str],
    limit: int,
    *,
    repo: str | None = None,
    ticket: str | None = None,
    archive: bool = False,
    since: str | None = None,
    until: str | None = None,
) -> Answer:
    out = Answer([], {}, {}, {}, {}, [], [])
    unmatched: list[str] = []
    per_query: list[list[dict[str, Any]]] = []
    preset = cfg.get_str("language", "preset")
    common: dict[str, Any] = {
        "repo": repo,
        "ticket": ticket,
        "limit": limit,
        "spread": True,
        "archive": archive,
        "preset": preset,
        "ticket_files": bool(cfg.get_list("jira", "prefixes")),
        "keys_weight": cfg.get_float("keys", "weight"),
        "since": since,
        "until": until,
    }
    groups = glossaryio.load(cfg)
    for query in queries:
        found = indexquery.search(
            db,
            query,
            corrections=out.corrections,
            stems=out.stems,
            unmatched=unmatched if len(queries) == 1 else [],
            **common,
        )
        per_query.append(found)
        if not found:
            out.empty.append(query)
        extra = indexquery.glossary_wording(query, preset, out.english)
        if extra and extra not in queries:
            per_query.append(indexquery.search(db, extra, **common))
        more = indexquery.synonym_wording(query, preset, groups, out.synonyms, extra)
        if more and more not in queries:
            per_query.append(indexquery.search(db, more, any_term=True, **common))
    if out.english:
        translated = tuple(
            core.fold_text(w, preset).casefold() for k in out.english for w in k.split()
        )
        unmatched = [t for t in unmatched if not t.casefold().startswith(translated)]
    if out.synonyms:
        covered = {t.casefold() for k in out.synonyms for t in core.query_tokens(k, preset)}
        unmatched = [t for t in unmatched if t.casefold() not in covered]
    return out._replace(hits=core.merge(per_query, limit), unmatched=unmatched)
