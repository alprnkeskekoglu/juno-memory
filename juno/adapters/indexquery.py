import sqlite3
from collections.abc import Collection, Sequence
from typing import Any

from juno.adapters import coverage, index
from juno.core import coverage as covercore
from juno.core import fold, glossary, question, trstem, userglossary
from juno.core import search as core

OVERFETCH_MAX = 200
MATCH = "passages MATCH ?"
NOT_STUB = "passages.heading NOT LIKE ?"


def glossary_wording(query: str, preset: str, english: dict[str, list[str]]) -> str:
    """The glossary's English words for a Turkish wording, as one more wording ("" when there
    are none beyond the words already typed). Each Turkish word and its added words go into
    `english` (#93). Asking words are not translated: `neden` would add "why cause reason"."""
    if fold.stem_preset(query, preset) != "tr":
        return ""
    typed = {t.casefold() for t in core.query_tokens(query, preset)}
    terms: list[str] = []
    for word, found in glossary.for_search(question.topic(query, preset), "tr").items():
        added = [t for t in found if t not in typed]
        if added:
            english.setdefault(word, added)
            terms += added
    return " ".join(dict.fromkeys(terms))


def synonym_wording(
    query: str,
    preset: str,
    groups: userglossary.Glossary,
    synonyms: dict[str, list[str]],
    skip: str = "",
) -> str:
    """The user glossary's synonyms for a wording, as one more wording ("" when there are none
    beyond the words typed and the words in `skip`, the glossary wording). Each matched term and
    its added words go into `synonyms` (#105). Search it with `any_term`: one synonym is enough."""
    terms: list[str] = []
    for term, found in userglossary.expand(groups, query, preset, skip.split()).items():
        synonyms.setdefault(term, found)
        terms += found
    return " ".join(dict.fromkeys(terms))


def has_match(conn: sqlite3.Connection, term: str, where: list[str], params: list[Any]) -> bool:
    sql = (
        "SELECT 1 FROM passages JOIN files f ON f.id = passages.rowid / "
        f"{core.STRIDE} WHERE {' AND '.join(where)} LIMIT 1"
    )
    return conn.execute(sql, [f'"{term}"', *params]).fetchone() is not None


def has_term(conn: sqlite3.Connection, term: str, where: list[str], params: list[Any]) -> bool:
    sql = (
        "SELECT 1 FROM passages JOIN files f ON f.id = passages.rowid / "
        f"{core.STRIDE} WHERE {' AND '.join(where)} LIMIT 1"
    )
    return conn.execute(sql, [term, *params]).fetchone() is not None


def asking_only(
    conn: sqlite3.Connection, query: object, where: list[str], params: list[Any], preset: str
) -> set[int]:
    """Offsets of the words of a wording that are not searched: endings after an apostrophe
    (`question.tails`) and words that only ask (`question.runs`), without those that are part of
    a title: beside its topic word an asking word can be the name of a note."""
    if not isinstance(query, str):
        return set()
    out = question.tails(query, preset)
    for run in question.runs(query, preset):
        words = [t.word for t in run.tokens]
        kept: set[int] = set()
        for side in (1, -1):
            beside = run.right if side == 1 else run.left
            if not beside.isalnum():
                continue
            for size in range(1, len(words) + 1):
                part = [*words[-size:], beside] if side == 1 else [beside, *words[:size]]
                if not has_term(conn, f'{coverage.TITLES}"{" ".join(part)}"', where, params):
                    break
                at = range(len(words) - size, len(words)) if side == 1 else range(size)
                kept.update(at)
        out |= {t.start for n, t in enumerate(run.tokens) if n not in kept}
    return out


def close_matches(
    conn: sqlite3.Connection, token: str, where: list[str], params: list[Any], preset: str
) -> list[str]:
    word = core.fold_same_length(token.lower(), preset)
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS temp.vocab USING fts5vocab(main, passages, 'row')"
    )
    terms = [
        r[0]
        for r in conn.execute(
            "SELECT term FROM temp.vocab WHERE length(term) BETWEEN ? AND ?",
            (len(word) - 1, len(word) + 1),
        )
    ]
    return [w for w in core.close_words(word, terms) if has_match(conn, w, where, params)]


def corrections_for(
    conn: sqlite3.Connection, tokens: list[str], where: list[str], params: list[Any], preset: str
) -> dict[str, list[str]]:
    fixes: dict[str, list[str]] = {}
    for tok in dict.fromkeys(tokens):
        if (
            len(tok) >= core.CORRECT_MIN_LEN
            and tok.isalpha()
            and not has_match(conn, tok, where, params)
        ):
            words = close_matches(conn, tok, where, params, preset)
            if words:
                fixes[tok] = words
    return fixes


