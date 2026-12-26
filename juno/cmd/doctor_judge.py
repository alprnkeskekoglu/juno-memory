from juno import config
from juno.adapters import judgeio, judgeview
from juno.core import judgereport

MAX_LINES = 8


def checks(cfg: config.Config) -> list[tuple[str, str, str]]:
    """Muted items with their counts, those over a limit while muting is off, and the measured
    precision of the judge."""
    if not judgeio.counters(cfg) and not judgeio.muted(cfg):
        return []
    lines = judgereport.state_lines(judgeview.state(cfg, {}))
    shown = lines[:-1][:MAX_LINES]
    cut = len(lines) - 1 - len(shown)
    extra = [f"{cut} more in the weekly report"] if cut > 0 else []
    return [("INFO", "injected items", text) for text in [*shown, *extra, lines[-1]]]
