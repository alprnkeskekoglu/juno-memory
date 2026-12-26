"""Which commands a script may run without anybody looking at each one (#133).

An allow rule, not a list of dangerous words: a program that only looks, checks or builds, with
options that are each on its own list. An option gets on a list only when no value of it writes a
file, loads code, reads options from a file or connects. `-o`, `--output-format` (a reporter class
for one linter, a file for another), `--config` and `--plugin` are on none, and a program that
connects or logs on its own terms (media probes) is not here at all. Everything else, known to be
harmful or just unknown (`python tool.py` may upload anything), stays a step of the skill text,
where the user's permission prompt and the model's judgment meet it.

Three things rest on trust: a runner's target (`make lint`) is taken by its name, a project's
tests and tool settings may do what they like, and a build may fetch its dependencies. A formatter
rewrites files, as it does by hand. The user reads the draft.
"""

import re
import shlex
from collections.abc import Sequence

from juno.core import cmdflags, cmdseq

# program -> its options. A single letter stands for itself, for `-abc` and for `-n5`; a longer
# name for `-name` or `--name`, alone or with `=value`.
OPTIONS: dict[str, frozenset[str]] = {
    name: frozenset(options.split())
    for name, options in {
        # look
        "cat": "b e n s t v A E T",
        "cksum": "a",
        "cmp": "b l s",
        "diff": "a b B c i N q r s u U w y --brief --color --unified",
        "du": "a c d h k m s",
        "file": "b i I --brief --mime --mime-type",
        "find": "-a -empty -iname -maxdepth -mindepth -mtime -name -newer -not -o -path -print "
        "-print0 -size -type",
        "grep": "A B C E F G H L R c e h i l m n o q r s v w x --color --count --exclude "
        "--exclude-dir --include",
        "head": "c n q",
        "ls": "A F R S a d h l r t",
        "md5": "q r",
        "rg": "A B C F S c e g i l n o q s t v w x --count --files --glob --hidden --type",
        "shasum": "a b",
        "stat": "L c f x --format --printf",
        "tail": "c n q r",
        "test": "-d -e -eq -f -ge -gt -h -L -le -lt -n -ne -nt -ot -r -s -w -x -z",
        "wc": "L c l m w",
        **dict.fromkeys(("md5sum", "sha1sum", "sha256sum", "sha512sum"), "b t --tag"),
        # check and build
        "black": "l q v --check --diff --line-length --quiet --verbose",
        "cargo": "p q v --all --all-features --all-targets --check --frozen --lib --locked "
        "--no-default-features --offline --package --quiet --release --tests --verbose "
        "--workspace",
        "compileall": "q",
        "eslint": "--color --ext --fix --max-warnings --no-color --quiet",
        "flake8": "q v --count --ignore --max-line-length --select --statistics",
        "git": "b n p q s w --abbrev --abbrev-ref --all --always --cached --check --color --dirty "
        "--exit-code --format --name-only --name-status --no-color --numstat --oneline "
        "--porcelain --quiet --short --shortstat --show-toplevel --since --staged --stat "
        "--tags --until --",
        "go": "-count -race -run -short -v",
        "jest": "i t --bail --ci --runInBand --silent --verbose",
        "json.tool": "--compact --indent --sort-keys",
        "make": "j k s",
        "mypy": "p v --ignore-missing-imports --no-incremental --pretty --python-version "
        "--show-error-codes --strict",
        "openssl": "-hex -md5 -r -sha1 -sha256 -sha384 -sha512",
        "prettier": "c l w --check --list-different --write",
        "pytest": "q s v x --co --color --collect-only --durations --exitfirst --ff --lf "
        "--maxfail --quiet --tb --verbose",
        "ruff": "q v --check --diff --exit-zero --fix --ignore --line-length --no-cache --preview "
        "--quiet --select --statistics --verbose",
        "shellcheck": "S a e s x --severity",
        "tsc": "--noEmit --pretty --skipLibCheck --strict",
        "unittest": "b c f q v",
        "vitest": "t --bail --silent",
    }.items()
}
FIRST = {  # the first word after the program must be one of these
    "cargo": ("build", "check", "clippy", "fmt", "test"),
    "git": ("blame", "describe", "diff", "log", "ls-files", "rev-parse", "show", "status"),
    "go": ("build", "fmt", "test", "vet"),
    "openssl": ("dgst",),
    "ruff": ("check", "format"),
    "tsc": ("--noEmit",),  # else it writes `a.js` next to `a.ts`
    "vitest": ("run",),  # `init` installs, and alone it may watch
}
MODULE_ONLY = frozenset({"compileall", "json.tool", "unittest"})  # no programs of their own
MODULES = MODULE_ONLY | {"black", "flake8", "mypy", "pytest", "ruff"}  # `python -m`
TARGETS = frozenset(
    "build check compile fmt format lint test tests typecheck type-check types unit".split()
)
RUNS = frozenset({"npm", "pnpm", "yarn", "bun"})  # `npm run <target>`
IMPORTS = frozenset({"pytest", "unittest"})  # they run the module they are given
LOADS = IMPORTS | {"eslint", "jest", "prettier", "vitest"}  # or the settings beside a file, as code
TEST_FOLDERS = frozenset({"test", "tests", "__tests__"})
TEST_FILE_RE = re.compile(r"tests?|test_[\w.-]+|(?:[\w-]+_)?tests?\.py")
TEST_MODULE_RE = re.compile(r"(?:\w+\.)*(?:tests?|test_\w+|\w+_tests?)(?:\.\w+)*")
FOLDERS = (".venv/bin/", "venv/bin/", "node_modules/.bin/")  # where a project keeps its tools
# `@opts.txt` is a file of options, `tcp:host:80` an address with or without `//`, `..` leaves the
# folder a check was made for (`main..HEAD` does not), and `/dev/zero` never ends, however it is
# spelled (`//DEV/./zero`; a Mac takes any case).
OUTSIDE_RE = re.compile(
    r"^@|^[A-Za-z][A-Za-z0-9+.-]*:|://|^[\w.-]+@[\w.-]+:"
    r"|^/+(?:\./+)*(?i:dev)(?:/|$)(?!/*(?:\./+)*(?i:null)$)"
    r"|(?:^|[/\\=:,])\.\.(?:[/\\]|$)"
)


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
    if cmdflags.of(argv).force or any(outside(a) for a in rest):
        return False
    if loads(argv) and any(absolute(a) for a in rest):
        return False
    if name in RUNS:  # nothing after the target: `-- --publish` goes on to the project's script
        return rest == ["test"] or (len(rest) == 2 and rest[0] == "run" and rest[1] in TARGETS)
    if re.fullmatch(r"python[\d.]*", name):
        if len(rest) < 2 or rest[0] != "-m" or rest[1] not in MODULES:
            return False
        name, rest = rest[1], rest[2:]
    elif name in MODULE_ONLY:
        return False
    name = "make" if name == "gmake" else name
    words = [a for a in rest if not a.startswith("-")]
    if name == "just":  # its short options mean other things: bare targets only
        return bool(rest) and set(rest) <= TARGETS
    if name not in OPTIONS or (name in FIRST and rest[:1] not in [[w] for w in FIRST[name]]):
        return False
    if any(a.startswith("-") and not known(a, OPTIONS[name]) for a in rest):
        return False
    if name == "make":  # `-E`, `--eval` and `SHELL=x` run anything
        return bool(words) and set(words) <= TARGETS
    if name in IMPORTS:
        if name == "unittest" and words[:1] == ["discover"]:
            words = words[1:]
        return all(is_test(w, name) for w in words)
    if name == "tsc":  # `--noEmit false` writes after all
        return not any(w.casefold() in ("true", "false") for w in words)
    return name != "json.tool" or len(words) == 1  # it writes to a second file


