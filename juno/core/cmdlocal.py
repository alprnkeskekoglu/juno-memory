"""Which commands a script may run without anybody looking at each one (#133).

An allow rule, not a list of dangerous words: only a command known to read, check or build on this
machine, with the same result when it runs again, passes. Everything else, known to be harmful or
just unknown (`python tool.py` may upload anything), stays a step of the skill text, where the
user's permission prompt and the model's judgment meet it.

Two things rest on a convention and not on knowledge: a runner's target (`make lint`) is trusted
by its name, and a project's test run may do whatever its tests do. The user reads the draft.
"""

import re
import shlex
from collections.abc import Sequence

from juno.core import cmdflags, cmdseq

ANY = frozenset({"*"})  # every use of it, but for the flags in DENIED
TARGETS = frozenset(
    "build check compile fmt format lint test tests typecheck type-check types unit".split()
)
# program -> the first words after it that are allowed
LOCAL: dict[str, frozenset[str]] = {
    **dict.fromkeys(
        "cat cmp diff du file grep head jq ls md5 md5sum cksum rg sha1sum sha256sum sha512sum "
        "shasum stat tail test wc ffprobe mediainfo "
        "black eslint flake8 jest mypy pylint pyright pytest shellcheck stylelint tsc "
        "vitest".split(),
        ANY,
    ),
    "cargo": frozenset({"build", "check", "clippy", "fmt", "test"}),
    "find": ANY,
    "git": frozenset(
        {"blame", "describe", "diff", "log", "ls-files", "rev-parse", "show", "status"}
    ),
    "go": frozenset({"build", "fmt", "test", "vet"}),
    "openssl": frozenset({"dgst"}),
    "prettier": ANY,
    "ruff": frozenset({"check", "format"}),
    **dict.fromkeys(("make", "gmake", "just"), TARGETS),
    **dict.fromkeys(("npm", "pnpm", "yarn", "bun"), frozenset({"test"})),
}
RUNS = frozenset({"npm", "pnpm", "yarn", "bun"})  # `npm run <target>`
MODULES = frozenset({"compileall", "json.tool", "mypy", "pytest", "ruff", "unittest"})
# Flags that make an allowed program run another one, or write where it is told to.
DENIED = {
    "cargo": ("--config",),
    "jest": ("--watch",),
    "mypy": ("--install-types", "--python-executable"),
    "pytest": ("--pastebin",),  # uploads
    "tsc": ("-w", "--watch"),
    "vitest": ("--watch",),
    "find": ("-delete", "-exec", "-ok", "-fprint", "-fls"),
    "git": ("--output", "--ext-diff", "--textconv", "-O", "--open-files-in-pager"),
    "rg": ("--pre", "--hostname-bin"),
    "go": ("-exec", "--exec", "-toolexec", "--toolexec"),
    "tail": ("-f", "-F", "--follow"),  # never ends
    "file": ("-C", "--compile"),
    "make": ("-C", "-f", "-I", "--include-dir", "--directory", "--file", "--makefile", "--eval"),
}
FOLDERS = (".venv/bin/", "venv/bin/", "node_modules/.bin/")  # where a project keeps its tools
REMOTE_RE = re.compile(r"://|^[\w.-]+@[\w.-]+:|^/dev/(?:tcp|udp)/")


def program(token: str) -> str:
    """The name of a program found on the PATH or in a project's tool folder. `./lint` is some
    script, whatever it is called."""
    token = token.removeprefix("./") if token.removeprefix("./").startswith(FOLDERS) else token
    for folder in FOLDERS:
        token = token.removeprefix(folder)
    return token if cmdseq.NAME_RE.match(token) else ""


def allowed(argv: Sequence[str]) -> bool:
    """`argv` as the program gets it. No prefix is taken off: `env X=1 make lint`, `sudo` and
    `npx` are other programs."""
    name = program(argv[0]) if argv else ""
    rest = list(argv[1:])
    if cmdflags.of(argv).force or any(REMOTE_RE.search(a) for a in rest):
        return False
    if re.fullmatch(r"python[\d.]*", name):
        if len(rest) < 2 or rest[0] != "-m" or rest[1] not in MODULES:
            return False
        name, rest = rest[1], rest[2:]
        if name not in LOCAL:
            return True
    denied = DENIED.get("make" if name in ("gmake", "just") else name, ())
    if any(has_flag(a, flag) for a in rest for flag in denied):
        return False
    words = LOCAL.get(name)
    if words is None or words is ANY:
        return words is ANY
    if name in RUNS:  # nothing after the target: `-- --publish` goes on to the project's script
        return rest == ["test"] or (len(rest) == 2 and rest[0] == "run" and rest[1] in TARGETS)
    if words is TARGETS:  # every target it is given, not only the first
        targets = [a for a in rest if not a.startswith("-") and not cmdseq.ENV_RE.match(a)]
        return bool(targets) and set(targets) <= TARGETS and plain(rest)
    return rest[:1] != [] and rest[0] in words


def has_flag(arg: str, flag: str) -> bool:
    """`-C` is in `-C`, `-Cweb` and `-sC`; `--output` in `--output=x` and, shortened, `--outp`."""
    if len(flag) == 2:
        return arg[:1] == "-" and arg[:2] != "--" and flag[1] in arg[1:]
    short = arg.partition("=")[0]
    return arg.startswith(flag) or (len(short) > 2 and short[:2] == "--" and flag.startswith(short))


def plain(args: Sequence[str]) -> bool:
    """No `VAR=x`, which can turn a harmless target into any command."""
    return not any(cmdseq.ENV_RE.match(a) for a in args)


SHELL = frozenset("|&;<>$`*?[]{}()\\\n\r!#")


def simple(code: str) -> list[str]:
    """The arguments of one command that needs no shell; [] for a pipe, a redirect, `&&`, a glob,
    a variable, `$(...)`, `~`, `X=1` before the program, or quotes that do not close."""
    quote = ""
    for char in code:
        if quote:
            if char == quote:
                quote = ""
            elif quote == '"' and char in "$`\\":
                return []
        elif char in "'\"":
            quote = char
        elif char in SHELL:
            return []
    try:
        found = shlex.split(code)
    except ValueError:
        return []
    if not found or cmdseq.ENV_RE.match(found[0]) or any(t.startswith("~") for t in found):
        return []
    return found
