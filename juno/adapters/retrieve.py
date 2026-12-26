"""What `juno search` answers with: every typed wording, its glossary and synonym wordings, merged.
`juno selftest` asks through the same function, so the two can never drift apart (#122)."""

from collections.abc import Sequence
from typing import Any, NamedTuple

from juno import config
from juno.adapters import coverage, glossaryio, indexquery
from juno.core import coverage as plan
from juno.core import fold, question
from juno.core import search as core


class Answer(NamedTuple):
    hits: list[dict[str, Any]]
    corrections: dict[str, list[str]]  # typed word: near words searched with it
    stems: dict[str, list[str]]  # typed word: Turkish stems searched for it
    english: dict[str, list[str]]  # typed word: glossary words added
    synonyms: dict[str, list[str]]  # typed term: user glossary words added
    unmatched: list[str]  # with one wording: its words that no result holds
    empty: list[str]  # typed wordings that found nothing themselves
    weak: list[dict[str, Any]]  # held back: they hold too few of the words (coverage.answers)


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
    out = Answer([], {}, {}, {}, {}, [], [], [])
    unmatched: list[str] = []
    per_query: list[list[dict[str, Any]]] = []
    asked: list[plan.Unit] = []
    kept: dict[str, frozenset[int]] = {}
    weak: list[list[dict[str, Any]]] = []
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
        "kept": kept,
    }
    groups = glossaryio.load(cfg)
    for query in queries:
        english: dict[str, list[str]] = {}
        synonyms: dict[str, list[str]] = {}
        text = core.clip(query)
        extra = indexquery.glossary_wording(text, preset, english)
        more = indexquery.synonym_wording(text, preset, groups, synonyms, extra)
        units = plan.plan(text, preset, english, synonyms)
        # BM25 ranks an English wording well. It cannot compare the hits of a word with those of
        # its translation, and of a Turkish question it finds stray words in English notes: there,
        # for keywords that may be Turkish (`Security Task teknik`), and where a key or path must
        # win, the units decide the order.
        english_only = question.known(text, preset) and not question.is_turkish(text, preset)
        turkish = fold.turkish(preset) and not english_only
        by_units = extra or more or turkish or any(u.fixed for u in units)
        ranked = units if by_units else ()
        found = indexquery.search(
            db,
            query,
            corrections=out.corrections,
            stems=out.stems,
            unmatched=unmatched if len(queries) == 1 else [],
            units=ranked,
            **common,
        )
        wordings = [found]
        if extra and extra not in queries:
            wordings.append(indexquery.search(db, extra, units=units, **common))
        if more and more not in queries:
            wordings.append(indexquery.search(db, more, any_term=True, units=units, **common))
        for shown, added in ((out.english, english), (out.synonyms, synonyms)):
            for word, words in added.items():
                shown.setdefault(word, words)
        units = plan.with_found(units, out.corrections, out.stems)
        shared = [h for hits in wordings for h in hits]
        with coverage.reading(db, common["keys_weight"], kept) as reader:
            if shared and not reader.answers(units, shared, text, preset):
                weak += wordings
                wordings = []
        if not found or not wordings:
            out.empty.append(query)
        per_query += wordings
        asked += units if ranked else ()
    if out.english:
        translated = tuple(
            core.fold_text(w, preset).casefold() for k in out.english for w in k.split()
        )
        unmatched = [t for t in unmatched if not t.casefold().startswith(translated)]
    if out.synonyms:
        covered = {t.casefold() for k in out.synonyms for t in core.query_tokens(k, preset)}
        unmatched = [t for t in unmatched if t.casefold() not in covered]
    hits = core.merge(per_query, limit)
    if len(queries) == 1:
        with coverage.reading(db, common["keys_weight"], kept) as reader:
            hits = reader.ranked_hits(asked, hits)
    listed = {(h["relpath"], h["heading"]) for h in hits}
    held = [h for h in core.merge(weak, limit) if (h["relpath"], h["heading"]) not in listed]
    return out._replace(hits=hits, unmatched=unmatched, weak=held)