def loads(argv: Sequence[str]) -> bool:
    """The program runs files as code that it finds where its arguments point."""
    module = re.fullmatch(r"python[\d.]*", program(argv[0])) and argv[1:2] == ["-m"]
    return (argv[2] if module and len(argv) > 2 else program(argv[0])) in LOADS


def absolute(arg: str) -> bool:
    return any(a[:1] in ("/", "~") for a in (arg, arg.partition("=")[2]))


def is_test(word: str, name: str) -> bool:
    """A folder on the way is called `tests`, or the file is named as a test: whole names, since
    `x.test/tool.py` is any module."""
    path = word.partition("::")[0]
    if "/" not in path and name == "unittest" and TEST_MODULE_RE.fullmatch(path):
        return True
    *folders, last = path.rstrip("/").split("/")
    return bool(TEST_FOLDERS.intersection(folders) or TEST_FILE_RE.fullmatch(last))


def outside(arg: str) -> bool:
    """The argument, or the value of a `--name=value`, names a file of options, an address, a
    device or a path through `..`."""
    return any(OUTSIDE_RE.search(a) for a in (arg, arg.partition("=")[2]))


def known(arg: str, options: frozenset[str]) -> bool:
    """Every letter of `-rn` or `-n5` is on the list, or the whole name is. A shortened `--outp`
    is not."""
    if arg == "-" or arg.partition("=")[0] in options:
        return True
    letters = re.fullmatch(r"-([A-Za-z]*)\d*", arg)
    return letters is not None and set(letters[1]) <= options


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
