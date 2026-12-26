"""The script for a procedure's fixed steps (#133): which steps qualify, and its text.

A step can be scripted when it is one backticked command that needs no shell and is known to look,
check or build (`core/cmdlocal.py`), with no word around it that asks for a decision. At least
`LEAST` such steps in a row, each run in the same way in the last `RUNS` clean runs, make the
procedure scriptable. "The same way" is the step's own command with any value for its
`<placeholders>`; a run stores only a hash of that command (`fixed` in its row).

The text is a pure function of the steps. That is the check of a stored script too: it is good
when Juno would write the very same bytes for the steps as they are now, so an edited step, a
changed file or a forged sha never reaches the skill folder.
"""

import re
import shlex
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

from juno.core import cmdlocal, cmdseq, procmatch, procrun, skillfmt

LEAST, RUNS = 3, 3
MANY = 50  # ways to give the arguments their values that are followed
Part = tuple[str, str]  # literal text, or "" and the name of the argument that stands there
Token = tuple[Part, ...]

# The words before a scripted command. A list of the words that make a step a decision ("after
# sign-off", "onay verirse") never ends, so this is the list of those that do not.
LABEL = frozenset(
    "a an and build check checks checksum code compare compile count diff do execute file files "
    "find format get hash it its last length lines lint list measure of old one page print project "
    "run same show size status sum test tests the them these this type typecheck types up verify "
    "version with".split()
)
LABEL_RE = re.compile(r"((?:[A-Za-z]+ ){0,4}[A-Za-z]+)(?::? )", re.A)
STAND_IN = "\ue000{}\ue001"
STAND_IN_RE = re.compile("\ue000(.*?)\ue001")
RESERVED = frozenset({"h", "help"})
LIMIT = 600  # seconds one command of a script may take


class Fixed(NamedTuple):
    """A step's command: its tokens with the arguments in place, and the argument names."""

    tokens: tuple[Token, ...]
    names: tuple[str, ...]


class Span(NamedTuple):
    first: int  # step numbers, from 1
    last: int
    commands: tuple[Fixed, ...]


def argument(placeholder: str) -> str:
    """`<Page file>` -> `page-file`."""
    return re.sub(r"[^a-z0-9]+", "-", placeholder.casefold()).strip("-")


def command_of(step: str) -> Fixed | None:
    """The one command of the step, whatever it does; None when it has none or several, or when
    the command needs a shell."""
    codes = procmatch.CODE_RE.findall(step)
    if len(codes) != 1 or "\n" in step or re.search("[\ue000\ue001]", step):
        return None
    marked = procmatch.PLACEHOLDER_RE.sub(lambda m: STAND_IN.format(argument(m.group())), codes[0])
    tokens = []
    for token in cmdlocal.simple(marked):
        parts = [("", t) if n % 2 else (t, "") for n, t in enumerate(STAND_IN_RE.split(token))]
        tokens.append(tuple(p for p in parts if p != ("", "")))
    names = tuple(dict.fromkeys(name for token in tokens for _, name in token if name))
    if not tokens or RESERVED & set(names) or any(name for _, name in tokens[0]):
        return None
    if any(option_from_value(t) for t in tokens):
        return None
    return Fixed(tuple(tokens), names)


def option_from_value(token: Token) -> bool:
    """`-<what>` lets the value choose the option; `--size=<n>` does not."""
    text = token[0][0] if token else ""
    return text.startswith("-") and len(token) > 1 and "=" not in text


def steps_of(body: str) -> list[str]:
    """The numbered steps, each with the lines that belong to it: all up to the next step, and
    after the last one those that follow directly or are indented. A step with such lines is never
    scripted: they may hold a condition ("over 2 MB, stop and ask") for the steps below it."""
    steps = procrun.steps_of(body)
    found = procrun.STEPS_RE.search(body)
    number, open_ = 0, False
    for line in (found.group(1) if found else body).split("\n"):
        if procrun.STEP_RE.match(line):
            number, open_ = number + 1, True
        elif not line.strip():
            open_ = False
        elif number and (number < len(steps) or open_ or line[0].isspace()):
            steps[number - 1] += "\n" + line
    return steps


def bare(step: str) -> bool:
    """The step is only its command, or a label of plain words and the command: nothing after
    it, no number, no punctuation but the label's colon, no word that is not on the list."""
    before, _, after = procmatch.CODE_RE.sub("\0", step.strip()).partition("\0")
    label = LABEL_RE.fullmatch(before)
    words = label.group(1).casefold().split() if label else []
    return after in ("", ".") and (not before or (bool(words) and set(words) <= LABEL))


