"""Keep `<claude_dir>/skills/juno-<slug>/` in step with the vault's procedures.

The vault is the source of truth: a qualifying procedure is rendered (`core/skillfmt`), an
undone, archived, hidden or unverified one has its skill removed. Juno touches only the
directories its manifest (`<state>/skills.json`) says it wrote; a `juno-<slug>` folder it did
not write is left alone and reported. A copy that drifted from what Juno wrote is backed up and
regenerated. `[skills] export = false` removes every owned skill. A procedure with a script the user
accepted (`procscripts`, #133) has it in `scripts/<slug>.py` of its folder, under the same rules.
"""

import contextlib
import json
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from juno import config
from juno.adapters import fs, proccurator, procrunio, procscripts, store, vaultview
from juno.core import procearn, procfmt, procscript, skillfmt, vaultfmt

MANIFEST = "skills.json"
DRIFT_DAYS = 7  # how long doctor names a script that was changed and put back
EXPORTED = ("test", "user")


@dataclass
class Report:
    written: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # a juno-<slug> folder Juno did not write
    drifted: list[str] = field(default_factory=list)
    scripts: list[str] = field(default_factory=list)  # whose script drifted, a part of `drifted`


class Skill(NamedTuple):
    content: str  # the SKILL.md
    script: str = ""


def root(cfg: config.Config) -> str:
    return os.path.join(cfg.claude_dir, "skills")


def manifest_path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, MANIFEST)


def load(cfg: config.Config) -> dict[str, Any]:
    try:
        data = json.loads(store.read_text(manifest_path(cfg)) or "{}")
    except ValueError:
        data = {}
    if not isinstance(data, dict) or not isinstance(data.get("skills"), dict):
        return {"skills": {}, "sig": ""}
    return data


def drift(data: Mapping[str, Any]) -> dict[str, float]:
    """slug -> when its script was last found changed in the skill folder and put back, for
    `DRIFT_DAYS`."""
    now = time.time()
    found = data.get("script_drift")
    pairs = found.items() if isinstance(found, dict) else ()
    fresh = (int, float)
    return {str(s): t for s, t in pairs if isinstance(t, fresh) and now - t < DRIFT_DAYS * 86400}


def save(cfg: config.Config, data: dict[str, Any]) -> None:
    fs.ensure_private_dir(cfg.state)
    fs.atomic_write(manifest_path(cfg), json.dumps(data, sort_keys=True).encode(), 0o600)


def signature(cfg: config.Config, owned: Mapping[str, Any]) -> str:
    """Changes when a procedure file, an exported script or the export settings change."""
    folder = os.path.join(cfg.vault, "procedures")
    parts = [
        cfg.get_str("skills", "model_invocation"),
        str(cfg.get_bool("skills", "export")),
        str(cfg.get_int("skills", "max_exported")),
        str(cfg.get_int("skills", "description_chars")),
        str(cfg.get_int("skills", "listing_chars")),
        time.strftime("%Y-%m-%d"),  # staleness moves with the day
    ]
    with contextlib.suppress(OSError):
        stat = os.stat(procrunio.path(cfg))
        parts.append(f"runs:{stat.st_mtime_ns}:{stat.st_size}")
    try:
        for name in sorted(os.listdir(folder)):
            if name.endswith((".md", ".py")):
                stat = os.stat(os.path.join(folder, name))
                parts.append(f"{name}:{stat.st_mtime_ns}:{stat.st_size}")
    except OSError:
        pass
    for slug, entry in sorted(owned.items()):
        if isinstance(entry, dict) and entry.get("script"):
            path = script_file(cfg, slug, folder_of(slug, entry))
            try:
                stat = os.stat(path)
                parts.append(f"script:{slug}:{stat.st_mtime_ns}:{stat.st_size}")
            except OSError:
                parts.append(f"script:{slug}:gone")
    return "|".join(parts)


OFFERED = (procearn.EARNED, procearn.PROVISIONAL)


def invocable(cfg: config.Config, verified: str, level: str, review: bool) -> bool:
    """`earned` mode: a tested procedure at once, the rest after a clean run, also when at most
    one step changed since (`provisional`), until a run of that text fails (`broken`)."""
    mode = cfg.get_str("skills", "model_invocation")
    if mode == "never" or review:
        return False
    if mode == "always":
        return True
    return level != procearn.BROKEN and (verified == "test" or level in OFFERED)


def slugs(cfg: config.Config) -> set[str]:
    try:
        names = os.listdir(os.path.join(cfg.vault, "procedures"))
    except OSError:
        return set()
    return {n[:-3] for n in names if n.endswith(".md")}


def clean_time(last: dict[str, Any] | None) -> float:
    """When the procedure last ran clean (any text of it), 0.0 when never."""
    stamp = (last or {}).get("t")
    return float(stamp) if isinstance(stamp, (int, float)) else 0.0


def desc_chars(cfg: config.Config, fields: Mapping[str, object]) -> int:
    """`[skills] description_chars`; its default grew to hold the user's phrases (#132), so a
    description without them keeps the length it had unless the config sets one."""
    limit = cfg.get_int("skills", "description_chars")
    if procfmt.asks_of(fields) or ("skills", "description_chars") in cfg.explicit:
        return limit
    return min(limit, skillfmt.PLAIN_CHARS)