def stems_for(
    conn: sqlite3.Connection,
    tokens: list[str],
    fixes: dict[str, list[str]],
    where: list[str],
    params: list[Any],
    preset: str,
) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for tok in dict.fromkeys(tokens):
        if tok in fixes or len(tok) < core.STEM_TOKEN_MIN or has_match(conn, tok, where, params):
            continue
        word = core.fold_same_length(tok.lower(), preset)
        hits = [
            w
            for w in trstem.candidates(word, preset)
            if has_term(conn, trstem.stem_term(w), where, params)
        ]
        if hits:
            found[tok] = hits[: core.STEM_MAX]
    return found


def unmatched_terms(
    conn: sqlite3.Connection,
    tokens: list[str],
    groups: dict[str, list[str]],
    hits: list[dict[str, Any]],
    raws: list[str],
    keys_weight: float,
) -> list[str]:
    rowids: list[int] = []
    for item, raw in zip(hits, raws, strict=True):
        row = conn.execute(
            "SELECT passages.rowid FROM files f JOIN passages ON passages.rowid "
            f"BETWEEN f.id * {core.STRIDE} AND f.id * {core.STRIDE} + {core.STRIDE - 1} "
            "WHERE f.relpath = ? AND passages.heading = ? AND passages.raw = ? LIMIT 1",
            (item["relpath"], item["heading"], raw),
        ).fetchone()
        if row:
            rowids.append(row[0])
    marks = ", ".join("?" * len(rowids))
    missing = []
    for tok in dict.fromkeys(tokens):
        match = core.any_of(groups[tok])
        match = match if keys_weight > 0 else f"{coverage.NO_KEYS}({match})"
        found = (
            rowids
            and conn.execute(
                f"SELECT 1 FROM passages WHERE passages MATCH ? AND rowid IN ({marks}) LIMIT 1",
                [match, *rowids],
            ).fetchone()
        )
        if not found:
            missing.append(tok)
    return missing


def day_filters(since: str | None, until: str | None, table: str) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if since:
        clauses.append(f"{table}.day >= ?")
        params.append(since)
    if until:
        clauses.append(f"{table}.day <= ?")
        params.append(until)
    return clauses, params


def ticket_hits(
    conn: sqlite3.Connection,
    wanted: list[str],
    where: list[str],
    params: list[Any],
    preset: str,
    days: tuple[str | None, str | None] = (None, None),
) -> list[dict[str, Any]]:
    dclauses, dparams = day_filters(*days, "p")
    sql = (
        "SELECT f.relpath, p.heading, p.raw, p.day, p.sup FROM files f JOIN passages p "
        f"ON p.rowid = f.id * {core.STRIDE} WHERE f.relpath = ? "
        f"AND {' AND '.join([*where, *dclauses])}"
    )
    out: list[dict[str, Any]] = []
    for rel in wanted:
        row = conn.execute(sql, [rel, *params, *dparams]).fetchone()
        if row:
            meta = (row[3], bool(row[4]))
            found = core.hit(row[0], row[1], row[2], [], core.TICKET_SCORE, preset, meta)
            found["key"] = core.dup_key(*row[:3])
            found["raw"] = row[2]
            out.append(found)
    return out


def filters_for(repo: str | None, ticket: str | None, archive: bool) -> tuple[list[str], list[Any]]:
    filters = ["f.retired = 0", "f.private = 0"]
    params: list[Any] = []
    if not archive:
        filters.append("f.archive = 0")
    if repo:
        filters.append("EXISTS (SELECT 1 FROM file_repos r WHERE r.file_id = f.id AND r.repo = ?)")
        params.append(str(repo).lower())
    if ticket:
        filters.append(
            "EXISTS (SELECT 1 FROM file_tickets t WHERE t.file_id = f.id AND t.ticket = ?)"
        )
        params.append(str(ticket).upper())
    return filters, params


