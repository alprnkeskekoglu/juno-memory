"""The look of `juno init` in a real terminal: feather banner, colour, check marks, a spinner,
a summary. Colours come from the README palette (`initlook`).

Only `fancy()` turns it on (stdout is a terminal, NO_COLOR unset, TERM not dumb, UTF-8). Off,
every line is printed exactly as the plain message, so scripts and tests see today's output.
The plain message stays the source of truth: `say` renders it, it never invents facts.
"""

import contextlib
import itertools
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence

from juno import __version__
from juno.cmd import initlook

CHEVRON = "\u203a"
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
LABEL_WIDTH = 12
INSTALL_TIMEOUT = 180


def fancy() -> bool:
    if os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
        return False
    encoding = (getattr(sys.stdout, "encoding", "") or "").lower().replace("-", "")
    return sys.stdout.isatty() and encoding == "utf8"


def paint(text: str, *codes: str) -> str:
    return f"\033[{';'.join(codes)}m{text}\033[0m" if codes else text


def bold(text: str) -> str:
    return paint(text, "1")


def dim(text: str) -> str:
    return paint(text, initlook.code("grey"))


def green(text: str) -> str:
    return paint(text, "32")


def orange(text: str) -> str:
    return paint(text, initlook.code("orange"))


def red(text: str) -> str:
    return paint(text, "31")


def accent(text: str) -> str:
    return paint(text, initlook.code("gold"))


def tilde(path: str) -> str:
    home = os.path.expanduser("~")
    path = path.strip().strip('"')
    return "~" + path[len(home) :] if home and path.startswith(home) else path


def ok(label: str, detail: str = "") -> str:
    return f"  {green('✓')} {label.ljust(LABEL_WIDTH)} {dim(detail)}".rstrip()


def warn(text: str) -> str:
    return f"  {orange('!')} {text}"


def info(text: str) -> str:
    return f"    {dim(text)}"


def banner() -> None:
    """The feather and wordmark; one line in a terminal too narrow for them."""
    lines = initlook.banner_lines(__version__, True)
    print()
    if shutil.get_terminal_size((80, 24)).columns < initlook.width(lines):
        print(f"  {accent(bold('Juno'))} {dim(f'· memory for Claude Code · {__version__}')}")
    else:
        print("\n".join(lines))
    print()


def section(title: str) -> None:
    print()
    print(f"  {paint(title, '1', initlook.code('gold'))}")


Rule = tuple[re.Pattern[str], Callable[[re.Match[str]], str | None]]


def _rules() -> list[Rule]:
    def r(pattern: str, fn: Callable[[re.Match[str]], str | None]) -> Rule:
        return re.compile(pattern), fn

    return [
        r(r"^interpreter: .+ \((\d+\.\d+)\)$", lambda m: ok("Python", m[1])),
        r(r"^config: wrote \[runtime\] to (.+)$", lambda m: ok("Config", tilde(m[1]))),
        r(r"^config: (.+) already current$", lambda m: ok("Config", tilde(m[1]))),
        r(r"^config: would write \[runtime\] to (.+)$", lambda m: ok("Config", "would write")),
        r(r"^config: \[jira\] prefixes = (.+)$", lambda m: ok("Jira", m[1])),
        r(r"^config: \[stale\] auto_fix = true$", lambda m: ok("Stale fixer", "on, Sundays")),
        r(r"^state: (?:would use )?(.+)$", lambda m: ok("State", tilde(m[1]))),
        r(r"^vault: created (\S+)(.*)$", lambda m: ok("Vault", f"{tilde(m[1])} (new){m[2]}")),
        r(r"^vault: (.+) exists \(schema \d+\); left", lambda m: ok("Vault", tilde(m[1]))),
        r(r"^vault: would create (.+) from", lambda m: ok("Vault", tilde(m[1]) + " (planned)")),
        r(r"^settings: merged into ", lambda m: ok("Claude Code", "settings merged, backup kept")),
        r(r"^settings: (.+) already merged$", lambda m: ok("Claude Code", "settings in place")),
        r(r"^settings: would merge:", lambda m: ok("Claude Code", "would merge:")),
        r(r"^settings: outputStyle = juno:juno-(\w+) ", lambda m: ok("Style", m[1])),
        r(r"^shim: (?:wrote|would write) (.+)$", lambda m: ok("Command", tilde(m[1]))),
        r(r"^shim: (.+) already current$", lambda m: ok("Command", tilde(m[1]))),
        r(r"^plugin: juno is installed$", lambda m: ok("Plugin", "installed")),
        r(r"^plugin: not installed; run: (.+)$", lambda m: warn(f"plugin missing; run: {m[1]}")),
        r(r"^status band: juno-ui is installed$", lambda m: ok("Status band", "installed")),
        r(r"^status band: ", lambda m: None),
        r(r"^output style: (restart .+)$", lambda m: info(m[1])),
        r(r"^output style: (juno:\S+) already set$", lambda m: ok("Style", m[1])),
        r(r"^jira: on \((.+)\)$", lambda m: ok("Jira", m[1])),
        r(r"^jira: off", lambda m: None),
        r(r"^jira: (ignored .+)$", lambda m: warn(m[1])),
        r(r"^stale fixer: left off", lambda m: None),
        r(r"^stale fixer: (not scheduled .+)$", lambda m: warn(m[1])),
        r(r"^schedule: loaded ", lambda m: None),
        r(r"^schedule: (runs .+?);", lambda m: info(m[1])),
        r(
            r"^vault: (schema \d+ is older than \d+; juno migrate would take these steps):$",
            lambda m: warn(m[1]),
        ),
        r(
            r"^migrate: schema (\d+) -> (\d+) \(dry run\)$",
            lambda m: info(f"schema {m[1]} → {m[2]}"),
        ),
        r(r"^migrate: schema \d+ -> \d+$", lambda m: None),
        r(
            r"^migrate: now at schema (\d+) \(backup (.+)\)$",
            lambda m: ok("Migrate", f"schema {m[1]}, backup kept"),
        ),
        r(r"^vault: (.+) migrated to schema (\d+)$", lambda m: ok("Vault", f"schema {m[2]}")),
        r(r"^migrate: the vault has (clean-ups waiting):$", lambda m: warn(m[1])),
        r(r"^migrate: (.+) \((juno migrate --\w+)\)$", lambda m: f"    {m[1]} {dim(m[2])}"),
        r(r"^migrate: left as is; run later: ", lambda m: None),
        r(r"^migrate: (juno migrate --\w+ stopped .+)$", lambda m: warn(m[1])),
        r(r"^Juno: (.+)$", lambda m: f"  {red('✗')} {m[1]}"),
        r(r"^  ", lambda m: dim(m.string)),
    ]