def changed_note(worth: procearn.Standing) -> str:
    return skillfmt.provisional(worth.step) if worth.level == procearn.PROVISIONAL else ""


def wanted(cfg: config.Config) -> dict[str, Skill]:
    """slug -> the skill for every procedure that qualifies, pinned first, newest next, up to
    `max_exported`.

    Claude Code lists each model-invocable skill's name and description in every session, within
    a budget of about 1% of the context window, and drops descriptions of the least used skills
    when it overflows. So the exported ones are ranked again, pinned first, then by the latest
    clean run, then newest, and in that order a skill stays model-invocable only while its
    listing entry fits in `[skills] listing_chars`. One that does not fit is still exported, for
    `/juno-<slug>`, with `disable-model-invocation: true` (no description in context)."""
    if not cfg.get_bool("skills", "export"):
        return {}
    folder = os.path.join(cfg.vault, "procedures")
    try:
        names = sorted(n for n in os.listdir(folder) if n.endswith(".md"))
    except OSError:
        return {}
    retired = vaultview.read_retired(cfg.state)
    stale = proccurator.stale(cfg)
    last = procrunio.last_ok(cfg)
    texts = {n[:-3]: store.read_text(os.path.join(folder, n)) for n in names}
    worth = procrunio.standings(cfg, texts)
    ranked: list[tuple[bool, float, str, str, str]] = []
    for slug, text in texts.items():
        if not text or vaultfmt.hidden_reason(f"procedures/{slug}.md", text, retired):
            continue
        fields, _ = vaultfmt.parse_frontmatter(text)
        won = worth[slug].level in OFFERED
        if str(fields.get("verified") or "") not in EXPORTED and not won:
            continue
        if str(fields.get("status") or "") == "archived":
            continue
        pinned = str(fields.get("pinned") or "").casefold() == "true"
        if slug in stale and not pinned:
            continue  # still injected by its triggers, no longer offered as a skill
        used = clean_time(last.get(slug))
        ranked.append((pinned, used, str(fields.get("updated") or ""), slug, text))
    ranked.sort(key=lambda r: (r[0], r[2]), reverse=True)
    kept = ranked[: cfg.get_int("skills", "max_exported")]
    kept.sort(key=lambda r: (r[0], r[1], r[2]), reverse=True)
    out: dict[str, Skill] = {}
    owned = load(cfg)["skills"]
    review = procrunio.reviewing(cfg)
    every = slugs(cfg)
    budget = cfg.get_int("skills", "listing_chars")
    for _, _, _, slug, text in kept:
        fields, body = vaultfmt.parse_frontmatter(text)
        chars = desc_chars(cfg, fields)
        verified = str(fields.get("verified") or "")
        name = skillfmt.skill_name(slug, every)
        may = invocable(cfg, verified, worth[slug].level, slug in review)
        cost = skillfmt.entry_chars(name, skillfmt.description(fields, chars))
        if may and cost > budget:
            may = False  # over the listing budget: by `/juno-<slug>` only
        elif may:
            budget -= cost
        rel = f"procedures/{slug}.md"
        note = "" if slug in review else changed_note(worth[slug])
        script = procscripts.look(cfg, slug, text)
        if script.span and blocked(script_file(cfg, slug, name), owned.get(slug)):
            script = procscripts.Script()
        shown = procscript.in_skill(body, script.span, slug) if script.span else ""
        content = skillfmt.render(slug, rel, text, may, chars, slug in review, name, note, shown)
        out[slug] = Skill(content, script.text)
    return out


def listing(cfg: config.Config) -> tuple[int, int, int]:
    """(listing chars, model-invocable, exported) of the skills Juno wrote, as they are on disk."""
    total = listed = 0
    owned = load(cfg)["skills"]
    for slug, entry in owned.items():
        folder = str(entry.get("dir") or skillfmt.PREFIX + slug) if isinstance(entry, dict) else ""
        chars = skillfmt.listing_chars(store.read_text(skill_file(cfg, slug, folder)))
        total += chars
        listed += chars > 0
    return total, listed, len(owned)


def skill_file(cfg: config.Config, slug: str, folder: str = "") -> str:
    return os.path.join(root(cfg), folder or skillfmt.skill_name(slug, slugs(cfg)), "SKILL.md")


def folder_of(slug: str, entry: Mapping[str, Any]) -> str:
    return str(entry.get("dir") or skillfmt.PREFIX + slug)


def script_file(cfg: config.Config, slug: str, folder: str) -> str:
    return procscripts.skill_path(os.path.join(root(cfg), folder), slug)


def blocked(path: str, entry: Mapping[str, Any] | None) -> bool:
    """Something of the user stands where the script would go: a file Juno did not write, or a
    linked folder."""
    known = bool(entry and entry.get("script"))
    return os.path.islink(os.path.dirname(path)) or (os.path.lexists(path) and not known)


