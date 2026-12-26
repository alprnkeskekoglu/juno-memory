"""Hide the secrets of a shell command that `redact` lets pass: short ones, known only by where
they stand (`PGPASSWORD=x`, `mysql -px`, a cookie header).

For the command samples of guards, which are stored and shown. Not for notes: there `token: next`
or `auth=off` is mostly plain text. When in doubt it hides more, since a sample has to show the
form of a command and not its values. A variable or a substitution as the value stays."""

import re
from collections.abc import Iterator

MASK = "[masked]"
Span = tuple[int, int]

SECRET_NAME = (
    r"(?:pass|secret|token|api[_.-]?key|access[_.-]?key|private[_.-]?key|credential"
    r"|auth(?!or(?!iz))|(?<=_)pwd)"
)
ASSIGN_RE = re.compile(rf"(?i)(?<![\w.-])-?(?!-)[\w.]{{0,60}}?{SECRET_NAME}[\w.]{{0,60}}\+?=")
FLAG_RE = re.compile(
    r"(?i)(?<![\w-])--(?!no-)(?:[a-z0-9]+[-_.]){0,6}"
    r"(?:pass|passwd|password|passphrase|pwd|token|secret|api[-_]?key|access[-_]?key|private[-_]?key"
    r"|secret[-_]?key|credentials?|auth)(?:[-_.](?:key|token|value|string|header|password))*"
    r"(?:=|[ \t]+(?!-))"
)
JSON_RE = re.compile(rf"(?i)\\?[\"'][\w.-]{{0,60}}?{SECRET_NAME}[\w.-]{{0,60}}\\?[\"']\s*:\s*")
JSON_VALUE_RE = re.compile(
    r"\\\"(?:(?!\\\").)*(?:\\\")?|\"(?:[^\"\\]|\\.)*\"?|'[^']*'?|\[[^\]]*\]?|[^\s,}\]\"']+",
    re.DOTALL,
)
HEADER_RE = re.compile(
    r"(?i)(?<![\w-])(?:(?:set-)?cookie|(?:proxy-)?authorization|api-?key|private-token"
    r"|x-[\w-]{0,40}?(?:key|token|secret|auth|password|session)[\w-]{0,40})[ \t]*:[ \t]*"
)
SCHEME_RE = re.compile(r"(?i)(?:bearer|basic|token|digest)\s+")
URL_RE = re.compile(r"://[^\s/:@\"']*:((?!\d+/)[^\s\"'<>]*|[^\s/\"'<>]*)@")
PASSWORD_ARG = (
    (re.compile(r"\b(?:mysql\w*|mariadb[\w-]*)(?=\s)"), re.compile(r"(?<=[\s\"'])-p(?=\S)")),
    (re.compile(r"\bsshpass(?=\s)"), re.compile(r"(?<=[\s\"'])-p\s*(?=\S)")),
    (re.compile(r"\b(?:docker|podman)\s+login(?=\s)"), re.compile(r"(?<=[\s\"'])-p\s*(?=\S)")),
    (re.compile(r"\bredis-cli(?=\s)"), re.compile(r"(?<=\s)-a\s+(?=\S)")),
)
CURL_RE = re.compile(r"\bcurl(?=\s)")
CURL_USER_RE = re.compile(r"(?<=\s)(?:-[A-Za-z]*[uU]\s*|--(?:proxy-)?user(?:\s+|=))(?=\S)")
CURL_COOKIE_RE = re.compile(r"(?<=\s)(?:-[A-Za-z]*b\s*|--cookie(?:\s+|=))(?=\S)")
SHELL_CODE_RE = re.compile(r"(?:\s-\w*c|\beval|\bssh\s[^|;&]*)\s*$")
KEPT_RE = re.compile(r"\$\w+|\$\{\w+\}|\[masked\]|\[redacted:[\w=-]+\]")
BREAKS = frozenset(" \t\r\n;&|<>()")


def mask(command: str) -> str:
    text = _Command(command)
    out: list[str] = []
    done = 0
    for start, end in sorted(text.spans()):
        if end <= done:
            continue
        if start >= done:
            out += [command[done:start], MASK]
        done = end
    return "".join([*out, command[done:]])