RULES = _rules()


def render(plain: str) -> str | None:
    """The fancy line for a plain message; None hides it (the summary covers it)."""
    for pattern, fn in RULES:
        found = pattern.search(plain)
        if found:
            return fn(found)
    head, sep, rest = plain.partition(": ")
    return f"  {dim('·')} {head}{sep}{dim(rest)}" if sep else f"  {dim('·')} {plain}"


def say(plain: str) -> None:
    if not fancy():
        print(plain)
        return
    line = render(plain)
    if line is not None:
        print(line)


def ask(question: str) -> str:
    """The prompt `input()` shows. Plain, the question is returned unchanged."""
    if not fancy():
        return question
    text = question.rstrip()
    found = re.search(r"\s*(\[[^\]]*\]:?)$", text)
    choice = found[1].rstrip(":") if found else ""
    body = text[: found.start()] if found else text
    main, mark, hint = body.partition("? ")
    head = main + mark.strip() if mark else body
    parts = [accent("?"), bold(head), *([dim(choice)] if choice else [])]
    if hint.strip():
        lines = ["  " + " ".join(parts), "    " + dim(hint.strip()), "    " + accent(CHEVRON) + " "]
        return "\n".join(lines)
    return "  " + " ".join([*parts, accent(CHEVRON)]) + " "


@contextlib.contextmanager
def spinner(label: str) -> Iterator[None]:
    if not fancy():
        yield
        return
    stop = threading.Event()

    def spin() -> None:
        for frame in itertools.cycle(SPINNER):
            if stop.is_set():
                break
            sys.stdout.write(f"\r  {accent(frame)} {label}")
            sys.stdout.flush()
            time.sleep(0.08)

    thread = threading.Thread(target=spin, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
        sys.stdout.write("\r\033[2K")
        sys.stdout.flush()


def run_claude(argv: Sequence[str]) -> tuple[bool, str]:
    """Run one `claude` command (argv list, no shell). Patched in tests."""
    try:
        done = subprocess.run(
            list(argv), capture_output=True, text=True, timeout=INSTALL_TIMEOUT, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, str(error)
    text = (done.stdout + done.stderr).strip()
    return done.returncode == 0, text.splitlines()[-1] if text else ""


def claude_on_path() -> bool:
    return shutil.which("claude") is not None


def summary(rows: Sequence[tuple[str, str, bool]], next_steps: Sequence[str]) -> None:
    """A rounded box: one row per feature (label, value, on), then the next steps."""
    lines = [f"{label.ljust(LABEL_WIDTH)} {value}" for label, value, _ in rows]
    width = max([len(line) for line in lines] + [30]) + 4
    print()
    print("  " + dim("╭" + "─" * width + "╮"))
    for (label, value, on), _ in zip(rows, lines, strict=True):
        mark = green("●") if on else dim("○")
        text = f"{label.ljust(LABEL_WIDTH)} {value if on else dim(value)}"
        pad = width - 4 - len(f"{label.ljust(LABEL_WIDTH)} {value}")
        print("  " + dim("│") + f" {mark} {text}{' ' * pad} " + dim("│"))
    print("  " + dim("╰" + "─" * width + "╯"))
    print()
    for step in next_steps:
        print(f"  {accent('→')} {step}")
    print()
