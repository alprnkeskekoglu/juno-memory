"""Command shapes: when a later command fixes a failed one, and which 3-command flows repeat.

A part is one simple command of a Bash line (split on newlines, `&&`, `||`, `;` and `|`, heredoc
bodies dropped). Its shape is the executable and the word right after it when that is a plain
word (`git push`, `make deploy-staging`, `pytest`, `manage.py migrate`), with env assignments,
`sudo` and paths dropped. A runner keeps the name of what it runs, whatever flags come before
it: `npm run build:web`, `make e2e`, `docker compose up`, `aws s3 sync`. A command's shape is its
last part that counts: in `ruff format . ; ruff check . && mypy x` it is `mypy`, the part a
failure most likely came from. Look-around parts (`ls`, `cat`, `grep`, `sed`, `git status`, an
inline script) never count. A program that starts another one is dropped with its own flags:
`uv run a.py` is `a.py`, `npx --yes prettier` is `prettier`.
"""

import hashlib
import re
import shlex
from collections.abc import Sequence

Command = tuple[str, bool]
WINDOW = 3
FIX_REACH = 6  # a fix must come within this many counting commands of the failure
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
PATHISH_RE = re.compile(r"[/.]\w|\w[/.]")
SKIP = frozenset({"sudo", "env", "time", "nice", "command", "exec", "uv", "poetry", "npx"})
# Programs that run another one, with the words that come before its name (`uv run x`).
RUNNERS: dict[str, tuple[tuple[str, ...], ...]] = {
    "uv": (("run",), ("tool", "run")),
    "uvx": ((),),
    "npx": ((),),
    "bunx": ((),),
    "poetry": (("run",),),
    "pipx": (("run",),),
    "deno": (("run",),),
    "pnpm": (("dlx",), ("exec",)),
    "yarn": (("dlx",), ("exec",)),
    "npm": (("exec",),),
}
RUNNER_VALUE_FLAGS = frozenset(
    "--config --directory --env-file --extra --from --group --index-url --package --project "
    "--python --with --with-editable --with-requirements -C -c -p --spec".split()
)
VERSION_RE = re.compile(r"(?<=[\w-])@[\w.^~-]+$")  # `npx prettier@3`
NOISE = frozenset(
    "cd ls pwd cat echo printf head tail grep rg find wc sed awk jq sort uniq cut tr diff xargs "
    "which test true false sleep mkdir rm cp mv touch chmod open stat file less tee export "
    "caffeinate source".split()
)
NOISE_SHAPES = frozenset({"git status", "git diff", "git log", "git show", "git fetch"})
HEREDOC_RE = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n.*?^\s*\1\s*$", re.M | re.S)
OPEN_HEREDOC_RE = re.compile(r"<<-?\s*['\"]?\w+['\"]?[^\n]*\n.*", re.S)
QUOTE_SAFE_RE = re.compile(r"^['\"][\w./:@+-]*['\"]$")  # a quoted path or word stays
QUOTED_RE = re.compile(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"", re.S)
LEADS = frozenset({"do", "then", "else", "!", "time"})  # `do make test`: the command follows
SHELL_WORDS = frozenset(
    "for while until if elif fi done esac case in function select return local set "
    "break continue exit".split()
)
SPLIT_RE = re.compile(r"\s*(?:\n|&&|\|\||;|\|)\s*")
NAME_RE = re.compile(r"^[A-Za-z0-9_][\w.+-]*$")
INTERPRETER_RE = re.compile(r"^(?:python[\d.]*|node|ruby|perl|bash|sh|zsh|deno|bun|tsx|ts-node)$")


def tokens_of(part: str) -> list[str]:
    try:
        tokens = shlex.split(part)
    except ValueError:
        tokens = part.split()
    while tokens:
        if found := run_by(tokens):
            tokens = found
        elif ENV_RE.match(tokens[0]) or tokens[0] in SKIP or tokens[0] in LEADS:
            tokens = tokens[1:]
        else:
            break
    return tokens


