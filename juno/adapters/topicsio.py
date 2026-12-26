import contextlib
import json
import os
from collections.abc import Callable, Collection, Mapping
from typing import Any

from juno import config
from juno.adapters import firesio, fs, itemgate, ledgerio, procrunio, store
from juno.adapters.vaultview import DiskVault
from juno.core import sessionkey, skillfmt, topicgate, topics, trigshape, vaultfmt

INDEX_FILE = "triggers.json"
INDEX_VERSION = 4


def preset_of(cfg: config.Config) -> str:
    return cfg.get_str("language", "preset")


def signature(cfg: config.Config) -> list[list[Any]]:
    root = cfg.vault
    sig: list[list[Any]] = []
    stamp = store.file_sig(os.path.join(root, topics.PITFALLS_FILE))
    if stamp:
        sig.append([topics.PITFALLS_FILE, *stamp])
    for sub in (f"rules/{topics.TOPIC_DIR}", "knowledge", topics.PROCEDURE_DIR):
        directory = os.path.join(root, *sub.split("/"))
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            continue
        for name in names:
            if sub == "knowledge":
                wanted = bool(topics.KNOWLEDGE_RE.match(name))
            elif sub == topics.PROCEDURE_DIR:
                wanted = name.endswith(".md") and bool(topics.SLUG_RE.match(name[:-3]))
            else:
                wanted = topics.topic_slug(f"{topics.TOPIC_DIR}/{name}") is not None
            if wanted:
                stamp = store.file_sig(os.path.join(directory, name))
                if stamp:
                    sig.append([f"{sub}/{name}", *stamp])
    return sig


def index(cfg: config.Config) -> list[topics.Entry]:
    sig = signature(cfg)
    if not sig:
        return []
    preset = preset_of(cfg)
    path = os.path.join(cfg.state, INDEX_FILE)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        if (
            isinstance(data, dict)
            and data.get("v") == INDEX_VERSION
            and data.get("preset") == preset
            and data.get("sig") == sig
            and isinstance(data.get("entries"), list)
        ):
            return list(data["entries"])
    except OSError, ValueError:
        pass
    files: list[tuple[str, str]] = []
    for row in sig:
        try:
            text = store.read_text(os.path.join(cfg.vault, *row[0].split("/")))
        except OSError:  # it fires nothing, the others do; doctor counts it
            continue
        files.append((row[0], text))
    entries = topics.build_entries(files, preset)
    if len(files) < len(sig):
        return entries  # not kept: a file that can be read again looks the same in `sig`
    try:
        doc = {"v": INDEX_VERSION, "preset": preset, "sig": sig, "entries": entries}
        store.state_dir(cfg)
        fs.atomic_write(path, (json.dumps(doc, ensure_ascii=False) + "\n").encode(), 0o600)
    except OSError as exc:
        store.log_error(cfg, "topics-index", exc)
    return entries


SUBAGENTS = "subagents"


def marker(cfg: config.Config, sid: object, agent: object, name: str) -> str | None:
    """One marker per (session, agent, item). A procedure or knowledge item has two per
    session: the main session's and one that all its subagents share, so it reaches the
    subagents once (#73, #80); a subagent still gets it when main has it, since main may hold
    only a pointer to a skill and a subagent does not see main's context."""
    sid = sessionkey.key(sid)
    if sid is None:
        return None
    if agent and name.startswith((topics.PROCEDURE_PREFIX, topics.KNOWLEDGE_PREFIX)):
        agent = SUBAGENTS
    return os.path.join(store.state_dir(cfg, "topics"), f"{sid}.{topics.who(agent)}.{name}")


def claim(path: str) -> bool:
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except FileExistsError:
        return False
    return True


def reset(cfg: config.Config, sid: object, agent: object = None) -> None:
    sid = sessionkey.key(sid)
    if sid is None:
        return
    prefix = f"{sid}.{topics.who(agent)}."
    directory = store.state_dir(cfg, "topics")
    for name in os.listdir(directory):
        if name.startswith(prefix):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(os.path.join(directory, name))


def active_topics(cfg: config.Config, sid: object) -> list[str]:
    sid = sessionkey.key(sid)
    if sid is None:
        return []
    prefix = f"{sid}.main.topic-"
    try:
        names = sorted(os.listdir(os.path.join(cfg.state, "topics")))
    except OSError:
        return []
    return [n[len(prefix) - len("topic-") :] for n in names if n.startswith(prefix)]


def main_holds(cfg: config.Config, sid: object, name: str) -> bool:
    return held_by(marker(cfg, sid, None, name.removesuffix(".again")))


def held_by(path: str | None) -> bool:
    return path is not None and os.path.exists(path)