def is_link(cfg: config.Config, folder: str) -> bool:
    """The skill folder itself is a link: Juno never writes or removes through it. The folder of
    all skills may be one."""
    return os.path.islink(os.path.join(root(cfg), folder))


def sync_script(
    cfg: config.Config, slug: str, folder: str, entry: Mapping[str, Any], text: str, report: Report
) -> None:
    """Bring `scripts/<slug>.py` to `text`, "" for none. One that drifted is backed up first."""
    path = script_file(cfg, slug, folder)
    if is_link(cfg, folder):
        return
    was = str(entry.get("script") or "")
    if (not was and not text) or os.path.islink(os.path.dirname(path)):
        return
    current = fs.read_bytes(path) or b""
    if current and was and fs.sha256(current) != was:
        backup(cfg, slug, current, ".py")
        report.scripts.append(slug)
        if slug not in report.drifted:
            report.drifted.append(slug)
    if text and (current != text.encode("utf-8") or os.path.islink(path)):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.islink(path):
            os.remove(path)  # never write through a link
        fs.atomic_write(path, text.encode("utf-8"), 0o644)
        if slug not in report.written:
            report.written.append(slug)
    elif not text:
        with contextlib.suppress(OSError):
            os.remove(path)
        with contextlib.suppress(OSError):
            os.rmdir(os.path.dirname(path))


def remove(cfg: config.Config, slug: str, folder: str = "") -> None:
    path = skill_file(cfg, slug, folder)
    if is_link(cfg, os.path.basename(os.path.dirname(path))):
        return
    with contextlib.suppress(OSError):
        os.remove(path)
    with contextlib.suppress(OSError):
        os.rmdir(os.path.dirname(path))  # only when empty: a file the user added stays


def backup(cfg: config.Config, slug: str, text: str | bytes, suffix: str = ".md") -> None:
    folder = os.path.join(cfg.state, "backups", "skills")
    fs.ensure_private_dir(folder)
    name = f"{skillfmt.PREFIX}{slug}-{int(time.time())}{suffix}"
    raw = text.encode("utf-8") if isinstance(text, str) else text
    fs.atomic_write(os.path.join(folder, name), raw, 0o600)


def reconcile(cfg: config.Config) -> Report:
    report = Report()
    procrunio.keep_last_ok(cfg)
    data = load(cfg)
    owned: dict[str, Any] = data["skills"]
    want = wanted(cfg)
    every = slugs(cfg)
    for slug, (content, script) in want.items():
        folder = skillfmt.skill_name(slug, every)
        old = folder_of(slug, owned.get(slug, {}))
        if slug in owned and old != folder:  # renamed (no more juno-juno-…): drop the old folder
            sync_script(cfg, slug, old, owned[slug], "", report)
            remove(cfg, slug, old)
            owned[slug] = {**owned[slug], "script": ""}
        path = skill_file(cfg, slug, folder)
        current = store.read_text(path)
        linked = is_link(cfg, folder)
        if linked:  # the user put a folder of their own there
            owned.pop(slug, None)
        if linked or (slug not in owned and os.path.exists(os.path.dirname(path))):
            report.skipped.append(slug)
            continue
        if current and slug in owned and skillfmt.sha(current) != owned[slug].get("sha"):
            backup(cfg, slug, current)
            report.drifted.append(slug)
        if current != content:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            fs.atomic_write(path, content.encode("utf-8"), 0o644)
            report.written.append(slug)
        sync_script(cfg, slug, folder, owned.get(slug, {}), script, report)
        owned[slug] = {"sha": skillfmt.sha(content), "t": round(time.time(), 3), "dir": folder}
        owned[slug] |= {"script": skillfmt.sha(script)} if script else {}
    for slug in [s for s in owned if s not in want]:
        folder = folder_of(slug, owned[slug])
        current = store.read_text(skill_file(cfg, slug, folder))
        if current and skillfmt.sha(current) != owned[slug].get("sha") and not is_link(cfg, folder):
            backup(cfg, slug, current)
            report.drifted.append(slug)
        sync_script(cfg, slug, folder, owned[slug], "", report)
        remove(cfg, slug, folder)
        del owned[slug]
        report.removed.append(slug)
    data["sig"] = signature(cfg, owned)
    data["script_drift"] = drift(data) | {s: round(time.time(), 3) for s in report.scripts}
    data["skipped"] = report.skipped
    save(cfg, data)
    return report


def maybe_reconcile(cfg: config.Config) -> Report | None:
    """Reconcile only when a procedure file or the settings changed since the last pass."""
    data = load(cfg)
    if data.get("sig") == signature(cfg, data["skills"]):
        return None
    return reconcile(cfg)


def owns(cfg: config.Config, path: str) -> bool:
    """True when `path` is inside a skill folder Juno wrote."""
    base = os.path.realpath(root(cfg))
    real = os.path.realpath(path)
    if not real.startswith(base + os.sep):
        return False
    folder = real[len(base) + 1 :].split(os.sep, 1)[0]
    if not folder.startswith(skillfmt.PREFIX):
        return False
    owned = load(cfg)["skills"]
    return any(str(e.get("dir") or skillfmt.PREFIX + s) == folder for s, e in owned.items())
