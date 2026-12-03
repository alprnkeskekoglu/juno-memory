"""Harness of the learned-preference tests: a sandbox vault, a typed prompt in another segment,
rule candidates of that segment, SessionStart runs and a movable clock."""

import contextlib
import io
import json
import os
import time
from collections.abc import Iterator
from typing import Any
from unittest import mock

from juno import cli, config
from juno.adapters import ledgerio, queues
from juno.core import candidates
from tests.support.hooks import OTHER_SID, SID, HookCase

DAY = 86400
QUOTE = "from now on reply to me in English only"
RULE = "Reply to the user in English"
QUOTE2 = "from now on run the formatter before every commit"
RULE2 = "Run the formatter before every commit"
REAL_TIME = time.time


class PrefCase(HookCase):
    TICKETS = False

    def setUp(self) -> None:
        super().setUp()
        self.offset = 0.0

    def cfg(self) -> config.Config:
        return config.load(dict(self.env))

    @contextlib.contextmanager
    def clock(self, days: float) -> Iterator[None]:
        """Every time.time() reads `days` days after now."""
        with mock.patch("time.time", lambda: REAL_TIME() + days * DAY):
            yield

    def start(
        self, source: str = "startup", env: dict[str, str] | None = None, sid: str = SID
    ) -> str:
        return self.context(
            self.hook(
                "session_start", self.payload("SessionStart", source=source, session_id=sid), env
            )
        )

    def seed(self, *items: dict[str, Any]) -> None:
        queues.update(self.cfg(), queues.RULES, lambda q: q.extend(items))

    def statuses(self) -> dict[str, str]:
        return {str(i["id"]): str(i.get("status")) for i in queues.read(self.cfg(), queues.RULES)}

    def typed(self, text: str, pid: str = "pid00002", sid: str = OTHER_SID, **extra: Any) -> None:
        rec = {"ev": "prompt", "pid": pid, "part": 0, "text": text, **extra}
        ledgerio.append(self.cfg(), sid, rec)

    def rec(self, rec: dict[str, Any], sid: str = OTHER_SID) -> None:
        ledgerio.append(self.cfg(), sid, rec)

    def item(
        self,
        quote: str = QUOTE,
        rule: str = RULE,
        pid: str = "pid00002",
        sid: str = OTHER_SID,
        scope: str = "global",
    ) -> dict[str, Any]:
        return {
            "id": candidates.rule_id(sid, rule),
            "rule": rule,
            "scope": scope,
            "triggers": [],
            "quote": quote,
            "pid": pid,
            "sid": sid,
            "seg8": sid[:8],
            "t": time.time(),
            "status": "pending",
        }

    def learn(self, quote: str = QUOTE, rule: str = RULE, **kw: Any) -> dict[str, Any]:
        """Type the quote in the other segment and queue its rule candidate."""
        pid = str(kw.get("pid", "pid00002"))
        self.typed(f"please note: {quote}", pid=pid)
        found = self.item(quote, rule, **kw)
        self.seed(found)
        return found

    def writes(self) -> list[dict[str, Any]]:
        path = os.path.join(self.sb.state, "writes.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as handle:
            return [json.loads(x) for x in handle.read().splitlines()]

    def verb(self, *argv: str) -> tuple[int, str]:
        if not ledgerio.exists(self.cfg(), SID):
            ledgerio.append(self.cfg(), SID, {"ev": "start", "source": "startup", "repos": []})
        buffer = io.StringIO()
        env = dict(self.env, CLAUDE_CODE_SESSION_ID=SID)
        with contextlib.redirect_stdout(buffer):
            code = cli.main(list(argv), env)
        return code, buffer.getvalue()

    def status(self, sid: str = SID) -> dict[str, Any]:
        with open(os.path.join(self.sb.state, "status", sid + ".json"), encoding="utf-8") as handle:
            found: dict[str, Any] = json.load(handle)
        return found

    def state(self) -> dict[str, Any]:
        path = os.path.join(self.sb.state, "prefs.json")
        if not os.path.exists(path):
            return {"prefs": {}, "removed": {}}
        with open(path, encoding="utf-8") as handle:
            found: dict[str, Any] = json.load(handle)
        return found

    def prefs_file(self) -> str:
        return (
            self.read("self/preferences.md")
            if os.path.exists(self.vp("self/preferences.md"))
            else ""
        )

    def rules(self) -> dict[str, bytes]:
        """Every file under rules/, byte for byte."""
        found: dict[str, bytes] = {}
        for base, _, names in os.walk(self.vp("rules")):
            for name in names:
                path = os.path.join(base, name)
                with open(path, "rb") as handle:
                    found[os.path.relpath(path, self.sb.vault)] = handle.read()
        return found

    def stop(self, message: str, sid: str = SID, **extra: Any) -> None:
        self.hook(
            "stop", self.payload("Stop", session_id=sid, last_assistant_message=message, **extra)
        )

    def prompt_hook(self, text: str, sid: str = SID) -> None:
        self.hook(
            "user_prompt_submit",
            self.payload("UserPromptSubmit", session_id=sid, prompt=text),
        )
