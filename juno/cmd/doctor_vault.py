import json
import os
import sqlite3
import time
from collections import Counter
from typing import Any

from juno import config, paths
from juno.adapters import (
    cardjob,
    decisionmoveio,
    firesio,
    hubsio,
    learned,
    ledgerio,
    privacyack,
    protocolio,
    queues,
    repos,
    selfio,
    store,
)
from juno.adapters import status as status_io
from juno.adapters.vaultview import DiskVault, scan_metas
from juno.cmd import backlog as backlog_cmd
from juno.cmd import snapshot
from juno.core import backlog as bl
from juno.core import (
    consolidate,
    doctor_decisions,
    doctor_fit,
    doctor_hubs,
    doctor_links,
    doctor_pinned,
    doctor_profiles,
    doctor_runs,
    doctor_topics,
    inject,
    notebody,
    packfit,
    packs,
    retire,
    selfmodel,
    topics,
    vaultfmt,
)
from juno.core import doctor_summary as ds
from juno.core import doctor_vault as dv
from juno.core import privacyack as ack_core
from juno.core.doctor_vault import Check
from juno.core.vaultfmt import (
    NEVER_INJECTED_KINDS,
    kind_of,
    parse_cards,
    parse_frontmatter,
)
from juno.core.vaultfmt import field_items as fm_items

PROBE = {
    "session_id": "doctor-probe",
    "cwd": "/",
    "hook_event_name": "PreToolUse",
    "tool_name": "Edit",
    "tool_input": {"file_path": "/tmp/juno-doctor-probe.txt", "old_string": "x", "new_string": "y"},
}
PROBE_RUNS = 5
BACKLOG_STALE_DAYS = 60


class CountingVault(DiskVault):
    """A DiskVault that lists the files it could not read instead of raising or reading
    them as empty without a word."""

    def __init__(self, cfg: config.Config) -> None:
        super().__init__(cfg)
        self.unreadable: set[str] = set()

    def read(self, rel: str) -> str:
        try:
            return super().read(rel)
        except OSError, UnicodeDecodeError:
            self.unreadable.add(rel)
            return ""


def markdown_files(vault: str, unreadable: list[str] | None = None) -> dict[str, str]:
    found: dict[str, str] = {}
    for rel in scan_metas(vault, unreadable):
        try:
            found[rel] = store.read_text(os.path.join(vault, *rel.split("/")))
        except OSError, UnicodeDecodeError:
            if unreadable is None:
                raise
            unreadable.append(rel)
    return found


def all_cards(view: DiskVault) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for name in view.names("handoffs"):
        rel = f"handoffs/{name}"
        text = view.read(rel)
        if not view.hidden(rel, text):
            cards.extend(parse_cards(text, rel))
    return cards


def link_counts(cfg: config.Config) -> dict[str, object]:
    files = {
        rel: text
        for rel, text in markdown_files(cfg.vault, []).items()
        if kind_of(rel) not in NEVER_INJECTED_KINDS and kind_of(rel) != "archive"
    }
    found = doctor_hubs.counts(files, dv.scan_links(files)[1], DiskVault(cfg).retired)
    return found.as_json()


def learned_stale(cfg: config.Config) -> bool | None:
    if learned.handoff_files(cfg) and not learned.built(cfg):
        return None
    return learned.stale(cfg)


def rule_names(view: DiskVault) -> list[str]:
    names = view.names("rules")
    for sub in (topics.REPO_DIR, topics.TOPIC_DIR):
        names += [f"{sub}/{n}" for n in view.names(f"rules/{sub}")]
    return names


def opening_rules(view: DiskVault) -> tuple[str, str, str]:
    """core.md, the injected global rules and the whole rules block, each untrimmed, built the
    way the session-start injector builds them."""
    core = view.read("core.md")
    glob = "\n".join(
        "- " + inject.neutralize(r) for r in packs.visible_rules(view, "rules/global.md")
    )
    return core, glob, inject.rules_block(core, glob, *(10**9,) * 3)


def snapshot_checks(cfg: config.Config) -> list[Check]:
    vault = os.path.realpath(cfg.vault)
    try:
        snapshot.check_repo(cfg, vault)
        code, out, _ = snapshot.vault_git(cfg, vault, "log", "-1", "--format=%ct %H")
        remotes = snapshot.vault_git(cfg, vault, "remote")[1].split()
    except snapshot.Failed:
        return ds.snapshot_checks(False, None, [], time.time())
    stamp, _, sha = out.strip().partition(" ")
    last = (int(stamp), sha) if code == 0 and stamp.isdigit() else None
    return ds.snapshot_checks(True, last, remotes, time.time())