def search(
    db: str,
    query: object,
    repo: str | None = None,
    ticket: str | None = None,
    limit: int = 5,
    corrections: dict[str, list[str]] | None = None,
    spread: bool = False,
    archive: bool = False,
    preset: str = "none",
    ticket_files: bool = True,
    keys_weight: float = core.KEYS_WEIGHT,
    since: str | None = None,
    until: str | None = None,
    stems: dict[str, list[str]] | None = None,
    unmatched: list[str] | None = None,
    any_term: bool = False,
    drop: Collection[str] = (),
    units: Sequence[covercore.Unit] = (),
    kept: dict[str, frozenset[int]] | None = None,
) -> list[dict[str, Any]]:
    """`drop`: folded words left out of the plain words of the query (recall's cue words and
    stopwords); never the words of a dotted name or a URL. `units`: what the user asked about
    (`core/coverage.plan`); the word modes rank by the rare units a passage holds.
    `kept` is shared by the searches of one question (`coverage.Reader`)."""
    wanted = core.query_ticket_files(query) if ticket_files else []
    query = core.clip(query) if isinstance(query, str) else query
    terms = core.query_terms(query, preset)
    if not isinstance(limit, int) or limit <= 0 or not (terms.tokens or wanted):
        return []
    limit = min(limit, 100)
    conn = index.open_readonly(db)
    try:
        filters, fparams = filters_for(repo, ticket, archive)
        dclauses, dparams = day_filters(since, until, "passages")
        where = [MATCH, *filters[:2], NOT_STUB, *filters[2:], *dclauses]
        params: list[Any] = [core.STUB_LIKE, *fparams, *dparams]
        asking = asking_only(conn, query, where, params, preset)
        terms = core.query_terms(query, preset, drop, asking)
        tokens = terms.words
        out = ticket_hits(conn, wanted, filters, fparams, preset, (since, until))
        seen = {h["relpath"] for h in out}
        ticket_keys = [h.pop("key") for h in out]
        raws = [h.pop("raw") for h in out]
        if not terms.tokens or len(out) >= limit:
            out = out[:limit]
            if unmatched is not None and terms.tokens:
                groups = {t: [f'"{t}"'] for t in terms.tokens}
                unmatched += unmatched_terms(conn, terms.tokens, groups, out, raws, keys_weight)
            return out
        sql = (
            "SELECT passages.rowid, f.relpath, passages.heading, passages.raw, "
            f"bm25(passages, {', '.join(map(str, core.bm25_weights(keys_weight)))}) AS s, "
            "passages.day, passages.sup "
            f"FROM passages JOIN files f ON f.id = passages.rowid / {core.STRIDE} "
            f"WHERE {' AND '.join(where)} ORDER BY s LIMIT ?"
        )
        fixes = (
            corrections_for(conn, tokens, where, params, preset) if corrections is not None else {}
        )
        if corrections is not None:
            corrections.update(fixes)
        shown = terms.tokens + [w for ws in fixes.values() for w in ws]
        rows: list[Any] = []
        cap = -(-limit // 2) if spread else limit
        exact = [] if any_term else core.phrase_modes(terms, fixes)
        found_stems: dict[str, list[str]] = {}

        def run(match: str) -> list[Any]:
            query_match = match if keys_weight > 0 else f"{coverage.NO_KEYS}({match})"
            return conn.execute(
                sql, [query_match, *params, min(limit * 10, OVERFETCH_MAX)]
            ).fetchall()

        for match in exact:  # a dotted name or URL host as typed ranks first (#1235)
            rows = rows or run(match)
        if rows:  # its hits lead; the word modes below fill the places left
            cands = core.dedupe([r[1:] for r in rows], seen, ticket_keys)
            out = core.pick(out, cands, limit, cap, shown, preset, raws)
            ticket_keys += [c[3] for c in cands]
        modes = core.match_modes(tokens, fixes) if tokens else []
        if any_term:
            modes = modes[-1:]  # a synonym wording: any one of its words is a match
        room = len(out) < limit and bool(modes)
        rows = run(modes[0]) if room else []
        if not rows and stems is not None and room:
            found_stems = stems_for(conn, tokens, fixes, where, params, preset)
            if found_stems:
                modes = core.match_modes(tokens, fixes, found_stems)
                stems.update(found_stems)
        for match in modes if found_stems else modes[1:]:
            rows = rows or (run(match) if room else [])
        shown = shown + [w for ws in found_stems.values() for w in ws]
        known = covercore.with_found(units, fixes, found_stems)
        rows = coverage.Reader(conn, keys_weight, kept).ranked(known, rows)
        cands = core.dedupe([r[1:] for r in rows], seen, ticket_keys)
        found = core.pick(out, cands, limit, cap, shown, preset, raws)
        flagged = (
            {r[0] for r in conn.execute("SELECT relpath FROM files WHERE archive = 1")}
            if archive
            else set()
        )
        if unmatched is not None:
            groups = {
                t: [f'"{w}"' for w in (t, *fixes.get(t, []))]
                + [trstem.stem_term(w) for w in found_stems.get(t, [])]
                for t in terms.tokens
            }
            unmatched += unmatched_terms(conn, terms.tokens, groups, found, raws, keys_weight)
        for item in found:
            if item["relpath"] in flagged:
                item["archive"] = True
        return found
    finally:
        conn.close()
