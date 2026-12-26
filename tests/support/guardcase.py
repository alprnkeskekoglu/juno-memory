"""Pitfalls with guards, and the hook calls that meet them."""

import time
from typing import Any

from juno import config
from juno.adapters import guardio
from juno.core import guards, pitfallfmt, topics
from tests.support.hooks import HookCase

TEXT = "In zsh, quote a glob that may match nothing"
PATTERN = r"--include=[^'\"\s]*\*"
WRONG = "grep -r x --include=*.py ."
RIGHT = "grep -r x --include='*.py' ."


def pitfall(text: str = TEXT, guard: str = PATTERN, error: str = "", triggers: str = "-") -> str:
    return pitfallfmt.render(
        pitfallfmt.Fields(text, triggers, "e; segment 1234abcd", "2026-01-02", guard, error)
    )


def activate(cfg: config.Config, text: str = TEXT, now: float | None = None) -> str:
    """Make the guard of a pitfall active without a replay; its name."""
    import os

    from juno.adapters import store

    name = topics.pitfall_name(text, cfg.get_str("language", "preset"))
    source = store.read_text(os.path.join(cfg.vault, "pitfalls.md"))
    row = next(
        r
        for r in guards.rows(source, guardio.load(cfg), cfg.get_str("language", "preset"))
        if r.name == name
    )
    guardio.activate(cfg, row, {"failed": 6, "succeeded": 0}, now or time.time())
    return name


class GuardCase(HookCase):
    def cfg(self) -> config.Config:
        return config.load(dict(self.env))

    def pitfalls(self, *lines: str) -> None:
        self.write("pitfalls.md", "# Pitfalls\n\n" + "\n".join(lines) + "\n")

    def payload_for(self, command: str, **extra: Any) -> dict[str, Any]:
        return self.payload(
            "PreToolUse",
            tool_name="Bash",
            tool_input={"command": command},
            tool_use_id="toolu_1",
            **extra,
        )

    def denied(self, command: str = WRONG, **extra: Any) -> str:
        """The reason of the denial, "" when the command may run."""
        out = self.hook("pre_tool_use", self.payload_for(command, **extra)) or {}
        found = out.get("hookSpecificOutput", {})
        if found.get("permissionDecision") != "deny":
            return ""
        return str(found["permissionDecisionReason"])