def held(step: str) -> str:
    """Why this step stays in the skill text; "" when a script may run it."""
    found = command_of(step)
    if "\n" in step:
        return "it has more lines than its command"
    if found is None:
        return "it is not one backticked command that runs without a shell"
    if not all(cmdlocal.allowed([sample(t, x) for t in found.tokens]) for x in ("x", "x/x")):
        return "its command is not known to only look, check or build"
    if not bare(step):
        return "its text says more than a plain label before the command"
    return ""


def sample(token: Token, value: str = "x") -> str:
    return "".join(text or value for text, _ in token)


def mark(fixed: Fixed) -> str:
    """The command as a run's row keeps it."""
    return skillfmt.sha(repr(fixed.tokens))[:12]


# what a run may look like


# From here on a part may run somewhere else, with other settings, or only sometimes.
MOVES = (
    cmdseq.SHELL_WORDS
    | cmdseq.LEADS
    | {
        *("cd", "pushd", "popd", "export", "source", ".", "eval", "exec", "alias", "unset", "trap"),
    }
)


def plain_parts(command: str) -> list[list[str]]:
    """The arguments of each part that ran like a step on its own: those of the last `&&` chain,
    since the exit code of whatever stands before a `;` or in a pipe was not seen. None when any
    part is no simple command (`(cd web`, `make lint || true`) or changes where or how the next
    ones run."""
    out: list[list[str]] = []
    quote, start = "", 0
    ends: list[tuple[str, bool]] = []
    for i, char in enumerate(command):
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char in ";\n" or command.startswith("&&", i):
            ends.append((command[start:i], char == "&"))
            start = i + (2 if char == "&" else 1)
    ends.append((command[start:], True))
    while ends and not ends[-1][0].strip():
        ends.pop()  # a trailing `;` or line end hides nothing
    for n, (part, chained) in enumerate(ends):
        argv = cmdlocal.simple(re.sub(r"\s2>&1\s*$", "", part).strip())
        if part.strip() and (not argv or argv[0] in MOVES):
            return []
        out += [argv] if argv else []
        if not chained and n < len(ends) - 1:
            out = []
    return out


def bound(fixed: Fixed, argv: Sequence[str]) -> dict[str, str] | None:
    """The value of each argument when `argv` is the step's command, one value per name."""
    if len(argv) != len(fixed.tokens):
        return None
    group = {name: f"a{n}" for n, name in enumerate(fixed.names)}
    seen: set[str] = set()
    rows = []
    for token in fixed.tokens:
        row = ""
        for text, name in token:
            row += (
                re.escape(text)
                if text
                else (f"(?P={group[name]})" if name in seen else f"(?P<{group[name]}>[^\0]+)")
            )
            seen |= {name} if name else set()
        rows.append(row)
    match = re.fullmatch("\0".join(rows), "\0".join(argv), re.S)
    return {name: match[g] for name, g in group.items()} if match else None


def fits(fixed: Fixed, command: str) -> bool:
    return any(bound(fixed, argv) is not None for argv in plain_parts(command))


def fixed_marks(steps: Sequence[str], commands: Sequence[tuple[str, bool]]) -> list[str]:
    """The marks of the steps some command (as typed, failed) of the run ran as they are. A name
    must have one value in all of them: when it had two, a script with one argument would do
    something else, and only the steps without arguments count."""
    ran = [argv for raw, failed in commands if not failed for argv in plain_parts(raw)]
    found = [f for f in (command_of(s) for s in steps if not held(s)) if f]
    values = {f: [v for argv in ran if (v := bound(f, argv)) is not None] for f in found}
    matched = [f for f in values if values[f]]
    if not agree([values[f] for f in matched]):
        matched = [f for f in matched if not f.names]
    return sorted({mark(f) for f in matched})


def agree(choices: Sequence[Sequence[Mapping[str, str]]]) -> bool:
    """One of each can be picked so that no name has two values."""
    count = Counter(name for rows in choices for name in (rows[0] if rows else ()))
    shared = [
        list(dict.fromkeys(tuple((n, v) for n, v in r.items() if count[n] > 1) for r in rows))
        for rows in choices
    ]
    open_: set[tuple[tuple[str, str], ...]] = {()}  # what the steps so far can agree on
    for rows in shared:
        open_ = {
            tuple(sorted({**dict(taken), **dict(row)}.items()))
            for taken in open_
            for row in rows[-MANY:]
            if all(dict(taken).get(name, value) == value for name, value in row)
        }
        open_ = set(sorted(open_)[:MANY])
    return bool(open_)


