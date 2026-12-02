import time
from collections.abc import Callable, Mapping

TEXT_MAX = 80


def last_session(records: list[dict[str, object]]) -> str | None:
    return next((str(r["sid"]) for r in reversed(records) if r.get("sid")), None)


def short_text(rec: Mapping[str, object]) -> str:
    if rec.get("verb") == "undo":
        return f"reverts {rec.get('of', '')}"
    for index, prefix in ((2, ""), (1, "removed: ")):
        hunks = rec.get("hunks")
        for hunk in hunks if isinstance(hunks, list) else []:
            if isinstance(hunk, list) and len(hunk) == 3 and isinstance(hunk[index], list):
                line = next((str(x).strip() for x in hunk[index] if str(x).strip()), "")
                if line:
                    text = prefix + line
                    return text if len(text) <= TEXT_MAX else text[: TEXT_MAX - 3] + "..."
    return ""


def rows(
    records: list[dict[str, object]],
    private: Callable[[str], bool],
    sid: str | None,
    gone: set[str],
    limit: int,
) -> list[dict[str, object]]:
    found: list[dict[str, object]] = []
    for rec in reversed(records):
        if not rec.get("id") or not rec.get("file"):
            continue
        if sid is not None and not str(rec.get("sid", "")).startswith(sid):
            continue
        hidden = private(str(rec["file"]))
        stamp = rec.get("t")
        when = float(stamp) if isinstance(stamp, int | float) else 0.0
        found.append(
            {
                "id": rec["id"],
                "t": when,
                "time": time.strftime("%Y-%m-%d %H:%M", time.localtime(when)),
                "sid": rec.get("sid", ""),
                "verb": rec.get("verb", ""),
                "file": "(private note)" if hidden else rec["file"],
                "text": "" if hidden else short_text(rec),
                "actor": str(rec.get("actor") or ""),
                "undone": rec["id"] in gone,
            }
        )
        if len(found) >= limit:
            break
    return found


def render(found: list[dict[str, object]]) -> str:
    if not found:
        return "no writes recorded"
    lines = [f"Juno: {len(found)} writes, newest first (revert one with `juno undo <id>`)"]
    for row in found:
        mark = (f" [{row['actor']}]" if row["actor"] else "") + (
            " (undone)" if row["undone"] else ""
        )
        text = f"  {row['text']}" if row["text"] else ""
        lines.append(f"{row['id']}  {row['time']}  {row['verb']}  {row['file']}{text}{mark}")
    return "\n".join(lines)
