"""A crowded SessionStart for the start-fit and notice tests (tests/test_start_fit.py,
tests/test_notice_ack.py): RULES near their caps, pitfalls, a self block, a full threads file,
last week's report and a repo with a long profile and cards. Synthetic text only."""

import json
import os
import time
from typing import Any

from juno.adapters import reportauto
from juno.core import isoweek
from tests.support.hooks import HookCase

RULE = (
    "- 2026-01-{day:02d} · Global rule number {n:03d} keep this behaviour always in every "
    "session, and say what was verified in the actual source before you answer · "
    'src: user abcd{n:04d} · "quote {n}"\n'
)
IDENTITY = "- identity line {n:03d}: the user prefers concise answers and English names.\n"


def rules_text(count: int) -> str:
    return "".join(RULE.format(day=1 + n % 28, n=n) for n in range(count))


class CrowdedStart(HookCase):
    REPO = "myrepo"

    def crowd(self, core: int = 3469, rules: int = 4319) -> None:
        """core.md of `core` chars and global rules that inject about `rules` chars."""
        text = self.read("core.md").rstrip("\n") + "\n\n## Identity\n"
        n = 0
        while len(text) < core:
            text += IDENTITY.format(n=n)
            n += 1
        self.write("core.md", text[:core].rstrip() + "\n")
        count = 1
        while len(self.injected_rules(count)) < rules:
            count += 1
        self.write("rules/global.md", rules_text(count))
        self.write(
            "pitfalls.md",
            "# Pitfalls\n\n"
            + "".join(
                f"- General pitfall {k}: always re-read the file after a failed edit before "
                f"retrying the same change in the repo · triggers: - · evidence · 2026-11-0{k + 1}\n"
                for k in range(6)
            ),
        )
        self.write(
            "self/values.md",
            "# Values\n\n"
            + "".join(
                f"- Values item {k}: prefers verified answers over fast guesses, and short "
                "replies.\n"
                for k in range(20)
            ),
        )
        self.write(
            "threads.md",
            "# Threads\n\n"
            + "".join(
                f"- [{self.REPO}] open thread {i}: waiting on review of the cache change {i}\n"
                for i in range(40)
            ),
        )
        gotchas = "".join(
            f"- 2026-01-{1 + i % 28:02d} · gotcha {i:03d}: the build breaks when the cache dir "
            f"is stale, clear it first · src: user a{i:04d}\n"
            for i in range(60)
        )
        self.write(
            f"projects/{self.REPO}.md",
            f"# {self.REPO}\n\n## Purpose\nA synthetic service.\n\n## Gotchas\n{gotchas}\n"
            "## How to run\n- make run\n",
        )
        cards = "".join(
            f"## 2026-12-1{i} 10:0{i} · - · work-{i} · abcdef{i:02d}\nRepos: {self.REPO}\n"
            "Tickets: -\n"
            + "".join(f"Card {i} line {j}: stopped at step {j}.\n" for j in range(5))
            + "Learned: none\n\n"
            for i in range(6)
        )
        self.write(f"handoffs/{self.REPO}.md", f"# Handoffs · {self.REPO}\n\n{cards}")
        self.repo = self.make_repo(self.REPO, "main")

    def replace_config(self, old: str, new: str) -> None:
        with open(self.sb.config, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn(old, text)
        with open(self.sb.config, "w", encoding="utf-8") as handle:
            handle.write(text.replace(old, new))

    def injected_rules(self, count: int) -> str:
        from juno.core import vaultfmt

        return str(vaultfmt.injected_rules(rules_text(count)))

    def weekly_report(self) -> str:
        label = isoweek.last_week(time.time())
        self.write(reportauto.report_rel(label), f"# Weekly report {label}\n")
        return label

    def start(self, sid: str, cwd: str | None = None, source: str = "startup", **env: str) -> str:
        payload = self.payload("SessionStart", session_id=sid, cwd=cwd or self.work, source=source)
        return self.context(self.hook("session_start", payload, env or None))

    def prompt(self, sid: str, text: str, cwd: str | None = None, pid: str = "p1") -> str:
        payload = self.payload(
            "UserPromptSubmit", session_id=sid, cwd=cwd or self.work, prompt=text, prompt_id=pid
        )
        return self.context(self.hook("user_prompt_submit", payload))

    def packs_of(self, sid: str) -> list[dict[str, Any]]:
        return [e for e in self.ledger(sid) if e.get("ev") == "pack"]

    def doctor(self, cwd: str | None = None) -> dict[str, str]:
        """`juno doctor --json` run from `cwd`: check name -> 'LEVEL detail' (last one wins)."""
        import contextlib
        import io

        from juno import cli
        from tests.support import PYTHON

        buffer = io.StringIO()
        with contextlib.chdir(cwd or self.work), contextlib.redirect_stdout(buffer):
            cli.main(["doctor", "--json"], {"JUNO_PYTHON": PYTHON, **self.env})
        rows = json.loads(buffer.getvalue())["checks"]
        found: dict[str, str] = {}
        for row in rows:
            found[row["name"]] = f"{row['status']} {row['detail']}"
        return found

    def state_file(self, name: str) -> str:
        return os.path.join(self.sb.state, name)

    def read_state(self, name: str) -> str:
        path = self.state_file(name)
        if not os.path.exists(path):
            return ""
        with open(path, encoding="utf-8") as handle:
            return handle.read()
