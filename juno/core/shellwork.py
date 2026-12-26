"""Where a Bash command commits, pushes or changes files (#118), for ticket attribution.

`events` follows the command the way a shell runs it: `cd`, variables with a plain value, shell
keywords, braces, subshells, wrappers such as `timeout 60` and `bash -c '...'`. A directory it
cannot know (`cd $WT`) is left out: a missing ticket is better than a wrong one."""

import os
import re
from collections.abc import Generator, Iterator
from dataclasses import dataclass, field, replace

from juno.core import shellscan
from juno.core.shellscan import MARK, Op, Redirect, Token, Word

COMMIT, WRITE, SWITCH = "commit", "write", "switch"
NESTING = 3
COMMIT_RE = re.compile(r"\bgit\b(?:\s+-[Cc]\s+\S+)*\s+(?:commit|push)\b|\bgh\s+pr\s+create\b")
MOVE_RE = re.compile(r"(?:^|[\s;&|(])(?:cd|pushd)\s|\s-C\s")
# Words in front of a command that are not it.
KEYWORDS = frozenset("if then elif else while until do { } ! fi done esac coproc".split())
HEADS = frozenset("for select case function".split())  # `for x in a b` names no command
DECLARES = frozenset("export local declare readonly typeset".split())
NO_FLAGS: frozenset[str] = frozenset()
# Wrapper -> its flags that take a value.
WRAPPERS: dict[str, frozenset[str]] = {
    "sudo": frozenset("-u -g -h -p -C -T -U --user --group".split()),
    "doas": frozenset({"-u", "-C"}),
    "env": frozenset({"-u", "--unset", "-S"}),
    "timeout": frozenset({"-s", "-k", "--signal", "--kill-after"}),
    "gtimeout": frozenset({"-s", "-k", "--signal", "--kill-after"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "ionice": frozenset({"-c", "-n"}),
    "stdbuf": frozenset({"-i", "-o", "-e"}),
    "caffeinate": frozenset({"-t", "-w"}),
    "exec": frozenset({"-a"}),
    "xargs": frozenset({"-n", "-P", "-I", "-L", "-d", "-s", "-E"}),
    **dict.fromkeys(("command", "builtin", "nohup", "time", "setsid", "noglob"), NO_FLAGS),
}
DURATION_FIRST = frozenset({"timeout", "gtimeout"})
SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
# Programs whose arguments are data, or run on another machine.
DATA = frozenset(
    "echo printf cat grep egrep fgrep rg ag ack sed awk man which type test [ [[ juno "
    "ssh docker podman kubectl python python3 node ruby perl claude jq".split()
)
GIT_VALUE_FLAGS = frozenset({"-c", "--namespace", "--exec-path", "--git-dir", "--work-tree"})
NO_CHANGE = frozenset({"--check", "--stat", "--numstat", "--summary"})  # of `git apply`
ASSIGN_RE = re.compile(r"^([A-Za-z_]\w*)=(.*)$", re.S)
VAR_RE = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
SED_IN_PLACE_RE = re.compile(r"^(?:-[nErsuz]*i|--in-place)")
PERL_IN_PLACE_RE = re.compile(r"^-[pnlaw0-7sSUuW]*i")
SUFFIX_RE = re.compile(r"^\.\w{1,5}$")


@dataclass(frozen=True)
class Event:
    kind: str
    path: str  # the directory of a commit or switch, the file or directory of a write
    target: str = ""  # the branch a switch goes to, `-` for the one before


@dataclass
class State:
    cwd: str | None
    home: str
    names: dict[str, str | None] = field(default_factory=dict)
    pushed: list[str | None] = field(default_factory=list)
    depth: int = 0

    def copy(self) -> State:
        return replace(self, names=dict(self.names), pushed=list(self.pushed))

    def expand(self, text: str) -> str:
        """`text` with the variables that are known; a `$` that stays marks an unknown one."""

        def value(match: re.Match[str]) -> str:
            name = match.group(1) or match.group(2)
            known = {"HOME": self.home, "PWD": self.cwd, **self.names}.get(name)
            return match.group() if known is None else known

        return VAR_RE.sub(value, text)

    def path(self, text: str) -> str | None:
        """The absolute path a word names, or None when it cannot be known."""
        if text == "~" or text.startswith("~/"):
            text = self.home + text[1:]
        text = self.expand(text)
        if not text or "$" in text or MARK in text or text.startswith("~"):
            return None
        if not self.cwd and not text.startswith("/"):
            return None
        return os.path.normpath(os.path.join(self.cwd or "/", text))


@dataclass
class Command:
    words: list[str]
    writes: list[str]
    piped: Command | None = None  # the command whose output it reads


def events(command: str, cwd: str, home: str) -> list[Event]:
    """What the command does, in order; the same event twice on one branch is one. A command it
    cannot read (an open quote) counts as a commit in `cwd` when it names one and no directory."""
    try:
        tokens = shellscan.read(command)
    except shellscan.Unclosed, RecursionError:
        plain = COMMIT_RE.search(command) and not MOVE_RE.search(command)
        return [Event(COMMIT, cwd)] if plain else []
    found: list[Event] = []
    fresh: set[Event] = set()
    for event in run(tokens, State(cwd, home)):
        if event.kind == SWITCH:
            fresh.clear()
        elif event in fresh:
            continue
        fresh.add(event)
        found.append(event)
    return found


def run(tokens: list[Token], state: State) -> Iterator[Event]:
    outer: list[State] = []
    words: list[Word] = []
    writes: list[Word] = []
    before: Command | None = None
    for token in [*tokens, Op(";")]:
        if isinstance(token, Word):
            words.append(token)
            continue
        if isinstance(token, Redirect):
            compared = bool(words) and words[0].text == "[["  # `[[ a > b ]]`
            if token.op in shellscan.WRITES and not compared:
                writes.append(token.target)
            continue
        if words or writes:
            texts: list[str] = []
            for word in words:
                text = yield from resolved(word, state)
                texts += [text] if text or word.quoted else []
            targets: list[str] = []
            for word in writes:
                targets.append((yield from resolved(word, state)))
            done = Command(texts, targets, before)
            yield from simple(done, state)
            before = done
        words, writes = [], []
        if token.text not in ("|", "|&"):
            before = None
        if token.text == "(":
            outer.append(state)
            state = state.copy()
        elif token.text == ")" and outer:
            state = outer.pop()


def resolved(word: Word, state: State) -> Generator[Event, None, str]:
    """The word's text with `$(pwd)` and `$(git rev-parse --show-toplevel)` filled in; what runs
    inside a substitution is followed too."""
    parts = word.text.split(MARK)
    text = parts[0]
    for inner, rest in zip(word.subs, parts[1:], strict=False):
        yield from run(inner, state.copy())
        text += (where_printed(inner, state) or "$") + rest
    return text


def where_printed(tokens: list[Token], state: State) -> str | None:
    if not all(isinstance(t, (Word, Redirect)) for t in tokens):
        return None
    words = [t.text for t in tokens if isinstance(t, Word)]
    if words == ["pwd"]:
        return state.cwd
    if words[:1] == ["git"] and words[-2:] == ["rev-parse", "--show-toplevel"]:
        return git_call(words[1:], state)[2]
    return None


def simple(command: Command, state: State) -> Iterator[Event]:
    """One command, without the keywords and assignments in front of it."""
    words = command.words
    while words and words[0] in KEYWORDS:
        words = words[1:]
    if words and words[0] in HEADS:
        for name in words[1:2]:
            state.names[name] = None
        words = []
    if words and words[0] in DECLARES:
        assign([w for w in words[1:] if ASSIGN_RE.match(w)], state)
        words = []
    leading = next((i for i, w in enumerate(words) if not ASSIGN_RE.match(w)), len(words))
    if leading == len(words):
        assign(words, state)
    yield from program(words[leading:], command.piped, state)
    for target in command.writes:
        yield from written([target], state)


def assign(words: list[str], state: State) -> None:
    for word in words:
        name, _, value = word.partition("=")
        value = state.expand(value)
        state.names[name] = None if "$" in value else value


def program(words: list[str], piped: Command | None, state: State) -> Iterator[Event]:
    fed = False
    while words and (name := os.path.basename(words[0])) in WRAPPERS:
        if name == "command" and words[1:2] in (["-v"], ["-V"]):
            return
        fed = fed or name == "xargs"
        words = unwrapped(name, words[1:])
    if not words:
        return
    exe, args = os.path.basename(words[0]), words[1:]
    if exe in ("cd", "pushd"):
        places = [a for a in args if a == "-" or not a.startswith("-")]
        if exe == "pushd":
            state.pushed.append(state.cwd)
        state.cwd = (
            state.home if not places else None if places[0] == "-" else state.path(places[0])
        )
    elif exe == "popd":
        state.cwd = state.pushed.pop() if state.pushed else None
    elif exe == "git":
        yield from git_events(args, state)
    elif exe == "gh":
        if args[:2] == ["pr", "create"] and state.cwd:
            yield Event(COMMIT, state.cwd)
    elif exe == "eval":
        yield from script(" ".join(args), state)
    elif exe in SHELLS:
        yield from script(shell_text(args), state.copy())
    elif exe == "find":
        yield from found_files(args, state)
    elif changed := changed_files(exe, args, fed, piped):
        yield from written(changed, state)
    elif exe not in DATA:
        yield from unknown(args, state)


def unwrapped(name: str, args: list[str]) -> list[str]:
    """The command a wrapper runs: past its flags, their values, `X=1` and a duration."""
    valued = WRAPPERS[name]
    i = 0
    while i < len(args) and (args[i].startswith("-") or ASSIGN_RE.match(args[i])):
        i += 2 if args[i] in valued else 1
    return args[i + (name in DURATION_FIRST) :]


def shell_text(args: list[str]) -> str:
    """The script of `bash -c 'script'`, also behind `-lc` or `-o pipefail`; empty for a file."""
    for i, arg in enumerate(args):
        if re.fullmatch(r"-[a-z]*c[a-z]*", arg):
            rest = args[i + 1 :]
            while rest and rest[0].startswith("-"):
                rest = rest[2 if rest[0] == "-o" else 1 :]
            return rest[0] if rest else ""
        if not arg.startswith("-") and args[max(i - 1, 0)] != "-o":
            break
    return ""


def script(text: str, state: State) -> Iterator[Event]:
    if not text or state.depth >= NESTING:
        return
    state.depth += 1
    try:
        yield from run(shellscan.read(text), state)
    except shellscan.Unclosed:
        return
    finally:
        state.depth -= 1


def unknown(args: list[str], state: State) -> Iterator[Event]:
    """A program this module does not know that is handed a commit: `retry 3 git push`,
    `su me -c 'git push'`. It runs where the command stands."""
    for i, arg in enumerate(args):
        if os.path.basename(arg) == "git":
            yield from (e for e in git_events(args[i + 1 :], state) if e.kind == COMMIT)
            return
        if args[i : i + 3] == ["gh", "pr", "create"] and state.cwd:
            yield Event(COMMIT, state.cwd)
            return
        if i and re.fullmatch(r"-[a-z]*c", args[i - 1]):
            yield from (e for e in script(arg, state.copy()) if e.kind == COMMIT)


def git_call(args: list[str], state: State) -> tuple[str, list[str], str | None]:
    """(subcommand, its arguments, the directory it runs in) of the words after `git`."""
    here = state.copy()
    tree = folder = ""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        flag, eq, value = args[i].partition("=")
        paired = args[i] == "-C" or (not eq and flag in GIT_VALUE_FLAGS)
        value = args[i + 1] if paired and i + 1 < len(args) else value
        if flag == "-C":
            here.cwd = here.path(value)
        elif flag == "--work-tree":
            tree = value
        elif flag == "--git-dir":
            folder = value
        i += 2 if paired else 1
    where = here.cwd
    if tree or folder:
        where = here.path(tree or folder)
        if where and not tree and os.path.basename(where) == ".git":
            where = os.path.dirname(where)
    return (args[i] if i < len(args) else ""), args[i + 1 :], where


def git_events(args: list[str], state: State) -> Iterator[Event]:
    verb, rest, where = git_call(args, state)
    if not where or "--dry-run" in rest:
        return
    if verb in ("commit", "push"):
        yield Event(COMMIT, where)
    elif verb in ("mv", "rm") or (verb == "apply" and not NO_CHANGE & set(rest)):
        yield Event(WRITE, where)
    elif verb in ("checkout", "switch"):
        target = switch_target(rest)
        if target:
            yield Event(SWITCH, where, state.expand(target))


def switch_target(args: list[str]) -> str:
    """The branch `git checkout`/`git switch` goes to, or empty when it restores files."""
    if "--" in args:
        return ""
    for i, arg in enumerate(args):
        if arg in ("-b", "-B", "-c", "-C", "--create", "--force-create", "--orphan"):
            return args[i + 1] if i + 1 < len(args) else ""
    names = [a for a in args if a == "-" or not a.startswith("-")]
    return names[0] if len(names) == 1 else ""


def written(targets: list[str], state: State) -> Iterator[Event]:
    for target in targets:
        path = state.path(target)
        if path and not path.startswith("/dev/"):
            yield Event(WRITE, path)


def found_files(args: list[str], state: State) -> Iterator[Event]:
    """`find DIR -delete` and `find DIR -exec sed -i ... {} +`: work in the folders searched."""
    at = next((i for i, a in enumerate(args) if a.startswith(("-", "(", "!"))), len(args))
    folders = args[:at] or ["."]
    if "-delete" in args:
        yield from written(folders, state)
    for i, arg in enumerate(args):
        if arg in ("-exec", "-execdir", "-ok", "-okdir"):
            rest = args[i + 1 :]
            end = next((n for n, a in enumerate(rest) if a in (";", "+")), len(rest))
            words = [w for a in rest[:end] for w in (folders if a == "{}" else [a])]
            yield from program(words, None, state)


def operands(args: list[str]) -> list[str]:
    at = args.index("--") if "--" in args else len(args)
    return [a for a in args[:at] if a and not a.startswith("-")] + args[at + 1 :]


def edited_in_place(args: list[str], script_flags: str) -> list[str]:
    """The files of `sed -i` or `perl -i`: the operands after the script."""
    files: list[str] = []
    given = skip = False
    for i, arg in enumerate(args):
        if skip or not arg or (i and args[i - 1] == "-i" and SUFFIX_RE.match(arg)):
            skip = False
        elif arg.startswith("--"):
            given = given or arg.startswith(("--expression", "--file"))
            skip = arg in ("--expression", "--file")
        elif arg.startswith("-"):
            skip = arg[-1] in script_flags
            given = given or skip
        else:
            files.append(arg)
    return files if given else files[1:]


def changed_files(exe: str, args: list[str], fed: bool, piped: Command | None) -> list[str]:
    """The files a program of the known few changes. Behind `xargs` they come from the pipe: the
    absolute paths the command before it names, else the folder it runs in."""
    if exe in ("sed", "gsed") and any(SED_IN_PLACE_RE.match(a) for a in args):
        files = edited_in_place(args, "ef")
    elif exe == "perl" and any(PERL_IN_PLACE_RE.match(a) for a in args):
        files = edited_in_place(args, "eE")
    elif exe in ("tee", "rm", "mv"):
        files = operands(args)
    elif exe == "cp":
        into = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-t", "--target-directory")]
        files = into or operands(args)[-1:]
    else:
        return []
    if fed and not files:
        named = [w for w in (piped.words[1:] if piped else []) if w.startswith(("/", "~/", "$"))]
        return named or ["."]
    return files
