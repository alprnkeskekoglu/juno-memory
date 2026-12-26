"""Which commands a script may run without anybody looking at each one (#133).

An allow rule, not a list of dangerous words: only a program known to look, check or build passes,
and one that builds or checks only with options known here, since many of them load code or write
where they are told to (`--plugin`, `--init-hook`, `-o`). Everything else, known to be harmful or
just unknown (`python tool.py` may upload anything), stays a step of the skill text, where the
user's permission prompt and the model's judgment meet it.

Three things rest on trust: a runner's target (`make lint`) is taken by its name, a project's
tests and tool settings may do what they like, and a build may fetch its dependencies. A formatter
rewrites files, as it does by hand. The user reads the draft.
"""

import re
import shlex
from collections.abc import Sequence

from juno.core import cmdflags, cmdseq

# Programs that only look, with any option but these: they run a program, write or never end.
LOOK: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(
        "cat cksum cmp diff du ffprobe grep head jq ls md5 md5sum mediainfo sha1sum sha256sum "
        "sha512sum shasum stat test wc".split(),
        (),
    ),
    "file": ("-C", "--compile"),
    "find": ("-delete", "-exec", "-ok", "-fprint", "-fls"),
    "rg": ("--pre", "--hostname-bin"),
    "tail": ("-f", "-F", "--follow", "--retry"),
}
TARGETS = frozenset(
    "build check compile fmt format lint test tests typecheck type-check types unit".split()
)
MAKES = frozenset({"make", "gmake", "just"})
RUNS = frozenset({"npm", "pnpm", "yarn", "bun"})  # `npm run <target>`
# Programs that check or build: the first words after them that are allowed, () for any.
TOOLS: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(
        "black compileall eslint flake8 jest json.tool mypy prettier pylint pyright pytest "
        "shellcheck stylelint tsc unittest vitest".split(),
        (),
    ),
    "cargo": ("build", "check", "clippy", "fmt", "test"),
    "git": ("blame", "describe", "diff", "log", "ls-files", "rev-parse", "show", "status"),
    "go": ("build", "fmt", "test", "vet"),
    "openssl": ("dgst",),
    "ruff": ("check", "format"),
}
MODULES = frozenset("compileall json.tool mypy pytest ruff unittest".split())  # `python -m`
COMMON = frozenset(
    "-- -k -q -s -v -vv -x --all --all-features --all-targets --check --color --diff --durations "
    "--fix --frozen --line-length --locked --maxfail --no-cache --no-color --noEmit --offline "
    "--output-format --quiet --release --silent --strict --tb --verbose --workspace --write".split()
)
OPTIONS: dict[str, frozenset[str]] = {  # instead of COMMON
    "git": frozenset(
        "-- -b -n -p -q -s -w --abbrev --abbrev-ref --all --always --cached --check --color "
        "--dirty --exit-code --format --name-only --name-status --no-color --numstat --oneline "
        "--porcelain --quiet --short --shortstat --show-toplevel --since --staged --stat "
        "--tags --until".split()
    ),
    "go": frozenset("-count -race -short -v".split()),
    "openssl": frozenset("-hex -md5 -r -sha1 -sha256 -sha384 -sha512".split()),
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
    if name in LOOK:
        return not any(has_flag(a, flag) for a in rest for flag in LOOK[name])
    if name in MAKES:  # bare targets only: `-E`, `--justfile` and `SHELL=x` run anything
        targets = [a for a in rest if not re.fullmatch(r"-[ks]|-j\d*", a)]
        return bool(targets) and set(targets) <= TARGETS
    if name in RUNS:  # nothing after the target: `-- --publish` goes on to the project's script
        return rest == ["test"] or (len(rest) == 2 and rest[0] == "run" and rest[1] in TARGETS)
    if re.fullmatch(r"python[\d.]*", name):
        if len(rest) < 2 or rest[0] != "-m" or rest[1] not in MODULES:
            return False
        name, rest = rest[1], rest[2:]
    if name not in TOOLS or (TOOLS[name] and rest[:1] not in [[w] for w in TOOLS[name]]):
        return False
    known = OPTIONS.get(name, COMMON)
    options = [a.partition("=")[0] for a in rest if a.startswith("-")]
    if any(o not in known and not re.fullmatch(r"-\d+", o) for o in options):
        return False
    return name != "json.tool" or len(rest) - len(options) == 1  # it writes to a second file


def has_flag(arg: str, flag: str) -> bool:
    """`-C` is in `-C`, `-Cweb` and `-sC`; `--output` in `--output=x` and, shortened, `--outp`."""
    if len(flag) == 2:
        return arg[:1] == "-" and arg[:2] != "--" and flag[1] in arg[1:]
    short = arg.partition("=")[0]
    return arg.startswith(flag) or (len(short) > 2 and short[:2] == "--" and flag.startswith(short))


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
