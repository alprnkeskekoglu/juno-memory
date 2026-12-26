"""What stands between a matched item and its injection, in one place.

`topicsio.for_text` asks here after matching and scoping, before anything is claimed: `screen`
drops the items that must not be shown in this session, `marks` gives the short suffix an item
carries. Rules, privacy lines and guards never pass through a filter that can drop them."""

import contextlib
from collections.abc import Mapping
from functools import partial
from typing import Any

from juno import config
from juno.adapters import armsio, firesio, ledgerio
from juno.core import linekey, topics

HELD = {"pitfalls": topics.PITFALL_PREFIX, "knowledge": topics.KNOWLEDGE_PREFIX}
HELD_MARK = "withheld-"
GENERAL = "pitfalls-general"  # the untriggered pitfalls of the session-start block


def screen(
    cfg: config.Config,
    sid: object,
    agent: object,
    hits: list[topics.Entry],
    found: Mapping[str, list[str]],
    hook: str = "",
) -> list[topics.Entry]:
    return withhold(cfg, sid, agent, unmuted(cfg, hits), found, hook)


def unmuted(cfg: config.Config, hits: list[topics.Entry]) -> list[topics.Entry]:
    """Drop the items the session-end judge muted (`[judge] mute`, off by default; #125). An item
    whose text or triggers changed since is shown again."""
    if not hits or not cfg.get_bool("judge", "mute"):
        return hits
    from juno.adapters import judgeio, vaultview  # late: muting is off for most users

    rows = judgeio.muted(cfg)
    if not rows:
        return hits
    view = vaultview.DiskVault(cfg)
    return [
        h
        for h in hits
        if h[0] not in rows
        or not judgeio.is_muted(rows[h[0]], h, "" if len(h) > 3 else view.read(str(h[1])))
    ]


def marks(cfg: config.Config, hits: list[topics.Entry]) -> dict[str, Any]:
    """Item name -> the suffix its injected text carries, for a pitfall; for a knowledge file
    line key -> suffix, so only the doubtful line carries it (#129). Empty while
    `[evidence] suffix` is off."""
    if not hits or not cfg.get_bool("evidence", "suffix"):
        return {}
    from juno.adapters import evidenceio  # late: the suffix is off for most users

    doubtful = evidenceio.suffixes(cfg)
    found: dict[str, Any] = {}
    for hit in hits:
        of_file = doubtful.get(str(hit[1])) or {}
        mark = of_file.get(linekey.key(str(hit[3]))) if len(hit) > 3 else of_file
        if mark:
            found[str(hit[0])] = mark
    return found


def general_marks(cfg: config.Config) -> dict[str, str]:
    """Line key -> suffix for the untriggered pitfalls of the session-start block."""
    if not cfg.get_bool("evidence", "suffix"):
        return {}
    from juno.adapters import evidenceio

    return evidenceio.suffixes(cfg).get(topics.PITFALLS_FILE) or {}


def off_arm(cfg: config.Config, sid: object, feature: str) -> str:
    """The running arm that keeps `feature` from this session, or "". A subagent's calls carry
    the session id of its parent, so it has the parent's side. A session that began before the
    arm keeps what it began with: everything."""
    if not isinstance(sid, str) or armsio.side_of(cfg, sid, feature) != "off":
        return ""
    name = armsio.running_feature(cfg, feature) or ""
    began = ledgerio.first_start(cfg, sid)
    return name if began is None or name in (began.get("arms") or {}) else ""


def withhold(
    cfg: config.Config,
    sid: object,
    agent: object,
    hits: list[topics.Entry],
    found: Mapping[str, list[str]],
    hook: str,
) -> list[topics.Entry]:
    """Drop what an arm keeps from this session, one `withheld` row per item it would have shown.
    The dropped items go through `topics.render` with their own markers, so a hidden file, the
    pitfall cap and the once-per-session claim count as they do for a shown item."""
    kept = hits
    for feature, prefix in HELD.items():
        held = [h for h in kept if h[0].startswith(prefix)]
        arm = off_arm(cfg, sid, feature) if held else ""
        if not arm:
            continue
        kept = [h for h in kept if not h[0].startswith(prefix)]
        from juno.adapters import vaultview  # late: only a session on the off side needs it

        with contextlib.suppress(OSError):
            topics.render(
                vaultview.DiskVault(cfg),
                held,
                partial(log_held, cfg, sid, agent, arm, found, hook),
                cfg.get_int("caps", "hook_output_chars"),
                found=found,
            )
    return kept


def log_held(
    cfg: config.Config,
    sid: object,
    agent: object,
    arm: str,
    found: Mapping[str, list[str]],
    hook: str,
    name: str,
) -> bool:
    from juno.adapters import topicsio  # late: topicsio imports this module

    def marker(who: object) -> str | None:
        path = topicsio.marker(cfg, sid, who, name)
        return path and path.removesuffix(name) + HELD_MARK + name

    if agent and name.startswith(topics.PITFALL_PREFIX) and topicsio.held_by(marker(None)):
        return False
    path = marker(agent)
    if path is None or not topicsio.claim(path):
        return False
    firesio.record(
        cfg,
        name,
        ", ".join(found.get(name, [])),
        "subagent" if agent else "main",
        str(sid),
        hook=hook,
        agent_id=str(agent or ""),
        withheld=arm,
    )
    return True


def general(cfg: config.Config, sid: object, text: str) -> str:
    """The session-start block of untriggered pitfalls, or "" on the off side of a `pitfalls`
    arm: they are lines of the same file, so the arm would not measure "no pitfalls" with them."""
    arm = off_arm(cfg, sid, "pitfalls") if text else ""
    if not arm:
        note_shown(cfg, sid, text)
        return text
    with contextlib.suppress(OSError):
        log_held(cfg, sid, None, arm, {}, "SessionStart", GENERAL)
    return ""


def note_recall(cfg: config.Config, sid: object, text: str) -> None:
    """The user asked about past work, and the answer holds lines of a kind an arm may withhold.
    It is given on both sides: the session leaves the comparison instead (`core/effectmetrics`)."""
    if not text or not isinstance(sid, str) or not armsio.running(cfg):
        return
    kinds = {"pitfalls": f"- {topics.PITFALLS_FILE} ", "knowledge": "- knowledge/"}
    seen = [k for k, head in kinds.items() if text.startswith(head) or f"\n{head}" in text]
    if seen:
        ledgerio.append(cfg, sid, {"ev": "recall", "kinds": seen})


def note_shown(cfg: config.Config, sid: object, text: str) -> None:
    """What a hook injected, for the measurements: its size while an arm runs (`injected_chars`)
    and the doubtful lines in it."""
    if not text or not isinstance(sid, str):
        return
    with contextlib.suppress(OSError):
        if armsio.running(cfg):
            ledgerio.append(cfg, sid, {"ev": "inject", "chars": len(text)})
        if cfg.get_bool("evidence", "suffix") and linekey.SHOWN_RE.search(text):
            from juno.adapters import evidenceio

            evidenceio.note_shown(cfg, sid, text)