class _Command:
    def __init__(self, text: str) -> None:
        self.text = text
        self.inside, self.quote_ends = quote_states(text)
        self.paren_ends = paren_ends(text)

    def spans(self) -> Iterator[Span]:
        for rule in (ASSIGN_RE, FLAG_RE):
            hidden = 0
            for found in rule.finditer(self.text):
                if found.end() < hidden:
                    continue  # part of the value before
                for span in self.hide(found.end(), self.argument_end(found.start(), found.end())):
                    hidden = span[1]
                    yield span
        for found in JSON_RE.finditer(self.text):
            yield from self.hide(found.end(), self.json_end(found.end()))
        for found in HEADER_RE.finditer(self.text):
            start = found.end()
            scheme = SCHEME_RE.match(self.text, start)
            yield from self.hide(scheme.end() if scheme else start, self.header_end(start))
        for found in URL_RE.finditer(self.text):
            yield from self.hide(found.start(1), found.end(1))
        for program, option in PASSWORD_ARG:
            for start, end in self.runs(program):
                for found in option.finditer(self.text, start, end):
                    yield from self.hide(found.end(), self.argument_end(found.start(), found.end()))
        for start, end in self.runs(CURL_RE):
            for found in CURL_USER_RE.finditer(self.text, start, end):
                stop = self.word_end(found.end())
                colon = self.text.find(":", found.end(), stop)
                if colon >= 0:
                    yield from self.hide(colon + 1, self.before_quote(found.end(), stop))
            for found in CURL_COOKIE_RE.finditer(self.text, start, end):
                stop = self.word_end(found.end())
                if "=" in self.text[found.end() : stop]:  # else it names a file
                    yield from self.hide(found.end(), stop)

    def hide(self, start: int, end: int) -> Iterator[Span]:
        if end > start and not self.harmless(start, end):
            yield start, end

    def harmless(self, start: int, end: int) -> bool:
        """A value that is only a reference, or hidden already. `'$x'` is no reference."""
        value = self.text[start:end]
        for quote in ('\\"', '"'):
            if len(value) >= 2 * len(quote) and value.startswith(quote) and value.endswith(quote):
                value = value[len(quote) : -len(quote)]
                start += len(quote)
                break
        if not value or KEPT_RE.fullmatch(value):
            return True
        return self.substitution_end(start) == start + len(value)

    def substitution_end(self, at: int) -> int:
        """The end of a `$(...)` or a backtick pair that starts here, else 0."""
        if self.text.startswith("`", at):
            return self.text.find("`", at + 1) + 1
        if not self.text.startswith("$(", at):
            return 0
        return self.paren_ends.get(at + 1, 0)

    def argument_end(self, start: int, value: int) -> int:
        """The end of a value. An argument quoted from its first character on (`-e 'PASS=a b'`)
        ends with its quote, unless the quotes hold a command (`sh -c 'PASS=a make'`)."""
        opener = self.text[start - 1] if start else ""
        quoted = opener in ("'", '"') and self.inside[start] == opener
        if (
            quoted
            and self.text[value : value + 1] not in ("'", '"', "\\")
            and not SHELL_CODE_RE.search(self.text[max(start - 300, 0) : start - 1])
        ):
            return self.quote_end(value)
        return self.word_end(value)

    def json_end(self, value: int) -> int:
        found = JSON_VALUE_RE.match(self.text, value)
        return found.end() if found else value

    def header_end(self, value: int) -> int:
        """A header in quotes ends with them; one in plain text at the end of the line."""
        if value < len(self.text) and self.inside[value]:
            return self.quote_end(value)
        if value and self.text[value - 1] not in " \t":
            return self.word_end(value)
        ends = [self.text.find(mark, value) for mark in ("\n", "&&", "|")]
        return min((e for e in ends if e >= 0), default=len(self.text))

    def quote_end(self, at: int) -> int:
        """Where the quote around `at` closes."""
        return self.quote_ends[at] if at < len(self.text) else at

    def closes(self, at: int, quote: str) -> bool:
        return self.text[at] == quote and (quote == "'" or not escaped(self.text, at))

    def before_quote(self, start: int, end: int) -> int:
        """Leave the closing quote of a word that opens with one."""
        first = self.text[start]
        return end - 1 if first in "'\"" and self.text[end - 1] == first else end

    def word_end(self, at: int) -> int:
        """The end of the shell word at `at`, quoted parts as a whole. Inside quotes the word ends
        with them at the latest."""
        text, size = self.text, len(self.text)
        around = self.inside[at] if at < size else ""
        if around and text.startswith('\\"', at):  # "PASS=\"a b\" make"
            end = text.find('\\"', at + 2)
            return end + 2 if end >= 0 else size
        while at < size:
            char = text[at]
            if around and self.closes(at, around):
                break
            if char in "'\"":
                at = closing(text, at)
            elif char == "\\":
                at += 2
            elif char in "$`" and (end := self.substitution_end(at)):
                at = end
            elif char in BREAKS:
                break
            else:
                at += 1
        return min(at, size)

    def runs(self, program: re.Pattern[str]) -> Iterator[Span]:
        """From each call of a program to the end of its simple command. A call inside the part
        before is covered by it."""
        at = 0
        for found in program.finditer(self.text):
            if found.start() < at:
                continue
            around = self.inside[found.start()]
            at = found.end()
            while at < len(self.text):
                if (
                    self.inside[at] == around
                    and self.text[at] in ";|&\n"
                    and not (self.text[at] == "\n" and escaped(self.text, at))
                ):
                    break
                if around and not self.inside[at]:
                    break
                at += 1
            yield found.end(), at


def escaped(text: str, at: int) -> bool:
    before = at
    while before and text[before - 1] == "\\":
        before -= 1
    return (at - before) % 2 == 1


def closing(text: str, at: int) -> int:
    """The position after the quote that closes the one at `at`; the end when none does."""
    quote = text[at]
    end = text.find(quote, at + 1)
    while end >= 0 and quote == '"' and escaped(text, end):
        end = text.find(quote, end + 1)
    return end + 1 if end >= 0 else len(text)


def quote_states(text: str) -> tuple[list[str], list[int]]:
    """For each character the quote it stands in (a closing quote still counts as inside), and
    where that quote closes."""
    states: list[str] = []
    ends: list[int] = []
    quote = ""
    at = 0
    while at < len(text):
        char = text[at]
        if char == "\\" and quote != "'":
            states += [quote] * min(2, len(text) - at)
            at += 2
            continue
        states.append(quote)
        if quote and char == quote:
            ends += [at] * (len(states) - len(ends))
            quote = ""
        elif not quote and char in "'\"":
            ends += [at] * (len(states) - len(ends))
            quote = char
        at += 1
    return states, ends + [len(text)] * (len(text) - len(ends))


def paren_ends(text: str) -> dict[int, int]:
    """For each `(` the position after its `)`; one that never closes is left out."""
    ends: dict[int, int] = {}
    waiting: list[int] = []
    for found in re.finditer(r"[()]", text):
        if found[0] == "(":
            waiting.append(found.start())
        elif waiting:
            ends[waiting.pop()] = found.end()
    return ends
