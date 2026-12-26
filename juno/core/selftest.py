"""Pure parts of `juno selftest`: question rows, path syntax and scoring of one search answer.

A question has one or more expected vault files (`expect`: a path, or a list of paths when several
notes are right) and optionally an expected phrase (`sentence`). A control has no `expect`: it
passes when the search returns no result at all. `compare` sets a run against the last one."""

import hashlib
import json
import posixpath
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from juno.core import eval as evalcore

MAX_QUESTION = 500
MAX_SENTENCE = 500
MAX_QUESTIONS = 200
DEFAULT_LIMIT = 5
SCORING = 1  # raise it when ranks or hits are counted differently: older results do not compare

Row = dict[str, Any]


class Invalid(ValueError):
    pass


def check_text(value: str | None, label: str, cap: int) -> str:
    text = " ".join((value or "").split())
    if not text:
        raise Invalid(f"{label} is empty")
    if len(text) > cap:
        raise Invalid(f"{label} is over {cap} characters")
    return text


def expect_syntax(raw: str, vault: str) -> str:
    """The vault-relative POSIX path of `raw`, or Invalid. Absolute paths must lie in the vault."""
    path = raw.strip()
    if not path or "\0" in path or "\\" in path:
        raise Invalid("--expect is empty or has an invalid character")
    if path.startswith("/"):
        root = posixpath.normpath(vault).rstrip("/") + "/"
        if not posixpath.normpath(path).startswith(root) or ".." in path.split("/"):
            raise Invalid("--expect is an absolute path outside the vault")
        path = posixpath.normpath(path)[len(root) :]
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise Invalid("--expect must be a plain vault-relative path (no '..', '.' or '//')")
    if not path.endswith(".md"):
        raise Invalid("--expect must be a Markdown file (.md)")
    return path


def new_row(qid: str, question: str, expect: Sequence[str], sentence: str | None, when: str) -> Row:
    """One saved question. `expect` is stored as a string for one file, as a list for several and
    as null for a control (no file)."""
    paths = list(dict.fromkeys(expect))
    return {
        "id": qid,
        "question": question,
        "expect": paths if len(paths) > 1 else next(iter(paths), None),
        "sentence": sentence,
        "control": not paths,
        "added": when,
    }


def expected(row: Mapping[str, Any]) -> list[str]:
    """The expected files of a saved question, stored as one path or as a list of paths."""
    value = row.get("expect")
    paths = value if isinstance(value, list) else [value]
    return [p for p in paths if isinstance(p, str)]


def squash(text: str) -> str:
    return " ".join(text.casefold().split())


def cut_by_budget(snippets: Sequence[str], budget: int | None) -> list[str]:
    """The snippets in rank order, one newline between them, cut at `budget` characters."""
    if budget is None:
        return list(snippets)
    left = max(budget, 0)
    out: list[str] = []
    for snip in snippets:
        out.append(snip[:left])
        left = max(left - len(snip) - 1, 0)
    return out


def score(
    row: Mapping[str, Any],
    hits: Sequence[Mapping[str, Any]],
    *,
    limit: int,
    budget: int | None,
    gone: Collection[str] = (),
    weak: Collection[str] = (),
) -> Row:
    """One question against the ordered hits `juno search --limit <limit>` returned. The search
    may return more rows than `limit` (merged wordings): `rank` is the real place of the best
    placed expected file, `hitk` counts places 1 to `limit` only. `gone` names expected files that
    are no longer in the vault; with none left the question is `invalid`, neither hit nor miss.
    `weak` names the files the search held back as weak matches: a miss among them says so."""
    out: Row = {
        "id": row["id"],
        "question": row["question"],
        "expect": row["expect"],
        "control": bool(row["control"]),
        "returned": len(hits),
        "rank": None,
        "hit1": False,
        "hitk": False,
        "sentence": None,
        "passed": None,
        "invalid": False,
        "gone": [],
    }
    if row["control"]:
        out["passed"] = not hits
        return out
    paths = expected(row)
    out["gone"] = [p for p in paths if p in gone]
    left = {p for p in paths if p not in gone}
    if not left:
        out["invalid"] = True
        return out
    rank = next((n for n, h in enumerate(hits, 1) if h["relpath"] in left), None)
    if rank is not None:
        out.update(rank=rank, hit1=rank == 1, hitk=rank <= limit)
    elif not left.isdisjoint(weak):
        out["weak"] = True
    if row.get("sentence"):
        out["sentence"] = sentence_state(row["sentence"], left, hits, budget)
    return out


