"""Doctor checks on the fire log: the items injected most and the ones injected too often."""

from juno import config
from juno.adapters import firesio, triggervet, writelog
from juno.adapters.vaultview import DiskVault
from juno.core import doctor_topics, firelive
from juno.core.doctor_vault import Check


def fire_checks(cfg: config.Config, view: DiskVault) -> list[Check]:
    preset = cfg.get_str("language", "preset")
    limit = cfg.get_int("thresholds", "fire_warn_7d")
    stop = triggervet.stoplist(cfg)

    def read(rel: str) -> str:
        text = view.read(rel)
        return "" if view.hidden(rel, text) else text

    loud = firesio.noisy(cfg, limit, keep=firelive.live(writelog.read(cfg), read, preset))
    commands = {
        name: doctor_topics.narrow_command(
            name, trigger, read, preset, firesio.weak_triggers(cfg, name), stop
        )
        or doctor_topics.open_command(name, read, preset)
        for name, _, trigger in loud
    }
    return doctor_topics.most_fired(firesio.top(cfg)) + doctor_topics.noisy(loud, limit, commands)