def held_knowledge(cfg: config.Config, sid: object, agent: object, name: str) -> bool:
    """A knowledge file already shown takes no share of the room the others get."""
    known = name.startswith(topics.KNOWLEDGE_PREFIX)
    return known and held_by(marker(cfg, sid, agent, name))


def claimer(
    cfg: config.Config,
    sid: object,
    agent: object,
    found: dict[str, list[str]] | None = None,
    hook: str = "",
    cwd: str = "",
    pointers: Collection[str] = (),
    lines: Mapping[str, list[str]] | None = None,
) -> Any:
    """`pointers`: the procedures whose block names their skill instead of the steps; `lines`:
    what `topics.render` fills with the lines a knowledge block shows."""

    def attempt(name: str) -> bool:
        if agent and name.startswith(topics.PITFALL_PREFIX) and main_holds(cfg, sid, name):
            return False
        path = marker(cfg, sid, agent, name)
        won = path is not None and claim(path)
        if won:
            base = name.removesuffix(".again")
            triggers = (found or {}).get(base, [])
            weak = base.startswith(topics.PROCEDURE_PREFIX) and trigshape.weak(triggers)
            firesio.record(
                cfg,
                base,
                ", ".join(triggers),
                "subagent" if agent else "main",
                str(sid),
                hook=hook,
                agent_id=str(agent or ""),
                cwd=cwd,
                weak=weak,
                lines=(lines or {}).get(base),
            )
            if not agent and name.startswith("topic-") and not name.endswith(".again"):
                ledgerio.append(cfg, sid, {"ev": "topic_fired", "slug": name[len("topic-") :]})
            if not agent and name.startswith(topics.PROCEDURE_PREFIX):
                slug = base[len(topics.PROCEDURE_PREFIX) :]
                marks = {"weak": weak, "ptr": slug in pointers}
                event = {"ev": "proc_fired", "slug": slug} | {k: v for k, v in marks.items() if v}
                ledgerio.append(cfg, sid, event)
        return won

    return attempt


def fired_by(
    hit: topics.Entry, haystack: str, views: list[str], execs: frozenset[str]
) -> list[str]:
    """The triggers that fired a topic; never empty, so every fire row names one (#67). A
    command name (`head` in a Bash call) fires through `execs`, which the text match misses."""
    return (
        topics.matched_triggers(hit, haystack, views)
        or [t for t in hit[2] if t in execs]
        or [t for t in hit[2] if t.casefold() in haystack.casefold()]
        or ["?"]
    )


def session_repos(
    cfg: config.Config, cwd: str, paths: tuple[str, ...], known: Collection[str]
) -> set[str]:
    """The repos this call is in: the cwd's and those of the absolute paths it names, plus the
    ones the segment already touched."""
    from juno.adapters import repos  # late: only a repo-scoped procedure hit needs it

    where = [p for p in (cwd, *paths) if p and os.path.isabs(p)]
    found = set(repos.repos_for(cfg, where)) if where else set()
    return {r.casefold() for r in (*found, *known)}


def in_scope(
    cfg: config.Config,
    view: DiskVault,
    hits: list[topics.Entry],
    cwd: str,
    paths: tuple[str, ...],
    known: Collection[str],
) -> list[topics.Entry]:
    """Drop a procedure scoped to `repos:` when the call is in other repos only. With no repo
    known (a plain folder), nothing is dropped: there is nothing to tell it by."""
    here: set[str] | None = None
    out: list[topics.Entry] = []
    for hit in hits:
        if hit[0].startswith(topics.PROCEDURE_PREFIX):
            fields, _ = vaultfmt.parse_frontmatter(view.read(hit[1]))
            wanted = {r.casefold() for r in skillfmt.as_list(fields.get("repos"))}
            if wanted:
                here = session_repos(cfg, cwd, paths, known) if here is None else here
                if here and not wanted & here:
                    continue
        out.append(hit)
    return out


INVOCABLE = "disable-model-invocation: false"


def invocable_skills(
    cfg: config.Config,
    view: DiskVault,
    hits: list[topics.Entry],
    agent: object,
    review: frozenset[str] = frozenset(),
) -> dict[str, str]:
    """slug -> skill name, for each fired procedure whose exported skill the model may call and
    holds the procedure's current text (#72). Only the main session gets a pointer: a subagent
    keeps the steps, and so does a procedure in review (its skill may predate the review)."""
    procs = [h for h in hits if h[0].startswith(topics.PROCEDURE_PREFIX)]
    if agent or not procs:
        return {}
    from juno.adapters import skillsync  # late: only a procedure hit needs the manifest

    owned = skillsync.load(cfg)["skills"]
    out: dict[str, str] = {}
    for hit in procs:
        slug = hit[0][len(topics.PROCEDURE_PREFIX) :]
        entry = owned.get(slug)
        if slug in review or not isinstance(entry, dict):
            continue
        folder = str(entry.get("dir") or skillfmt.PREFIX + slug)
        skill = store.read_text(skillsync.skill_file(cfg, slug, folder))
        current = f"juno-sha256: {skillfmt.sha(view.read(hit[1]))}"
        if INVOCABLE in skill.splitlines() and current in skill:
            out[slug] = folder
    return out