def run_by(tokens: list[str]) -> list[str]:
    """The command a runner starts, without the runner: `gen.py --all` for `uv run -q gen.py
    --all`. [] when it runs none (`uv sync`, `npm run build`)."""
    for words in RUNNERS.get(tokens[0], ()) if tokens else ():
        rest = after_flags(tokens[1:])
        if tuple(rest[: len(words)]) == words:
            rest = after_flags(rest[len(words) :]) if words else rest
            return [VERSION_RE.sub("", rest[0]), *rest[1:]] if rest else []
    return []


def after_flags(tokens: list[str]) -> list[str]:
    while tokens and tokens[0].startswith("-"):
        tokens = tokens[2:] if tokens[0] in RUNNER_VALUE_FLAGS else tokens[1:]
    return tokens


def parts(command: str) -> list[list[str]]:
    text = HEREDOC_RE.sub(" HEREDOC", command.strip())
    text = OPEN_HEREDOC_RE.sub(" HEREDOC", text)  # clipped before its terminator
    text = QUOTED_RE.sub(lambda m: m.group(0) if QUOTE_SAFE_RE.match(m.group(0)) else "Q", text)
    return [t for t in (tokens_of(p) for p in SPLIT_RE.split(text) if p) if t]


def name_of(token: str) -> str:
    name = token.rsplit("/", 1)[-1].casefold()
    return name if NAME_RE.match(name) and "$(" not in token else ""


RUN_WORDS = frozenset({"run", "run-script"})
SCRIPT_RUNNERS = frozenset({"npm", "pnpm", "yarn"})
TARGET_RUNNERS = frozenset({"make", "gmake", "just", "docker-compose"})
TARGET_RE = re.compile(r"^@?[A-Za-z_][\w:./@-]*$")
VALUE_FLAGS = frozenset(  # flags of the runners that take the next word
    "-C -f -F -j -p -w --prefix --dir --cwd --workspace --filter --file --makefile --directory "
    "--project-name --env-file --profile --region --output --endpoint-url".split()
)
GH_VALUE_FLAGS = frozenset({"-R", "--repo", "--hostname"})


def targets(
    tokens: Sequence[str], count: int, value_flags: frozenset[str] = VALUE_FLAGS
) -> list[str]:
    """The first `count` plain words, without flags, their values, `VAR=x` and numbers. A
    placeholder ends them: `npm run <script>` names no script."""
    out: list[str] = []
    skip = False
    for token in tokens:
        if skip or token.isdigit() or ENV_RE.match(token):
            skip = False
        elif token.startswith("-"):
            skip = token in value_flags
        elif len(out) < count and TARGET_RE.match(token):
            out.append(token.casefold())
        else:
            break
    return out


def runner_shape(name: str, tokens: Sequence[str]) -> str:
    """The shape of a command whose second word alone would make different ones equal (`npm run
    lint` and `npm run deploy`); "" for any other command."""
    if name in SCRIPT_RUNNERS or (name == "bun" and tokens[1:2] == ["run"]):
        found = targets(tokens[1:], 2)
        if found[:1] and found[0] in RUN_WORDS:
            return " ".join([name, "run", *found[1:]])
        return " ".join([name, *found[:1]])
    if name in TARGET_RUNNERS:
        return " ".join([name, *targets(tokens[1:], 1)])
    if name == "docker" and tokens[1:2] == ["compose"]:
        return " ".join([name, "compose", *targets(tokens[2:], 1)])
    if name == "gh":  # `gh pr create`, `gh pr merge`; `gh api <path>` has no verb
        found = targets(tokens[1:], 2, GH_VALUE_FLAGS)
        return " ".join([name, *(found[:1] if found[:1] == ["api"] else found)])
    if name == "aws":
        return " ".join([name, *targets(tokens[1:], 2)])
    return ""


