import re
from collections.abc import Iterable

from juno.core import fold

FENCE_RE = re.compile(
    r"^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]*\1[ \t]*$|\Z)", re.MULTILINE | re.DOTALL
)
PASTE_MARK_RE = re.compile(r"\[Pasted text[^\]]*\]|\[Image #\d+\]")
PASTED_CONTENT_RE = re.compile(r"<pasted_content\b[^>]*>.*?(?:</pasted_content>|\Z)", re.DOTALL)
LOG_LINE_RE = re.compile(
    r"^\s*(?:\[?\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}|\[?\d{2}:\d{2}:\d{2}[.,\]]|"
    r"(?:ERROR|WARN|WARNING|INFO|DEBUG|TRACE|FATAL)\b[:\] ]|Traceback \(most recent|"
    r"File \".*\", line \d+|at [\w$.<>]+\(.*\)\s*$|\w+(?:Error|Exception): )"
)
UNTRUSTED_TAGS = ("agent-message", "task-notification", "cross-session-message", "teammate-message")
PASSIVE_TAGS = (
    "system-reminder",
    "local-command-stdout",
    "local-command-stderr",
    "local-command-caveat",
    "command-name",
    "command-message",
    "command-args",
    "bash-input",
    "bash-stdout",
    "bash-stderr",
    "user-prompt-submit-hook",
)
FRAME_TAG_RE = re.compile(
    r"<(/?\s*(?:" + "|".join(UNTRUSTED_TAGS + PASSIVE_TAGS) + r")(?![\w-]))", re.I
)
BLOCK_OPEN_RE = re.compile(r"<(" + "|".join(UNTRUSTED_TAGS + PASSIVE_TAGS) + r")(?=[\s>/])[^>]*>")
LINE_MARKERS = (
    "another claude session sent a message:",
    "[subagent hand-back]",
    "[system notification",
)
USER_WRAPPER_RE = re.compile(
    r"\s*the user sent a new message while you were working\s*:[ \t]*", re.I
)
WRAPPER_TAIL_RE = re.compile(r"^[ \t]*important:", re.I | re.MULTILINE)
COMMAND_RE = re.compile(r"/[A-Za-z][\w.:-]*(?=[ \t]|$)")
NOSAVE = "[nosave]"
CODE_SPAN_RE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)", re.DOTALL)
NOSAVE_TOKEN_RE = re.compile(r"""[("'*>]*\[nosave\][.,;:!?)"'*]*""", re.I)


def strip_pastes(prompt: str | None) -> str:
    text = FENCE_RE.sub("", PASTED_CONTENT_RE.sub("", prompt or ""))
    text = PASTE_MARK_RE.sub("", text)
    return "\n".join(line for line in text.splitlines() if not LOG_LINE_RE.match(line)).strip()


def has_paste(prompt: str) -> bool:
    """`strip_pastes` leaves something out of it."""
    return "".join(prompt.split()) != "".join(strip_pastes(prompt).split())


QUOTE_NOT_TYPED = (
    "quote is not a verbatim part of any prompt typed or AskUserQuestion answer chosen "
    "in this segment"
)
QUOTE_IN_PASTE = (
    "quote is inside pasted text (a paste, fenced code or log lines), which never counts; "
    "quote words the user typed"
)


def pasted_only(own: str, quote: str, preset: str) -> bool:
    """True when the folded quote stands in the user's text `own` only thanks to what
    `strip_pastes` removes: it is there before the stripping and gone after it."""
    wanted = fold.fold(quote, preset)
    return (
        bool(wanted)
        and wanted in fold.fold(own, preset)
        and wanted not in fold.fold(strip_pastes(own), preset)
    )


def quote_miss(quote: str, owns: Iterable[str], preset: str) -> str:
    """The reason a quote matched no quote source; it never repeats the pasted text."""
    if any(pasted_only(own, quote, preset) for own in owns):
        return QUOTE_IN_PASTE
    return QUOTE_NOT_TYPED


SKILL_RE = re.compile(
    r"^\s*/juno-([a-z0-9][a-z0-9-]{0,79})(?![\w-])|<command-name>\s*/?juno-([a-z0-9][a-z0-9-]{0,79})\s*</command-name>"
)


def invoked_skill(prompt: object) -> str:
    """The slug of a `/juno-<slug>` skill the user typed, or `""`."""
    found = SKILL_RE.search(prompt[:2000]) if isinstance(prompt, str) else None
    return (found.group(1) or found.group(2)) if found else ""