def vault_checks(cfg: config.Config) -> list[Check]:
    view = CountingVault(cfg)
    unreadable: list[str] = []
    cards = all_cards(view)
    valid = [c for c in cards if c["valid"]]
    profiles = [n[:-3] for n in view.names("projects")]
    out = dv.card_checks(cards, profiles)
    rule_files = {n: view.read(f"rules/{n}") for n in rule_names(view)}
    out += dv.rule_checks(
        rule_files,
        cfg.get_int("caps", "global_rule_lines"),
        cfg.get_int("caps", "scoped_rule_lines"),
        cfg.get_str("language", "preset"),
    )
    out += doctor_pinned.pinned_checks(rule_files, cfg.get_int("caps", "pinned_rules_chars"))
    out += dv.budget_checks(
        view.read("core.md"),
        view.read("rules/global.md"),
        cfg.get_int("caps", "core_chars"),
        cfg.get_int("caps", "global_rules_chars"),
    )
    core, glob, block = opening_rules(view)
    out += ds.rules_size_checks(
        len(core.strip()),
        len(glob),
        len(block),
        cfg.get_int("caps", "core_chars"),
        cfg.get_int("caps", "global_rules_chars"),
        cfg.get_int("caps", "hook_output_chars"),
    )
    named = {(c["seg"], r) for c in valid for r in c.get("repos") or []}
    card_repos = Counter(r for _, r in named if not repos.plain_folder(cfg, r))
    min_cards = cfg.get_int("thresholds", "profile_min_cards")
    out += doctor_profiles.profile_checks(card_repos, set(profiles), min_cards)
    out += doctor_fit.pack_fit_checks(
        {n: view.read(f"projects/{n}.md") for n in sorted(profiles)},
        view.read("rules/global.md"),
        cfg.get_int("caps", "pack_chars"),
        cfg.get_int("caps", "subagent_global_rules_chars"),
        gotchas_cuts(cfg, view, sorted(profiles)),
    )
    out += index_checks(cfg)
    resolution = retire.resolve(scan_metas(cfg.vault, unreadable))
    out += dv.retire_checks(resolution.pairs, resolution.dead)
    sizes = {n: len(parse_cards(view.read(f"handoffs/{n}"), n)) for n in view.names("handoffs")}
    out += dv.handoff_size_checks(sizes)
    out += dv.learned_check(learned_stale(cfg))
    out += content_checks(cfg, view, unreadable)
    moves = decisionmoveio.plan_for(cfg)
    out += doctor_decisions.decision_checks(moves, decisionmoveio.acks_to_move(cfg, moves))
    out += ds.unreadable_checks(sorted({*unreadable, *view.unreadable}))
    return out


def gotchas_cuts(
    cfg: config.Config, view: DiskVault, names: list[str]
) -> dict[str, doctor_fit.Cut]:
    caps = packs.Caps.from_config(cfg)
    ranked = cfg.get_bool("packs", "ranked_trim")
    preset = cfg.get_str("language", "preset")
    found: dict[str, doctor_fit.Cut] = {}
    for name in names:
        body = vaultfmt.section(view.read(f"projects/{name}.md"), "Gotchas")
        if len(body) <= caps.pack_chars:
            continue
        items = [(n, x) for n, x in enumerate(body.splitlines(), 1) if x.startswith("- ")]
        cut = packfit.cut_lines(view, caps, name, "Gotchas")
        found[name] = (len(cut), bool(consolidate.near_groups(items, preset)), ranked)
    return found


def index_checks(cfg: config.Config) -> list[Check]:
    db = os.path.join(cfg.state, "index.sqlite3")
    if not os.path.exists(db):
        return [("INFO", "index", "no search index yet (built by juno search)")]
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1.0)
        try:
            found = conn.execute("PRAGMA quick_check").fetchone()
        finally:
            conn.close()
    except sqlite3.Error as error:
        return [
            (
                "WARN",
                "index",
                f"search index unreadable ({type(error).__name__}); juno search rebuilds it",
            )
        ]
    if found and found[0] == "ok":
        return [("PASS", "index", "search index readable")]
    return [("WARN", "index", "search index failed its integrity check; juno search rebuilds it")]