def part_shape(tokens: list[str]) -> str:
    """`""` for a part that is no command name (`$(mktemp -td)`, `{`) or an inline script."""
    name = name_of(tokens[0])
    if not name or name in SHELL_WORDS:
        return ""
    if found := runner_shape(name, tokens):
        return found
    if INTERPRETER_RE.match(name):
        if len(tokens) > 2 and tokens[1] == "-m":
            tokens = tokens[2:]  # `python -m pytest` is pytest
        elif len(tokens) > 1 and not tokens[1].startswith(("-", "<")):
            tokens = tokens[1:]  # `python manage.py migrate` is `manage.py migrate`
        else:
            return ""
        name = name_of(tokens[0])
        if not name:
            return ""
    sub = tokens[1] if len(tokens) > 1 else ""  # the word right after: `git push`, not `--env X`
    plain = sub.replace("-", "").replace("_", "").replace(":", "")
    sub = sub if plain.isascii() and plain.isalpha() and not sub.startswith("-") else ""
    found = f"{name} {sub.casefold()}".strip()
    return "" if name in NOISE or found in NOISE_SHAPES else found


def shape(command: str) -> str:
    """The last counting part's shape, `""` when no part counts."""
    for tokens in reversed(parts(command)):
        found = part_shape(tokens)
        if found:
            return found
    return ""


def forms(tokens: list[str]) -> set[str]:
    """What a part may be called: its shape, and for `npm run build` also `npm run`, which is how
    a step with a placeholder (`npm run <script>`) names it."""
    found = part_shape(tokens)
    return {found, " ".join(found.split()[:2])} if found else set()


def shapes(command: str) -> set[str]:
    """What every counting part may be called: `cd x && ruff check . && mypy x` is {ruff check,
    mypy}."""
    return {s for t in parts(command) for s in forms(t)}


def names(command: str) -> set[str]:
    """What a person calls the command: its shapes, and the interpreter of an inline script
    (`perl -pi -e ...` is perl), which has no shape."""
    found = shapes(command)
    for tokens in parts(command):
        name = name_of(tokens[0])
        if INTERPRETER_RE.match(name) and not part_shape(tokens):
            found.add(name)
    return found


def counts(command: str) -> bool:
    """A command that can stand in a flow or fail meaningfully: not only look-around parts."""
    return bool(shape(command))


def paths(command: str) -> set[str]:
    """Path-like arguments of counting parts (never the executable, never a `cd` target)."""
    out: set[str] = set()
    for tokens in parts(command):
        if part_shape(tokens):
            out |= {t.rstrip("/,:") for t in tokens[1:] if PATHISH_RE.search(t) and len(t) >= 4}
    return out


def related(failed: str, later: str) -> bool:
    """True when `later` can be the fix of `failed`: the same shape, or a shared path."""
    if not (counts(failed) and counts(later)):
        return False  # an empty grep is no failure; a `cat` of the file is no fix
    if shape(failed) == shape(later):
        return True  # `make test` then `make test FOO=1`; not `juno migrate` then `juno uninstall`
    return bool(paths(failed) & paths(later))


def fix_pairs(commands: Sequence[Command]) -> list[tuple[int, int]]:
    """(failed, fixed) index pairs: the first later related command that passed, within reach."""
    pairs: list[tuple[int, int]] = []
    pending: int | None = None
    reach = 0
    for i, (text, failed) in enumerate(commands):
        if not counts(text):
            continue
        reach += 1
        if pending is not None and reach > FIX_REACH:
            pending = None
        if failed:
            if pending is None or related(commands[pending][0], text):
                pending, reach = i, 0
            continue
        if pending is not None and related(commands[pending][0], text):
            pairs.append((pending, i))
            pending = None
    return pairs


def flows(commands: Sequence[Command]) -> dict[str, list[int]]:
    """digest of a 3-shape run of passing, counting commands -> its start indexes."""
    kept = [(i, shape(text)) for i, (text, failed) in enumerate(commands) if not failed]
    kept = [(i, s) for i, s in kept if s]
    out: dict[str, list[int]] = {}
    for k in range(len(kept) - WINDOW + 1):
        shapes = [s for _, s in kept[k : k + WINDOW]]
        if len(set(shapes)) < 2:
            continue  # `pytest` three times is not a flow
        key = hashlib.sha256("\n".join(shapes).encode()).hexdigest()[:16]
        out.setdefault(key, []).append(kept[k][0])
    return out


def span(commands: Sequence[Command], start: int) -> list[str]:
    """The texts of the 3-command flow that starts at `start`."""
    out: list[str] = []
    for text, failed in commands[start:]:
        if not failed and counts(text):
            out.append(text)
        if len(out) == WINDOW:
            break
    return out