def sentence_state(
    sentence: str,
    files: Collection[str],
    hits: Sequence[Mapping[str, Any]],
    budget: int | None,
) -> str:
    """`found` (in the budgeted text), `cut_by_budget` (in the full text, not in the budgeted
    one), `absent` (in no returned snippet of the expected files, or none was found)."""
    need = squash(sentence)
    snippets = [h["snippet"] for h in hits]
    full = cut_by_budget(snippets, None)
    cut = cut_by_budget(snippets, budget)

    def present(texts: Sequence[str]) -> bool:
        return any(
            h["relpath"] in files and need in squash(t) for h, t in zip(hits, texts, strict=True)
        )

    if present(cut):
        return "found"
    return "cut_by_budget" if present(full) else "absent"


def summarize(results: Sequence[Mapping[str, Any]]) -> Row:
    asked = [r for r in results if not r["control"] and not r["invalid"]]
    controls = [r for r in results if r["control"]]
    sentences = [r["sentence"] for r in asked if r["sentence"]]
    hitk = sum(1 for r in asked if r["hitk"])
    n = len(asked)
    return {
        "questions": n,
        "hit_at_1": sum(1 for r in asked if r["hit1"]),
        "hit_at_k": hitk,
        "hit_at_1_rate": sum(1 for r in asked if r["hit1"]) / n if n else None,
        "hit_at_k_rate": hitk / n if n else None,
        "wilson_lower_hit_at_k": evalcore.wilson_lower(hitk, n) if n else None,
        "missed": n - hitk,
        "invalid": sum(1 for r in results if r["invalid"]),
        "sentences": len(sentences),
        "sentence_found": sentences.count("found"),
        "sentence_cut_by_budget": sentences.count("cut_by_budget"),
        "sentence_absent": sentences.count("absent"),
        "controls": len(controls),
        "controls_passed": sum(1 for r in controls if r["passed"]),
    }


def fingerprint(row: Mapping[str, Any]) -> str:
    """Changes when the question or its set of expected files does. Stored instead of the text."""
    basis = [row["question"], sorted(set(expected(row)))]
    return hashlib.sha256(json.dumps(basis).encode()).hexdigest()[:16]


def last_run(
    results: Sequence[Mapping[str, Any]], prints: Mapping[str, str], limit: int, when: str
) -> Row:
    """What a run leaves behind for the next one. `prints`: question id to `fingerprint`."""
    return {
        "scoring": SCORING,
        "limit": limit,
        "at": when,
        "results": {
            r["id"]: {
                "print": prints[r["id"]],
                "rank": r["rank"],
                "good": good(r),
                "invalid": r["invalid"],
            }
            for r in results
        },
    }


def good(result: Mapping[str, Any]) -> bool:
    return bool(result["passed"] if result["control"] else result["hitk"])


def whole_reason(last: Mapping[str, Any] | None, limit: int) -> str | None:
    """Why no question can be compared with the stored last run; None when they can."""
    if last is None:
        return "first run with a stored result"
    if not isinstance(last.get("results"), dict):
        return "the stored last run is not readable"
    if last.get("scoring") != SCORING:
        return "the stored last run counted differently"
    if last.get("limit") != limit:
        return f"the last run used --limit {last.get('limit')}"
    return None


def usable(old: object) -> bool:
    return (
        isinstance(old, dict)
        and isinstance(old.get("good"), bool)
        and (old.get("rank") is None or type(old["rank"]) is int)
    )


def one_reason(result: Mapping[str, Any], old: Any, mark: str) -> str | None:
    if result["invalid"]:
        return "invalid"
    if old is None:
        return "new"
    if not usable(old):
        return "not readable in the last run"
    if old.get("print") != mark:
        return "edited"
    return "invalid in the last run" if old.get("invalid") else None


def compare(
    results: Sequence[Mapping[str, Any]],
    prints: Mapping[str, str],
    limit: int,
    last: Mapping[str, Any] | None,
) -> Row:
    """The questions within rank K (controls: passed) in the last run and not in this one, with
    both ranks, and why a question or the whole run was not compared. Removed questions are
    ignored."""
    out: Row = {
        "at": last.get("at") if last else None,
        "limit": last.get("limit") if last else None,
        "reason": whole_reason(last, limit),
        "compared": 0,
        "not_compared": [],
        "regressed": [],
    }
    if last is None or out["reason"]:
        return out
    for res in results:
        old = last["results"].get(res["id"])
        why = one_reason(res, old, prints[res["id"]])
        if why:
            out["not_compared"].append({"id": res["id"], "why": why})
            continue
        out["compared"] += 1
        if old["good"] and not good(res):
            out["regressed"].append(
                {
                    "id": res["id"],
                    "question": res["question"],
                    "control": res["control"],
                    "rank_before": old["rank"],
                    "rank_after": res["rank"],
                }
            )
    return out