# which steps


def windows(steps: Sequence[str]) -> list[Span]:
    """Every run of `LEAST` or more steps in a row that a script may take, longest first."""
    found = [None if held(s) else command_of(s) for s in steps]
    out = []
    for size in range(len(steps), LEAST - 1, -1):
        for i in range(len(steps) - size + 1):
            some = [f for f in found[i : i + size] if f]
            if len(some) == size:
                out.append(Span(i + 1, i + size, tuple(some)))
    return out


def recorded(runs: Sequence[Mapping[str, Any]]) -> list[set[str]]:
    """The marks of the last `RUNS` clean runs that have some."""
    clean = [
        r[procrun.FIXED]
        for r in runs
        if r.get("outcome") == "ok" and isinstance(r.get(procrun.FIXED), list)
    ]
    return [{str(m) for m in marks} for marks in clean[-RUNS:]]


def scriptable(steps: Sequence[str], runs: Sequence[Mapping[str, Any]]) -> Span | None:
    """The longest steps in a row that ran the same way in the last clean runs."""
    seen = recorded(runs)
    if len(seen) < RUNS:
        return None
    every = set.intersection(*seen)
    return next((w for w in windows(steps) if {mark(f) for f in w.commands} <= every), None)


def names_of(span: Span) -> list[str]:
    return list(dict.fromkeys(name for f in span.commands for name in f.names))


def written_for(steps: Sequence[str], sha: str) -> Span | None:
    """The steps the script with this sha was written for, as they are now."""
    return next((w for w in windows(steps) if skillfmt.sha(text_of(w)) == sha), None)


# the text

HEAD = '''"""The fixed steps of a procedure as one command. Written by Juno from the procedure:
change its steps, never this file.

Prints one JSON object. `ok` is true when every command exited with 0. Otherwise the exit code is
1, `reason` says why, and `command` is the number of the command that stopped it. No command runs
in a shell, and an argument is never read as an option.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys

OUTSIDE = re.compile(r"PATTERN")
LIMIT = SECONDS  # for one command
TAIL = 2000  # characters of a command's output that are shown


def commands(value):
    return [
'''
BODY = """    ]


def end(ok, **more):
    print(json.dumps({"ok": ok, **more}))
    sys.exit(0 if ok else 1)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        end(False, reason="bad arguments", detail=message)


def outside(argument):
    return OUTSIDE.search(argument) or OUTSIDE.search(argument.partition("=")[2])


def main():
    parser = Parser(allow_abbrev=False)
    for name in ARGUMENTS:
        parser.add_argument("--" + name, required=True)
    value = {name.replace("_", "-"): given for name, given in vars(parser.parse_args()).items()}
    for name, given in value.items():
        if not given or given[0] == "-" or "\\0" in given or outside(given):
            detail = "--" + name + " is empty, an option, a file of options, an address, a device"
            end(False, reason="bad arguments", detail=detail + " or a path through `..`")
    todo = commands(value)
    for argv in todo:
        words = ("true", "false") if argv[0].endswith("tsc") else ()
        for argument in argv[1:]:
            if outside(argument) or argument.lower() in words:
                end(False, reason="bad arguments", detail="not taken: " + argument)
    for argv in todo:
        if shutil.which(argv[0]) is None:
            end(False, reason="missing tool: " + argv[0])
    shown = []
    for number, argv in enumerate(todo, 1):
        try:
            done = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=LIMIT,
            )
        except subprocess.TimeoutExpired:
            reason = "command {} ran longer than {} seconds".format(number, LIMIT)
            end(False, reason=reason, command=number, argv=argv)
        except OSError as error:
            reason = "command {} could not start".format(number)
            end(False, reason=reason, command=number, argv=argv, detail=str(error))
        text = done.stdout.decode("utf-8", "replace")[-TAIL:]
        if done.returncode != 0:
            reason = "command {} exited with {}".format(number, done.returncode)
            end(False, reason=reason, command=number, argv=argv, output=text)
        shown.append(text)
    end(True, output=shown)


if __name__ == "__main__":
    main()
"""


