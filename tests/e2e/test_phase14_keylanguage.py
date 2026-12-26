"""A Turkish conversation with an English fact gets Turkish search keys (#122): 18 of 20 cards."""

import os
import uuid
from unittest import mock

from juno import config
from juno.adapters import cardrun, keysio, modelcall
from juno.core import fold
from tests.e2e import harness
from tests.support import e2e
from tests.support.cardcase import CardCase

REAL_ENV = dict(os.environ)  # CardCase clears it; the real model needs its login
NEEDED = 18
ASK = "Şunu da hesaba katıp düzelt ve testleri çalıştır: {fact}"
FACTS = (
    "Refunds above 500 euros need approval from the payments lead.",
    "The nightly export skips rows without a currency code.",
    "Push notifications are held back between 22:00 and 07:00.",
    "The staging database is rebuilt every Monday morning.",
    "Image uploads larger than 8 MB are rejected by the gateway.",
    "The search index is refreshed ten minutes after a deploy.",
    "A cancelled order keeps its invoice number.",
    "Feature flags expire after ninety days unless renewed.",
    "The login page locks an account after five wrong passwords.",
    "Audit logs are kept for two years in cold storage.",
    "The mobile app caches the catalogue for one hour.",
    "Release notes are written before the branch is cut.",
    "Webhook retries stop after the third failure.",
    "The billing job runs in UTC, not in local time.",
    "Unsubscribe links must work without a login.",
    "The build fails when a translation is missing.",
    "Old device tokens are removed after a month of silence.",
    "The report rounds each line, not the total.",
    "Backups are restored to a test server once a quarter.",
    "Two people must review a change to the price table.",
)


@e2e
class TurkishKeysForEnglishFacts(CardCase):
    def model_call(self, cfg: config.Config, prompt: str, budget: float) -> tuple[str, float]:
        cfg.env = {k: v for k, v in cfg.env.items() if k != "JUNO_CARD_CLAUDE"}
        with mock.patch.dict(os.environ, REAL_ENV, clear=True):
            return modelcall.call_model(cfg, prompt, budget)

    def test_eighteen_of_twenty_cards_hold_a_turkish_key(self) -> None:
        harness.require_claude(self)
        found: dict[str, list[str]] = {}
        for fact in FACTS:
            before = set(keysio.load_rows(keysio.keys_path(self.cfg().state)))
            sid = str(uuid.uuid4())
            self.dirty(ASK.format(fact=fact), sid)
            cardrun.run_locked(self.cfg(), sid, self.job(sid=sid), self.model_call)
            rows = keysio.load_rows(keysio.keys_path(self.cfg().state))
            keys = [
                k
                for h, r in rows.items()
                if h not in before
                for k in r.get("said", {}).get("tr", [])
            ]
            found[fact] = [k for k in keys if fold.looks_turkish(k)]
        good = sum(1 for keys in found.values() if keys)
        self.assertGreaterEqual(good, NEEDED, found)