# Claude Code's own commands: they run no flow, so none of them leads one (#130). `/init`,
# `/review` and the like are left out: they are prompts, and the model works by them.
BUILTIN_COMMANDS = frozenset(
    """add-dir agents bashes btw bug chrome clear color compact config context copy cost desktop
    diff doctor effort exit export extra-usage fast feedback fork help hooks ide
    install-github-app install-slack-app keybindings login logout mcp memory mobile model
    output-style passes permissions plan plugin plugins privacy-settings quit release-notes
    reload-plugins remote-control remote-env rename reset resume rewind sandbox settings skills
    stats status statusline tasks terminal-setup theme undo upgrade usage vim voice""".split()
)
ROOT_DIRS = frozenset(
    "tmp var usr etc bin sbin opt home dev proc sys lib root srv mnt private".split()
)
# `apps/web:run-review` is a folder's own skill; only there does a name hold a `/`.
SKILL_NAME_RE = re.compile(r"(?=.{1,80}\Z)(?:\w[\w.-]*(?:/\w[\w.-]*)*:)?\w[\w.:-]*")
EXPANDED_RE = re.compile(r"<command-name>\s*/?(\w[\w:./-]{0,79})\s*</command-name>")
# Typed, a `/` or `.` needs the `:` of a folder's or plugin's skill: `/usr/bin` is a path.
TYPED_COMMAND_RE = re.compile(r"^\s*/((?:\w[\w./-]*:)?[A-Za-z][\w:-]*)(?=\s|$)")


def skill_name(raw: object) -> str:
    """A skill's name as the ledger keeps it: the first word, never its arguments."""
    word = (raw.split() or [""])[0].lstrip("/") if isinstance(raw, str) else ""
    return word if SKILL_NAME_RE.fullmatch(word) else ""


def typed_command(prompt: object) -> str:
    """The skill or custom command the user typed (`/name ...`, raw or in the slash-command
    wrapper), or `""`; not a command Claude Code answers itself, nor a path such as `/tmp`."""
    if not isinstance(prompt, str):
        return ""
    if name := expanded_command(prompt):
        return name
    found = TYPED_COMMAND_RE.search(prompt[:2000])
    name = found.group(1)[:80] if found else ""
    return "" if name.casefold() in BUILTIN_COMMANDS | ROOT_DIRS else name


def expanded_command(prompt: str) -> str:
    """The command in the wrapper Claude Code puts around one it knows, or `""`."""
    found = EXPANDED_RE.search(prompt[:2000])
    name = found.group(1) if found else ""
    return "" if name.casefold() in BUILTIN_COMMANDS else name


LEARN_RE = re.compile(
    r"^\s*/juno:learn(?![\w-])|<command-name>\s*/?juno:learn\s*</command-name>", re.I
)


def is_learn_command(prompt: object) -> bool:
    """The user typed `/juno:learn`, raw or in the slash-command wrapper (the wrapper makes the
    prompt synthetic, so it would never count as a typed prompt)."""
    return isinstance(prompt, str) and bool(LEARN_RE.search(prompt[:2000]))


def user_text(prompt: object) -> str:
    text = prompt if isinstance(prompt, str) else ""
    head = text.lstrip()
    if head.casefold().startswith(LINE_MARKERS) or BLOCK_OPEN_RE.match(head):
        return ""
    wrapper = USER_WRAPPER_RE.match(text)
    if not wrapper and not BLOCK_OPEN_RE.search(text):
        return text
    if wrapper:
        text = text[wrapper.end() :]
        tail = WRAPPER_TAIL_RE.search(text)
        text = text[: tail.start()] if tail else text
        if BLOCK_OPEN_RE.match(text.lstrip()):
            return ""
    out: list[str] = []
    pos = 0
    while True:
        found = BLOCK_OPEN_RE.search(text, pos)
        if not found:
            out.append(text[pos:])
            break
        out.append(text[pos : found.start()])
        close = text.find(f"</{found.group(1)}>", found.end())
        if close < 0 or found.group(1) in UNTRUSTED_TAGS:
            break
        pos = close + len(found.group(1)) + 3
    return "".join(out).strip()


def is_synthetic(prompt: object) -> bool:
    return isinstance(prompt, str) and bool(prompt.strip()) and not user_text(prompt)


def prose(own: str) -> str:
    """The typed words: pastes, paste markers, log lines, fenced code and code spans removed."""
    return CODE_SPAN_RE.sub(" ", strip_pastes(own))


def nosave_set(own: str) -> bool:
    """True when [nosave] (any case) is the first or the last word of the typed prose.

    Words are split on whitespace after `prose`. A word counts when it is the token
    alone, optionally wrapped in leading ( " ' * > and trailing . , ; : ! ? ) " ' *,
    so `[nosave].`, `([nosave])` and `**[nosave]**` count; `[nosave]s` and `x[nosave]`
    do not. A message that is only the token counts.
    """
    words = prose(own).split()
    return bool(words) and any(NOSAVE_TOKEN_RE.fullmatch(w) for w in (words[0], words[-1]))


def nosave_mentioned(own: str) -> bool:
    """True when the token stands anywhere in the typed prose (code and pastes excluded)."""
    return NOSAVE in prose(own).casefold()