def content_checks(
    cfg: config.Config, view: DiskVault, unreadable: list[str] | None = None
) -> list[Check]:
    files = {
        rel: text
        for rel, text in markdown_files(cfg.vault, unreadable).items()
        if kind_of(rel) not in NEVER_INJECTED_KINDS and kind_of(rel) != "archive"
    }
    acks = privacyack.read(cfg)
    prefixes = cfg.privacy_prefixes()
    scanned = {
        rel: ack_core.without_acked(text, ack_core.hashes(acks, rel), prefixes)
        for rel, text in files.items()
    }
    out = dv.privacy_checks(scanned, prefixes)
    out += [("INFO", "privacy", ack_core.count_line(acks))] if acks else []
    out += dv.privacy_key_checks(files)
    link_out, unlinked = dv.scan_links(files)
    out += link_out
    out += [doctor_hubs.check(doctor_hubs.counts(files, unlinked, view.retired))]
    out += doctor_hubs.stale_check(hubsio.stale(cfg))
    out += doctor_links.info_checks(
        files, {f"handoffs/{n}": view.read(f"handoffs/{n}") for n in view.names("handoffs")}
    )
    note_texts = {n: view.read(f"notes/{n}") for n in view.names("notes")}
    out += dv.note_checks(note_texts)
    out += notebody.body_checks(note_texts)
    knowledge: dict[str, tuple[str, bool]] = {}
    for name in view.names("knowledge"):
        text = view.read(f"knowledge/{name}")
        knowledge[name] = (text, bool(fm_items(parse_frontmatter(text)[0], "sources")))
    out += dv.knowledge_checks(knowledge)
    out += doctor_topics.untriggered(
        {name: text for name, (text, _) in knowledge.items()}, cfg.get_str("language", "preset")
    )
    out += doctor_topics.most_fired(firesio.top(cfg))
    limit = cfg.get_int("thresholds", "fire_warn_7d")
    out += doctor_topics.noisy(firesio.noisy(cfg, limit), limit)
    out += dv.pitfall_checks(view.read("pitfalls.md"), cfg.get_str("language", "preset"))
    pending_threads = len(queues.pending(cfg, queues.THREADS))
    out += dv.thread_checks(
        view.read("threads.md"),
        cfg.get_int("thresholds", "thread_stale_days"),
        pending_threads,
        time.time(),
    )
    out.append(dv.thread_summary(view.read("threads.md"), time.time()))
    return out


def protocol_checks(cfg: config.Config) -> list[Check]:
    out: list[Check] = []
    for name, state in protocolio.scan(cfg):
        if state == "outdated":
            out.append(
                (
                    "WARN",
                    "protocol",
                    f"protocol/{name} is an older shipped version; "
                    "run juno migrate --protocol --dry-run, then juno migrate --protocol",
                )
            )
        elif state == "missing":
            out.append(("WARN", "protocol", f"protocol/{name} is missing; juno migrate --protocol"))
        elif state == "modified":
            out.append(
                (
                    "INFO",
                    "protocol",
                    f"protocol/{name} was edited here and differs from the template; left alone",
                )
            )
    return out or [("PASS", "protocol", "protocol files match the plugin's templates")]


def backlog_checks(cfg: config.Config) -> list[Check]:
    rows = backlog_cmd.load_items(cfg)
    pending = len(queues.pending(cfg, queues.BACKLOG))
    out = dv.backlog_checks(rows, time.strftime("%Y-%m-%d"), pending, bl.CLOSED)
    live = [r for r in rows if not r["problem"] and r["status"] not in bl.CLOSED]
    return out + dv.stale_item_checks(live, time.time(), BACKLOG_STALE_DAYS)


def stale_cache_checks(cfg: config.Config) -> list[Check]:
    view = DiskVault(cfg)
    data = view.stale_cache()
    files = data.get("files")
    if not isinstance(files, dict):
        return dv.stale_cache_checks(None, None)
    generated = data.get("generated")
    stamp = (
        time.strftime("%Y-%m-%d", time.localtime(generated)) if isinstance(generated, int) else "-"
    )
    return dv.stale_cache_checks([r for r in files if view.stale_since(r)], stamp)


def runs_checks(cfg: config.Config) -> list[Check]:
    rows = cardjob.read_runs(cfg)
    now = time.time()
    pending = {
        "rules": len(queues.pending(cfg, queues.RULES)),
        "threads": len(queues.pending(cfg, queues.THREADS)),
        "backlog": len(queues.pending(cfg, queues.BACKLOG)),
    }
    out = doctor_runs.card_run_checks(rows, cfg.get_str("handoff", "mode"), now)
    return out + dv.learning_checks(rows, pending, now)


def tilde(cfg: config.Config, path: str) -> str:
    home = paths.home(cfg.env)
    return "~" + path[len(home) :] if store.is_within(path, home) else path


def toml_list(items: list[str]) -> str:
    return "[" + ", ".join(json.dumps(i) for i in items) + "]"