def failing_open[T](cfg: config.Config, what: str, step: Callable[[], T], without: T) -> T:
    """A step of `itemgate` only measures or marks: when it fails, the hook goes on as `without`
    it, and the error log has one line."""
    try:
        return step()
    except Exception as exc:
        store.log_error(cfg, f"itemgate.{what}", exc)
        return without


def for_text(
    cfg: config.Config,
    sid: object,
    agent: object,
    text: str,
    budget: int,
    view: DiskVault | None = None,
    execs: frozenset[str] = frozenset(),
    paths: tuple[str, ...] = (),
    *,
    hook: str = "",
    cwd: str = "",
    known: Collection[str] = (),
    judge_text: str | None = None,
) -> str:
    """`known`: repo names the segment already touched (the prompt hook's `seg.repos`)."""
    preset = preset_of(cfg)
    view = view or DiskVault(cfg)
    judge = topicgate.judge(view)
    entries = index(cfg)
    if hook == "PreToolUse":  # one with an error pattern comes with the failure (#126)
        entries = [e for e in entries if len(e) <= 5 or not e[5]]
    hits = topics.matches(entries, text, preset, execs, paths, judge, judge_text)
    hits = in_scope(cfg, view, hits, cwd, paths, known) if hits else hits
    if not hits:
        return ""
    seen = " ".join([text, *paths])
    again = frozenset(h[0] for h in hits if topics.repeats(h, seen, preset))
    haystack = topics.search_text(text, preset)
    views = topics.path_views(paths, preset)
    found = {h[0]: fired_by(h, haystack, views, execs) for h in hits}
    every = hits
    hits = failing_open(
        cfg, "screen", lambda: itemgate.screen(cfg, sid, agent, every, found, hook), every
    )
    hits = [h for h in hits if not held_knowledge(cfg, sid, agent, h[0])]
    review = procrunio.reviewing(cfg) if any(h[0].startswith("procedure-") for h in hits) else None
    skills = invocable_skills(cfg, view, hits, agent, review or frozenset())
    none: dict[str, Any] = {}
    marks = failing_open(cfg, "marks", lambda: itemgate.marks(cfg, hits), none)
    lines: dict[str, list[str]] = {}
    shown = topics.render(
        view, topics.ordered(hits), claimer(cfg, sid, agent, found, hook, cwd, skills, lines),
        budget, 0, again, review or frozenset(), skills, found, marks, lines,
    )  # fmt: skip
    failing_open(cfg, "note_shown", lambda: itemgate.note_shown(cfg, sid, shown), None)
    return shown


def for_tool(cfg: config.Config, payload: dict[str, Any], budget: int) -> str:
    tool_in = payload.get("tool_input")
    text, execs, paths = topics.tool_parts(
        payload.get("tool_name"), tool_in if isinstance(tool_in, dict) else {}
    )
    cwd = payload.get("cwd")
    # The judge reads the call without its tool name: "read" or "bash" in an item's body is
    # not a reason to inject it (#80).
    return for_text(
        cfg, payload.get("session_id"), payload.get("agent_id"), text, budget, None, execs, paths,
        hook="PreToolUse", cwd=cwd if isinstance(cwd, str) else "",
        judge_text=text.partition("\n")[2],
    )  # fmt: skip


def for_subagent(cfg: config.Config, sid: object, agent: object, budget: int) -> list[str]:
    if not agent or budget <= 0:
        return []
    view = DiskVault(cfg)
    blocks: list[str] = []
    used = 0
    for name in active_topics(cfg, sid):
        path = marker(cfg, sid, agent, name)
        slug = name[len("topic-") :]
        relpath = topics.topic_relpath(slug)
        block = (
            topics.topic_block(view, name, relpath)
            if path and topics.topic_slug(f"{topics.TOPIC_DIR}/{slug}.md")
            else ""
        )
        if not block or used + len(block) + 1 > budget or path is None or not claim(path):
            continue
        blocks.append(block)
        used += len(block) + 1
    return blocks


def general_block(cfg: config.Config, sid: object = None) -> str:
    """`sid`: the session it is shown to; without one (doctor's dry render) no arm applies."""
    none: dict[str, str] = {}
    marks = failing_open(cfg, "general_marks", lambda: itemgate.general_marks(cfg), none)
    text = topics.general_block(DiskVault(cfg), preset_of(cfg), marks)
    if not sid:
        return text
    return failing_open(cfg, "general", lambda: itemgate.general(cfg, sid, text), text)