def literal(token: Token) -> str:
    return " + ".join(repr(text) if text else f"value[{name!r}]" for text, name in token)


def text_of(span: Span) -> str:
    rows = [f"        [{', '.join(map(literal, f.tokens))}],\n" for f in span.commands]
    head = HEAD.replace("PATTERN", cmdlocal.OUTSIDE_RE.pattern).replace("SECONDS", str(LIMIT))
    return head + "".join(rows) + BODY.replace("ARGUMENTS", repr(names_of(span)))


FOLDER = "scripts"
OWN_RE = re.compile(rf"(?:juno-[\w-]+|\$\{{CLAUDE_SKILL_DIR\}})/{FOLDER}/[\w-]+\.py")


def call(span: Span, folder: str, slug: str) -> str:
    """The command line of the script, with the arguments as placeholders."""
    given = "".join(f' --{name} "<{name}>"' for name in names_of(span))
    return f'python3 "{folder}/{FOLDER}/{slug}.py"{given}'


def step_line(span: Span, slug: str) -> str:
    """What the skill says before the scripted steps. The folder is a variable that Claude Code
    fills in when it loads a skill."""
    return (
        f"{span.first}. Steps {span.first} to {span.last} run as one command: "
        f"`{call(span, '${CLAUDE_SKILL_DIR}', slug)}`. It prints one JSON object. When `ok` is "
        f"false, `reason` says why and `command` which one stopped it (1 is step {span.first}): "
        "fix the cause, then run that step and the ones after it by hand. These are the steps "
        "it runs, not to be run a second time:"
    )


def in_skill(body: str, span: Span, slug: str) -> str:
    """The procedure's body with the call of the script before the scripted steps, which stay word
    for word as a list under it. The others keep their numbers."""
    found = procrun.STEPS_RE.search(body)
    start, end = found.span(1) if found else (0, len(body))
    out, number = [], 0
    for line in body[start:end].split("\n"):
        number += procrun.STEP_RE.match(line) is not None
        step = procrun.STEP_RE.match(line)
        if not step or not span.first <= number <= span.last:
            out.append(line)
            continue
        if number == span.first:
            out.append(step_line(span, slug))
        out.append(f"   - step {number}: {step.group(1)}")
    return body[:start] + "\n".join(out) + body[end:]


# what a run of it said

REASON_RE = re.compile(
    r"bad arguments|missing tool: [\w./+-]{1,60}"
    r"|command (?P<number>\d{1,2}) (?:could not start|exited with -?\d{1,4}"
    r"|ran longer than \d{1,5} seconds)"
)

NO_ANSWER = "no answer"


class Said(NamedTuple):
    ok: bool
    reason: str = ""
    command: int = 0  # the number of the command that stopped it, 0 when none started


def said(output: str, failed: bool) -> Said:
    """The JSON object a script printed, also when a formatter spread it over lines. Only the
    reasons Juno writes are kept."""
    if not failed and re.search(r'^\{\s*"ok":\s*true\b', output, re.M):
        return Said(True)
    found = re.search(r'^\{\s*"ok":\s*false,\s*"reason":\s*"([^"\\]*)"', output, re.M)
    match = REASON_RE.fullmatch(found.group(1)) if found else None
    if match is None:
        return Said(False, NO_ANSWER)
    return Said(False, match.group(), int(match["number"] or 0))


def stuck(rows: Sequence[Mapping[str, Any]], sha: str) -> bool:
    """The last two runs of this very script that gave an answer stopped for the same reason."""
    last = [r for r in rows if r.get("sha") == sha and r.get("reason") != NO_ANSWER][-2:]
    reasons = {r.get("reason") for r in last}
    return len(last) == 2 and len(reasons) == 1 and not any(r.get("ok") for r in last)


def called(raw: str, folder: str, slug: str) -> bool:
    """`raw` runs the script in the skill folder `folder` of this procedure (`cat` does not)."""
    path = re.escape(f"/{folder}/{FOLDER}/{slug}.py")
    return (
        re.search(rf"(?:^|[;&|\n])\s*[\w./-]*python[\d.]*\s+[\"']?[^\"'\n;&|]*{path}(?![\w.])", raw)
        is not None
    )


def typed(fixed: Fixed) -> str:
    """The command as it would be typed, with a stand-in for each argument."""
    return shlex.join(sample(t) for t in fixed.tokens)
