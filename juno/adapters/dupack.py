"""The pairs of lines the user or a session said are not duplicates (`juno fix --distinct`)."""

from juno import config
from juno.adapters import store
from juno.core import dupcand


def read(cfg: config.Config, rel: str) -> frozenset[dupcand.Pair]:
    path = store.vault_file(cfg, dupcand.ACK_FILE)
    return dupcand.parse_acks(store.read_text(path), rel) if path else frozenset()