def outside_repos(cfg: config.Config, roots: list[str]) -> list[str]:
    found: dict[str, None] = {}
    real_roots = [os.path.realpath(r) for r in roots]
    for sid in ledgerio.ledger_ids(cfg):
        cwd = ledgerio.fold(cfg, sid).cwd
        directory = repos.existing_dir(os.path.realpath(cwd)) if cwd else None
        dirs = repos.git_dirs(directory) if directory else None
        top = os.path.realpath(dirs[2]) if dirs else ""
        if not top or top == os.path.realpath(paths.home(cfg.env)) or repos.guarded(cfg, top):
            continue
        name = store.norm(os.path.basename(top))
        if name in repos.excluded(cfg) or any(store.is_within(top, r) for r in real_roots):
            continue
        found[top] = None
    return list(found)


def repo_root_checks(cfg: config.Config) -> list[Check]:
    roots = cfg.repo_roots()
    outside = outside_repos(cfg, roots)
    home = os.path.realpath(paths.home(cfg.env))
    parents = sorted(
        {os.path.dirname(t) for t in outside} - {home}, key=lambda p: (-p.count(os.sep), p)
    )
    in_home = sum(os.path.dirname(t) == home for t in outside)
    line = toml_list([tilde(cfg, p) for p in [*parents, *roots]])
    if outside:
        shown = ", ".join(tilde(cfg, t) for t in outside[:3])
        fix = f"set `[repos] roots = {line}`" if parents else "no root to suggest"
        if in_home:
            fix += (
                f'; {in_home} of them sit directly in your home folder, and roots = ["~"] '
                "would make every git folder there a repo: set it by hand and list the ones "
                "to skip in [repos] exclude"
            )
        return [
            (
                "WARN",
                "repos",
                f"{len(outside)} recent session folders are git repos outside every "
                f"[repos] roots entry ({shown}), so they get no repo profile or repo evidence; "
                + fix,
            )
        ]
    if not roots:
        listed = ", ".join(tilde(cfg, r) for r in cfg.configured_roots()) or "none"
        return [
            (
                "WARN",
                "repos",
                f"none of the configured [repos] roots exists ({listed}), so no repo is ever "
                "detected; set `[repos] roots = [...]` to the folders that hold your repos",
            )
        ]
    return []


def shadow_checks(cfg: config.Config) -> list[Check]:
    path = os.path.join(cfg.state, "shadow.jsonl")
    enabled = cfg.get_bool("shadow", "enabled")
    if not os.path.exists(path):
        return dv.shadow_checks(enabled, None, 0)
    stamps: list[float] = []
    bad = 0
    for line in store.read_text(path).splitlines():
        try:
            row = json.loads(line)
            stamp = row.get("ts", row.get("t"))
        except ValueError, AttributeError:
            bad += 1
            continue
        if isinstance(stamp, (int, float)) and not isinstance(stamp, bool):
            stamps.append(float(stamp))
        else:
            bad += 1
    return dv.shadow_checks(enabled, stamps, bad)


def timing_lines(cfg: config.Config) -> list[str]:
    lines: list[str] = []
    for name in ("hook-timings.log.1", "hook-timings.log"):
        lines += store.read_text(os.path.join(cfg.state, name)).splitlines()
    return lines


def error_checks(cfg: config.Config) -> list[Check]:
    count, last = status_io.error_summary(cfg)
    return dv.error_checks(count, last, len(status_io.repeated_errors(cfg)))


def queue_checks(cfg: config.Config) -> list[Check]:
    return dv.queue_checks(queues.set_aside_files(cfg))


def self_checks(cfg: config.Config) -> list[Check]:
    files = selfio.texts(cfg)
    return [("INFO", "self", selfmodel.summary_text(files))] if selfmodel.summary(files)[0] else []


def probe(cfg: config.Config) -> Check:
    from juno.handlers import pre_tool_use

    times: list[float] = []
    for _ in range(PROBE_RUNS):
        start = time.monotonic()
        pre_tool_use.handle(dict(PROBE), cfg)
        times.append((time.monotonic() - start) * 1000)
    return dv.probe_check(times)


def collect(cfg: config.Config, run_probe: bool) -> list[Check]:
    out = error_checks(cfg) + dv.timing_checks(timing_lines(cfg))
    out.append(probe(cfg) if run_probe else ("INFO", "pretooluse", "probe skipped (read-only)"))
    out += vault_checks(cfg)
    out += protocol_checks(cfg)
    out += stale_cache_checks(cfg)
    out += backlog_checks(cfg)
    out += runs_checks(cfg)
    out += doctor_runs.session_end_checks(cardjob.read_decisions(cfg), time.time())
    out += repo_root_checks(cfg)
    out += shadow_checks(cfg)
    out += queue_checks(cfg)
    out += self_checks(cfg)
    out += snapshot_checks(cfg)
    out += dv.synthetic_checks(ledgerio.synthetic_report(cfg))
    return out
