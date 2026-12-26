"""Which self lines a segment already added or counted (#8): a line's `seen` is the number of
segments that showed it, so a second card run after a resume or compact adds nothing."""

from juno import config
from juno.adapters import dupack, writelog
from juno.core import dupcand, mdscan, selfmodel, writegate


def counted(cfg: config.Config, sid: str, rel: str) -> frozenset[str]:
    records = writelog.read(cfg)
    gone = writelog.undone(records)
    return frozenset(
        writegate.core_text(line)
        for rec in records
        if rec.get("verb") == "self"
        and (rec.get("sid"), rec.get("file")) == (sid, rel)
        and rec.get("id") not in gone
        for hunk in writegate.decode(rec.get("hunks"))
        for line in hunk.new
        if line.startswith("- ") and not selfmodel.parse(line).superseded
    )


def record(
    cfg: config.Config, sid: str, rel: str, text: str, line: str, today: str, base: str
) -> tuple[str, str]:
    """`selfmodel.record` with what the vault knows: the lines this segment already counted, and
    the ones said to be different from the new line (`juno fix --distinct`)."""
    preset = cfg.get_str("language", "preset")
    return selfmodel.record(
        text,
        line,
        preset,
        today,
        base,
        counted=counted(cfg, sid, rel),
        apart=frozenset(
            dupcand.apart(
                mdscan.live_rows(text), writegate.core_text(line), dupack.read(cfg, rel)
            ).values()
        ),
    )
