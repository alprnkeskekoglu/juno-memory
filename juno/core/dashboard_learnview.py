"""The self-learning parts of the page: the Procedures tile and card."""

from juno.core import dashboard_panels as panels
from juno.core.dashboard_fmt import command, esc, is_na
from juno.core.dashboard_text import Text

Data = panels.Data


def learn_tile(block: Data, t: Text) -> str:
    label, h = t("tile_learn"), (panels.hint("procedures", t),)
    if is_na(block):
        return panels.tile(label, "—", [t("unreadable")], title=block["unavailable"], hints=h)
    count = len(block["items"])
    subs = [t("learn_subs", block["skills"], block["review"]) if count else t("learn_none")]
    return panels.tile(label, str(count), subs, hints=h)


def tiles(data: Data, t: Text) -> str:
    """Recall takes a tile only once it has data; the page then has four."""
    recall = data["experiments"]["recall"]
    cells = [
        learn_tile(data["learning"]["procedures"], t),
        panels.writes_tile(data["writes"], t),
        panels.spend_tile(data["cost"]["juno"], data["today_date"], t),
    ]
    if panels.has_recall(recall):
        cells.insert(0, panels.recall_tile(recall, t))
    return f'<section class="tiles">{"".join(cells)}</section>'


def proc_row(row: Data, t: Text) -> str:
    state = str(row.get("state"))
    days = row.get("idle_days")
    marks = [t("ps_stale_days", days) if state == "stale" and days else t("ps_" + state)]
    marks += [t(key) for key, on in (("p_skill", "skill"), ("p_pinned", "pinned")) if row.get(on)]
    if row.get("verified") == "test":
        marks.append(t("p_tested"))
    if row.get("missing"):
        marks.append(t("p_missing", ", ".join(str(m) for m in row["missing"])))
    ok, failed = int(row.get("ok") or 0), int(row.get("failed") or 0)
    runs = t("p_runs", ok, failed) if ok or failed else "—"
    todo = f'<span class="pfix">{esc(t("p_fix"))}</span>' if state == "review" else ""
    return (
        f'<li class="prow {esc(state)}"><b>{esc(row.get("slug"))}</b>'
        f'<span class="muted">{esc(" · ".join(marks))}</span>{todo}'
        f'<span class="pruns">{esc(runs)}</span></li>'
    )


def learned_line(block: Data, t: Text) -> str:
    if is_na(block):
        return ""
    parts = []
    for count, run, key in (
        (block["procedures"], block["run"], "learned_week"),
        (block["archived"], block["archive_run"], "learned_auto"),
    ):
        if count:
            undo = f" · {esc(t('undo'))} {command('juno undo --run ' + run)}" if run else ""
            parts.append(f"<span>{esc(t(key, count))}{undo}</span>")
    return f'<p class="muted hline plearn">{"".join(parts)}</p>' if parts else ""


def section_procedures(data: Data, t: Text) -> str:
    """One row per procedure, review first. Nothing at all when there is nothing to list: the
    tile already says how to save the first one."""
    block = data["learning"]["procedures"]
    title, h = t("sec_procs"), (panels.hint("procedures", t),)
    if is_na(block):
        return panels.card(title, "", panels.empty(t("unreadable"), block["unavailable"]), h)
    footer = learned_line(data["learning"]["learned"], t)
    if not (block["items"] or block["archived"] or footer):
        return ""
    sub = t("procs_archived", block["archived"]) if block["archived"] else ""
    rows = "".join(proc_row(r, t) for r in block["items"])
    body = f'<ul class="prows">{rows}</ul>' if rows else ""
    return panels.card(title, sub, body + footer, h)
