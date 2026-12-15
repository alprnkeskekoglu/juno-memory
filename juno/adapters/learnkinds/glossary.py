"""The `glossary` kind: synonym groups Juno adds to the user's `glossary.md` at session end, from
search retries of the segment and from the card-run model (`core/glossarylearn.py`). Written
like `juno glossary add` (merged into a line that shares a term), one write per group under the
card run's id, so `juno undo --run <id>` takes them back. `[glossary] learn = false` turns it
off."""

from typing import Any

from juno import config
from juno.adapters import cardwrite, gate, glossaryio, index, privacyack, store, writelog
from juno.adapters.learnkinds.base import Ctx, Placed, commit, status_of
from juno.core import glossarylearn, privacy, topics, userglossary
from juno.core.digest import clip
from juno.core.errors import CAP, LENGTH, Refused
from juno.core.textchecks import as_list

KEY = "glossary"
SHAPE = list
LOCKED = True
STATE_RANK = 7
STATE_CHARS = 800
VAULT_CHARS = 32 * 1024 * 1024
FILE_CHARS = 256 * 1024


def enabled(cfg: config.Config) -> bool:
    return cfg.get_bool("glossary", "learn")


def instructions(ctx: Ctx) -> list[str]:
    if not enabled(ctx.cfg):
        return []
    return [
        f'- "glossary": at most {glossarylearn.PER_RUN} {{"terms": [...]}}: synonym groups for '
        "search, only where the user's typed prompts name a thing with one word while the vault "
        "notes, files or search results of this segment name the same thing with another (the "
        f'user\'s word first, e.g. ["login", "auth"]). 2-{glossarylearn.MAX_TERMS} terms of '
        "2-40 chars, each a word or short phrase someone would search for. Not generic words, "
        "names of people, ids or secrets; skip groups the vault state already has."
    ]


def state(ctx: Ctx) -> str:
    if not enabled(ctx.cfg):
        return ""
    rows = [line.raw.strip() for line in glossaryio.load(ctx.cfg).group_lines()]
    return "Glossary groups:\n" + clip("\n".join(rows), STATE_CHARS) if rows else ""


def generic_words(cfg: config.Config, preset: str) -> frozenset[str]:
    words = [*topics.GENERIC_TRIGGERS, *cfg.get_list("triggers", "stoplist")]
    words += cfg.language_list("stopwords")
    return frozenset(userglossary.key_of(w, preset) for w in words) - {""}


class VaultText:
    """The folded words of the vault's indexable files, read once on first use: the files this
    run wrote (the card, knowledge) are left out, so a term the card copied from a prompt does
    not count as the vault's own word."""

    def __init__(self, cfg: config.Config, preset: str, skip: set[str]) -> None:
        self.cfg, self.preset, self.skip = cfg, preset, skip
        self.text: str | None = None

    def load(self) -> str:
        parts: list[str] = []
        size = 0
        for rel, path, _, _ in index.walk(self.cfg.vault):
            if rel in self.skip:
                continue
            body = store.read_text(path)[:FILE_CHARS]
            parts.append(userglossary.key_of(body, self.preset))
            size += len(parts[-1])
            if size > VAULT_CHARS:
                break
        return " " + " \n ".join(parts) + " "

    def __call__(self, key: str) -> bool:
        if self.text is None:
            self.text = self.load()
        return glossarylearn.holds(self.text, key)


def file_holds(cfg: config.Config, rel: str, preset: str) -> str | None:
    path = cardwrite.safe_path(cfg, *rel.split("/"))
    if path is None or rel == userglossary.REL:
        return None
    return glossarylearn.padded(store.read_text(path)[:FILE_CHARS], preset)


def retry_groups(ctx: Ctx, preset: str, generic: frozenset[str]) -> list[list[str]]:
    """Signal 1: a search retry whose hit file holds the second word and not the first."""
    out: list[list[str]] = []
    for pair in glossarylearn.retry_pairs(ctx.searches, preset, generic):
        first, second = (userglossary.key_of(w, preset) for w in (pair.first, pair.second))
        for rel in pair.files:
            text = file_holds(ctx.cfg, rel, preset)
            if text and glossarylearn.holds(text, second) and not glossarylearn.holds(text, first):
                out.append([pair.first, pair.second])
                break
    return out


def run_files(ctx: Ctx) -> set[str]:
    rels = set(ctx.card_files)
    for rec in writelog.read(ctx.cfg):
        if ctx.run and rec.get("run") == ctx.run and isinstance(rec.get("file"), str):
            rels.add(str(rec["file"]))
    return rels


def inputs(ctx: Ctx, preset: str, generic: frozenset[str]) -> glossarylearn.Inputs:
    cfg = ctx.cfg
    prefixes, acked = cfg.privacy_prefixes(), privacyack.hashes(cfg)
    names = {userglossary.key_of(n, preset) for n in cfg.get_list("privacy", "names")} - {""}
    typed = [text for _, text in ctx.seg.quote_sources()]
    typed += [s.query for s in ctx.searches]

    def private(text: str) -> bool:
        folded = glossarylearn.padded(text, preset)
        return bool(privacy.scan(text, prefixes, acked)) or any(
            glossarylearn.holds(folded, n) for n in names
        )

    return glossarylearn.Inputs(
        preset=preset,
        generic=generic,
        existing=glossaryio.load(cfg),
        rejected=frozenset(glossarylearn.rejected_pairs(writelog.read(cfg), preset)),
        user_texts=tuple(glossarylearn.padded(t, preset) for t in typed if t.strip()),
        private=private,
        in_vault=VaultText(cfg, preset, run_files(ctx)),
    )


def propose(ctx: Ctx, data: dict[str, Any]) -> tuple[list[Placed], dict[str, int]]:
    """The caller holds the vault lock, so the text read here is the text written. Every group
    proposed is either placed or counted in `dropped`."""
    preset = ctx.cfg.get_str("language", "preset")
    generic = generic_words(ctx.cfg, preset)
    found: list[object] = [*retry_groups(ctx, preset, generic), *as_list(data.get(KEY))]
    if not found:
        return [], {}
    if cardwrite.safe_path(ctx.cfg, userglossary.REL) is None:
        return [], {"path": len(found)}
    groups, dropped = glossarylearn.accept(found, inputs(ctx, preset, generic))
    text = gate.read(ctx.cfg, userglossary.REL)
    placed: list[Placed] = []
    for terms in groups:
        try:
            new, _ = userglossary.add(text, terms, preset)
            new = gate.model_safe(new, text, userglossary.REL)
        except Refused as exc:
            reason = "limit" if exc.code in (LENGTH, CAP) else "format"
            dropped[reason] = dropped.get(reason, 0) + 1
            continue
        if new == text:
            dropped["known"] = dropped.get("known", 0) + 1
            continue
        placed.append(Placed(userglossary.REL, new, "glossary", notes=(" = ".join(terms),)))
        text = new
    return placed, dropped


def write(ctx: Ctx, placed: list[Placed]) -> list[str]:
    written: list[str] = []
    for item in placed:
        if commit(ctx, item).changed:
            written += [str(n) for n in item.notes]
    return written


def apply(ctx: Ctx, data: dict[str, Any], sections: dict[str, str]) -> None:
    if not enabled(ctx.cfg):
        return
    placed, dropped = propose(ctx, data)
    proposed = len(placed) + sum(dropped.values())
    if not proposed:
        return
    written = write(ctx, placed)
    ctx.result[KEY] = {"written": written, "dropped": dropped}
    sections[KEY] = status_of(proposed, len(written), dropped)
