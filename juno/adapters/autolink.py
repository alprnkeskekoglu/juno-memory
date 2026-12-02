import os

from juno import config
from juno.adapters import cardwrite, store
from juno.core import autolinks, vaultfmt


def exists(cfg: config.Config, rel: str) -> bool:
    """A visible vault file a link may point to."""
    top, _, name = rel.partition("/")
    path = cardwrite.safe_path(cfg, top, name) if name else None
    if path is None or not os.path.isfile(path):
        return False
    return vaultfmt.hidden_reason(rel, store.read_text(path), None) is None


def link_card(cfg: config.Config, card: str) -> str:
    repos = vaultfmt.items(vaultfmt.card_field(card, "Repos"))
    tickets = vaultfmt.items(vaultfmt.card_field(card, "Tickets"))
    add = autolinks.wanted(repos, tickets, [], lambda rel: exists(cfg, rel))
    return autolinks.merge_card(card, add)
