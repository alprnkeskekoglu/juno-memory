"""Where a Bash command commits, pushes or changes files (#118), for ticket attribution.

`events` follows the command the way a shell runs it: `cd`, variables with a plain value, shell
keywords, braces, subshells, functions, wrappers such as `timeout 60` and `bash -c '...'`. A missing
ticket is better than a wrong one: a directory it cannot know (`cd $WT`) is left out, and so is one
set where the command may not have come by (behind `||`, in `then`, `else`, `case` or a loop)."""

import os
import re
from collections.abc import Callable, Collection, Generator, Iterator
from dataclasses import dataclass

from juno.core import shellfiles, shellgit, shellscan
from juno.core.shellscan import MARK, Op, Redirect, Token, Word
from juno.core.shellstate import Event, State, merged

COMMIT, WRITE, SWITCH = "commit", "write", "switch"
NESTING = 3
COMMIT_RE = re.compile(r"\bgit\b(?:\s+-[Cc]\s+\S+)*\s+(?:commit|push)\b|\bgh\s+pr\s+create\b")
PLAIN_COMMIT_RE = re.compile(r"\bgit\s+commit\b")
MOVE_RE = re.compile(r"(?:^|[\s;&|(])(?:cd|pushd)\s|\s-C\s")
PREFIXES = frozenset({"!", "time", "coproc"})  # words in front of a command that are not it
LOOPS = frozenset({"while", "until", "for", "select"})
MOVERS = frozenset({"cd", "pushd", "popd"})
SURE = MOVERS | {"set", "mkdir", "true", ":", "echo", "shopt", "umask", "unset"}  # do not fail
EXITS = frozenset({"exit", "return"})
READERS = frozenset({"read", "mapfile", "readarray", "getopts", "unset", "let"})
DECLARES = frozenset("export local declare readonly typeset".split())
NO_FLAGS: frozenset[str] = frozenset()
# Wrapper -> its flags that take a value.
WRAPPERS: dict[str, frozenset[str]] = {
    "sudo": frozenset("-u -g -h -p -C -T -U -D --user --group --chdir".split()),
    "doas": frozenset({"-u", "-C"}),
    "env": frozenset({"-u", "--unset", "-S", "-C", "--chdir"}),
    "timeout": frozenset({"-s", "-k", "--signal", "--kill-after"}),
    "gtimeout": frozenset({"-s", "-k", "--signal", "--kill-after"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "ionice": frozenset({"-c", "-n"}),
    "stdbuf": frozenset({"-i", "-o", "-e"}),
    "caffeinate": frozenset({"-t", "-w"}),
    "exec": frozenset({"-a"}),
    "xargs": frozenset({"-n", "-P", "-I", "-J", "-L", "-d", "-s", "-E"}),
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
CHDIR = {"env": ("-C", "--chdir"), "sudo": ("-D", "--chdir")}
NO_CHANGE = frozenset({"--check", "--stat", "--numstat", "--summary"})  # of `git apply`
ASSIGN_RE = re.compile(r"^([A-Za-z_]\w*)(\+?)=(.*)$", re.S)
ELSEWHERE = "/" + "/".join(["\1"] * 9)  # a start folder nobody named


@dataclass
class Command:
    words: list[str]
    writes: list[str]
    piped: Command | None = None  # the command whose output it reads


def trace(command: str, cwd: str | None, home: str) -> tuple[list[Event], str | None]:
    """What the command does, in order, and the folder it ends in; the same event twice on one
    branch is one. A command it cannot read (an open quote) counts as a commit in `cwd` when it
    names one and no directory."""
    found: list[Event] = []
    fresh: set[Event] = set()
    state = State(cwd, home)
    try:
        for event in into(state, shellscan.read(command)):
            if event.kind == SWITCH:
                fresh.clear()
            elif event in fresh:
                continue
            fresh.add(event)
            found.append(event)
    except shellscan.Unclosed, RecursionError:
        plain = cwd and PLAIN_COMMIT_RE.search(command) and not MOVE_RE.search(command)
        return ([Event(COMMIT, cwd)] if plain and cwd else []), cwd
    return found, state.cwd


def events(command: str, cwd: str, home: str) -> list[Event]:
    return trace(command, cwd, home)[0]


def start_before(
    command: str, after: str, home: str, real: Callable[[str], str] = os.path.normpath
) -> tuple[str | None] | None:
    """Where the command began if `after` is the folder it ended in: a folder, `(None,)` when that
    cannot be told, or None when it cannot have ended there."""
    end = trace(command, ELSEWHERE, home)[1]
    if end is None:
        return (None,)
    if "\1" not in end:
        return (None,) if real(end) == real(after) else None
    if not (end + "/").startswith(ELSEWHERE + "/"):  # it went up
        return (None,)
    tail = end.removeprefix(ELSEWHERE)
    return (after.removesuffix(tail) or "/",) if after.endswith(tail) else None


def into(state: State, tokens: list[Token]) -> Iterator[Event]:
    """Run the tokens in `state` itself."""
    walk = Walk(tokens)
    while walk.at < len(tokens):
        state.become((yield from walk.listing(state.copy())))
        walk.at += 1  # a stray `)`, `fi` or `;;`


class Walk:
    """The commands of one token list, in the order and nesting the shell gives them."""

    def __init__(self, tokens: list[Token]) -> None:
        self.tokens = tokens
        self.at = 0
        self.kind = ""  # of the last command: its program, `=` for an assignment
        self.before: Command | None = None

    def op(self, skip: int = 0) -> str:
        at = self.at + skip
        token = self.tokens[at] if at < len(self.tokens) else None
        return token.text if isinstance(token, Op) else ""

    def word(self) -> str:
        """The bare word that comes next: only such a word can be a shell keyword."""
        token = self.tokens[self.at] if self.at < len(self.tokens) else None
        plain = isinstance(token, Word) and not token.quoted and not token.subs
        return token.text if plain and isinstance(token, Word) else ""

    def take(self, text: str) -> bool:
        found = text in (self.word(), self.op())
        self.at += found
        return found

    def listing(self, state: State, ends: Collection[str] = ()) -> Generator[Event, None, State]:
        while self.at < len(self.tokens):
            op = self.op()
            if op in (";", "&"):
                self.at += 1
                continue
            if op == ")" or op.startswith((";;", ";&")) or self.word() in ends:
                break
            start = self.at
            before = state.copy()
            state = yield from self.chain(state)
            if self.op() == "&":
                state = before
            if self.at == start:
                break
        return state

    def chain(self, state: State) -> Generator[Event, None, State]:
        """Commands joined by `&&` and `||`. `state` follows the way on which all of them worked,
        `stopped` the ways on which an earlier one failed."""
        maybe = state.maybe
        stopped: State | None = None
        state, failed, sure = yield from self.part(state)
        while (op := self.op()) in ("&&", "||"):
            self.at += 1
            if op == "&&":
                stopped = stopped if sure else merged(stopped, failed)
                state, failed, sure = yield from self.part(state)
            else:
                other = merged(stopped, failed).copy(maybe=True)
                stopped, left = None, state
                state, failed, sure = yield from self.part(other)
                state, sure = merged(state, left), False
                state.maybe = failed.maybe = maybe
        out = merged(stopped, state)
        out.maybe = maybe
        return out

    def part(self, state: State) -> Generator[Event, None, tuple[State, State, bool]]:
        """(the state after one pipeline, the one if it failed, whether it hardly can fail)"""
        before = state.copy()
        after = yield from self.pipeline(state)
        if self.kind in SURE or self.kind == "=":
            return after, before, True
        return after, merged(before, after), False

    def pipeline(self, state: State) -> Generator[Event, None, State]:
        self.before = None
        after = yield from self.command(state.copy())
        if self.op() not in ("|", "|&"):
            return after
        while self.op() in ("|", "|&"):  # its parts are subshells, in zsh all but the last
            self.at += 1
            after = yield from self.command(state.copy())
        self.kind = "|"
        after.dead = False
        return merged(state, after)

    def command(self, state: State) -> Generator[Event, None, State]:
        self.kind = ""
        while self.word() in PREFIXES:
            self.at += 1
        word = self.word()
        if self.take("("):
            yield from self.listing(state.copy())
            self.take(")")
        elif self.take("{"):
            state = yield from self.listing(state, ("}",))
            self.take("}")
        elif word == "if":
            state = yield from self.branches(state)
        elif word in LOOPS:
            state = yield from self.loop(state)
        elif word == "case":
            state = yield from self.case(state)
        elif word == "function" or (self.op(1), self.op(2)) == ("(", ")"):
            self.define(state)
            return state
        elif self.take("[["):
            while self.at < len(self.tokens) and not self.take("]]"):
                self.at += 1
        elif self.op(1) == "(" and word.endswith("="):  # an array
            state.names[word.rstrip("+=")] = None
            self.at += 2
            while self.at < len(self.tokens) and not self.take(")"):
                self.at += 1
        else:
            yield from self.simple(state)
            return state
        self.kind = ""
        yield from self.redirects(state)
        return state

    def redirects(self, state: State) -> Iterator[Event]:
        """What stands behind a loop or a group: `done > out.txt`, `done < <(git ls-files)`."""
        while self.at < len(self.tokens) and not self.op():
            token = self.tokens[self.at]
            self.at += 1
            if isinstance(token, Word):
                yield from resolved(token, state)
            elif isinstance(token, Redirect) and token.op in shellscan.WRITES:
                target = yield from resolved(token.target, state)
                yield from written({target: shellfiles.OUTPUT}, state)

    def branches(self, state: State) -> Generator[Event, None, State]:
        maybe = state.maybe
        after: State | None = None
        self.at += 1
        while True:
            state = yield from self.listing(state, ("then", "fi"))
            self.take("then")
            branch = yield from self.listing(state.copy(maybe=True), ("elif", "else", "fi"))
            after = merged(after, branch)
            state.maybe = True  # the next condition is read only when this one was false
            if not self.take("elif"):
                break
        if self.take("else"):
            state = yield from self.listing(state, ("fi",))
        self.take("fi")
        out = merged(after, state)
        out.maybe = maybe
        return out

    def loop(self, state: State) -> Generator[Event, None, State]:
        counted = self.word() in ("for", "select")
        self.at += 1
        if counted:
            if name := self.word():
                state.names[name] = None
            while self.at < len(self.tokens) and self.word() not in ("do", "{"):
                token = self.tokens[self.at]
                self.at += 1
                if isinstance(token, Word):
                    yield from resolved(token, state)
        else:
            state = yield from self.listing(state, ("do", "done"))
        self.at += self.word() in ("do", "{")
        body = yield from self.listing(state.copy(maybe=True), ("done", "}"))
        self.at += self.word() in ("done", "}")
        out = merged(state, body)
        out.maybe = state.maybe
        return out

    def case(self, state: State) -> Generator[Event, None, State]:
        out = state
        while self.at < len(self.tokens) and not self.take("in"):
            self.at += 1
        while self.at < len(self.tokens) and not self.take("esac"):
            while self.at < len(self.tokens) and not self.take(")"):  # the pattern
                self.at += 1
            body = yield from self.listing(state.copy(maybe=True), ("esac",))
            out = merged(out, body)
            while self.op().startswith(";"):
                self.at += 1
        out.maybe = state.maybe
        return out

    def define(self, state: State) -> None:
        self.at += self.word() == "function"
        name = self.word()
        self.at += 1
        if self.take("("):
            self.take(")")
        while self.op() == ";":
            self.at += 1
        start = self.at
        for _ in self.command(State(None, state.home, dead=True)):
            pass
        state.functions[name] = self.tokens[start : self.at]
        self.kind = ":"

    def simple(self, state: State) -> Iterator[Event]:
        words: list[Word] = []
        writes: list[Word] = []
        while self.at < len(self.tokens) and not isinstance(token := self.tokens[self.at], Op):
            self.at += 1
            if isinstance(token, Word):
                words.append(token)
            elif token.op in shellscan.WRITES:
                writes.append(token.target)
        texts: list[str] = []
        for word in words:
            text = yield from resolved(word, state)
            texts += [text] if text or word.quoted else []
        targets: list[str] = []
        for word in writes:
            targets.append((yield from resolved(word, state)))
        done = Command(texts, targets, self.before)
        self.before = done
        leading = next((i for i, w in enumerate(texts) if not ASSIGN_RE.match(w)), len(texts))
        self.kind = os.path.basename(texts[leading]) if leading < len(texts) else "="
        self.kind = "=" if self.kind in DECLARES else self.kind
        if state.dead:
            return
        certain = state.cwd
        for event in performed(done, leading, state):
            if not state.maybe or stands(event, certain):
                yield event


def stands(event: Event, folder: str | None) -> bool:
    """Whether an event of a branch that may not have run is about the folder the command is in
    either way. Another one, named only there, may never have been touched."""
    if event.kind == SWITCH:
        return True
    return bool(folder) and (event.path + "/").startswith(f"{folder}/")


def resolved(word: Word, state: State) -> Generator[Event, None, str]:
    """The word's text with `$(pwd)`, `$(git rev-parse --show-toplevel)` and the current branch
    filled in; what runs inside a substitution is followed too."""
    parts = word.text.split(MARK)
    text = parts[0]
    for inner, rest in zip(word.subs, parts[1:], strict=False):
        yield from into(state.copy(), inner)
        text += (printed(inner, state) or "$") + rest
    return text


def printed(tokens: list[Token], state: State) -> str | None:
    if not all(isinstance(t, (Word, Redirect)) for t in tokens):
        return None
    words = [t.text for t in tokens if isinstance(t, Word)]
    if words == ["pwd"]:
        return state.cwd
    if words[:1] != ["git"]:
        return None
    verb, args, where = git_call(words[1:], state)
    if [verb, *args] == ["rev-parse", "--show-toplevel"]:
        return where
    asked = [verb, *(a for a in args if a not in ("-q", "--quiet"))] in (
        ["branch", "--show-current"],
        ["rev-parse", "--abbrev-ref", "HEAD"],
        ["symbolic-ref", "--short", "HEAD"],
    )
    return shellgit.HEAD if asked and where and where == state.cwd else None


def performed(command: Command, leading: int, state: State) -> Iterator[Event]:
    """One command, with the assignments in front of it."""
    words = command.words
    if words[leading:] and words[leading] in DECLARES:
        assign([w for w in words[leading + 1 :] if ASSIGN_RE.match(w)], state)
        yield from outputs(command, "", state)
        return
    kept = dict(state.names)
    assign(words[:leading], state)
    yield from program(words[leading:], command.piped, state)
    if words[leading:]:  # `X=1 cmd` sets X for that command only
        for name in {w.partition("=")[0].rstrip("+") for w in words[:leading]}:
            state.names.pop(name, None)
            if name in kept:
                state.names[name] = kept[name]
    yield from outputs(command, os.path.basename(words[leading]) if words[leading:] else "", state)


def outputs(command: Command, exe: str, state: State) -> Iterator[Event]:
    how = shellfiles.AUTHORED if exe in shellfiles.AUTHORS else shellfiles.OUTPUT
    yield from written(dict.fromkeys(command.writes, how), state)


def assign(words: list[str], state: State) -> None:
    for word in words:
        if match := ASSIGN_RE.match(word):
            state.name(match[1], None if match[2] else state.expand(match[3]))


def program(words: list[str], piped: Command | None, state: State) -> Iterator[Event]:
    fed: list[str] | None = None
    while words and (name := os.path.basename(words[0])) in WRAPPERS:
        if name == "command" and words[1:2] in (["-v"], ["-V"]):
            return
        args, (words, sets, folder) = words[1:], unwrapped(name, words[1:])
        if sets or folder:
            state = state.copy()
            assign(sets, state)
        if folder:
            state.cwd = state.path(folder)
        if name == "xargs":
            named = [w for w in (piped.words[1:] if piped else []) if w.startswith(("/", "~/"))]
            fed = named or ["."]
            holes = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-I", "-J")]
            holes += [a[2:] for a in args if a.startswith("-I") and a != "-I"] or ["{}"]
            words = ["$" if any(h in w for h in holes) else w for w in words]
    if not words:
        return
    exe, args = os.path.basename(words[0]), words[1:]
    if words[0] in state.functions:
        if state.depth < NESTING:
            state.depth += 1
            yield from into(state, state.functions[words[0]])
            state.depth -= 1
            state.dead = False  # a `return`
        else:
            state.cwd = None
    elif exe in ("cd", "pushd"):
        places = [a for a in args if a == "-" or not a.startswith("-")]
        if exe == "pushd":
            state.pushed.append(state.cwd)
        state.move(places[0] if places else None if exe == "pushd" else "~")
    elif exe == "popd":
        state.cwd = state.pushed.pop() if state.pushed and not state.maybe else None
    elif exe in EXITS:
        state.dead = True
    elif exe in READERS or (exe == "printf" and "-v" in args):
        for name in args:
            state.names[name.partition("=")[0]] = None
    elif exe == "git":
        yield from git_events(args, state)
    elif exe == "gh":
        yield from gh_events(args, state)
    elif exe == "eval":
        yield from script(" ".join(args), state)
    elif exe in SHELLS:
        yield from script(shell_text(args), state.copy())
    elif exe == "find":
        yield from found_files(args, state)
    elif changed := shellfiles.changed(exe, args, fed, piped is not None):
        yield from written(changed, state, shellfiles.copied(exe, args))
    elif exe not in DATA:
        yield from unknown(args, state)


def unwrapped(name: str, args: list[str]) -> tuple[list[str], list[str], str]:
    """(the command a wrapper runs, past its flags, their values and a duration; the assignments
    of `env X=1`; the folder of `env -C dir`)"""
    valued = WRAPPERS[name]
    sets: list[str] = []
    folder = ""
    i = 0
    while i < len(args) and (args[i].startswith("-") or ASSIGN_RE.match(args[i])):
        flag, _, value = args[i].partition("=")
        if not flag.startswith("-"):
            sets.append(args[i])
        elif flag in CHDIR.get(name, ()):
            folder = value or (args[i + 1] if i + 1 < len(args) else "$")
        i += 2 if args[i] in valued else 1
    return args[i + (name in DURATION_FIRST) :], sets, folder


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
        yield from into(state, shellscan.read(text))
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
        if args[i : i + 3] == ["gh", "pr", "create"]:
            yield from gh_events(args[i + 1 :], state)
            return
        if i and re.fullmatch(r"-[a-z]*c", args[i - 1]):
            yield from (e for e in script(arg, state.copy()) if e.kind == COMMIT)


def git_call(args: list[str], state: State) -> tuple[str, list[str], str | None]:
    """(subcommand, its arguments, the directory whose branch it is about) of the words after
    `git`. A git dir says which checkout only when it is the `.git` of one."""
    here = state.copy(maybe=False)
    names = state.names
    folder = (names["GIT_DIR"] or "$") if "GIT_DIR" in names else ""
    tree = (names["GIT_WORK_TREE"] or "$") if "GIT_WORK_TREE" in names else ""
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
    if folder:
        inside = here.path(folder)
        plain = inside and os.path.basename(inside) == ".git"
        where = os.path.dirname(inside) if inside and plain else None
        if tree and here.path(tree) != where:
            where = None
    return (args[i] if i < len(args) else ""), args[i + 1 :], where


def git_events(args: list[str], state: State) -> Iterator[Event]:
    verb, rest, where = git_call(args, state)
    if not where or {"--dry-run", "--help", "-h"} & set(rest):
        return
    if verb == "commit":
        yield Event(COMMIT, where)
    elif verb == "push":
        yield from on_branches(where, shellgit.pushed_branches([state.expand(a) for a in rest]))
    elif verb in ("mv", "rm") or (verb == "apply" and not NO_CHANGE & set(rest)):
        yield Event(WRITE, where, how=shellfiles.GIT)
    elif target := shellgit.switch_target(verb, [state.expand(a) for a in rest]):
        yield Event(SWITCH, where, target)
        for name, value in state.names.items():  # `B=$(git branch --show-current)` before it
            if value == shellgit.HEAD:
                state.names[name] = None


def gh_events(args: list[str], state: State) -> Iterator[Event]:
    if args[:2] == ["pr", "create"] and state.cwd and "GH_REPO" not in state.names:
        rest = [state.expand(a) for a in args[2:]]
        yield from on_branches(state.cwd, shellgit.pr_branches(rest))
    elif args[:1] in (["pr"], ["co"]) and "checkout" in (args[1:2] or ["checkout"]) and state.cwd:
        yield Event(SWITCH, state.cwd, shellgit.UNKNOWN)


def on_branches(where: str, names: list[str]) -> Iterator[Event]:
    for name in names:
        yield Event(COMMIT, where, "" if name == shellgit.HEAD else name)


def written(targets: dict[str, str], state: State, files: tuple[str, ...] = ()) -> Iterator[Event]:
    for target, how in targets.items():
        path = state.path(target)
        if path and not path.startswith("/dev/"):
            yield Event(WRITE, path, how=how, files=files if how == shellfiles.AUTHORED else ())


def found_files(args: list[str], state: State) -> Iterator[Event]:
    """`find DIR -exec sed -i ... {} +`: work in the folders searched. What `-delete` removes is
    not named, and mostly by-products."""
    at = next((i for i, a in enumerate(args) if a.startswith(("-", "(", "!"))), len(args))
    folders = args[:at] or ["."]
    for i, arg in enumerate(args):
        if arg in ("-exec", "-execdir", "-ok", "-okdir"):
            rest = args[i + 1 :]
            end = next((n for n, a in enumerate(rest) if a in (";", "+")), len(rest))
            words = [a for a in rest[:end] if a != "{}"]
            exe = os.path.basename(words[0]) if words else ""
            changed = shellfiles.changed(exe, words[1:], folders, False)
            yield from written(changed, state)
            if not changed and exe not in ("rm", "mv"):
                yield from program(["$" if "{}" in a else a for a in rest[:end]], None, state)
