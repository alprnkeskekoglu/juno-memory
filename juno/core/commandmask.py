"""Hide the secrets of a shell command that `redact` lets pass: short ones, known only by where
they stand (`PGPASSWORD=x`, `mysql -px`, a cookie header).

For the command samples of guards, which are stored and shown. Not for notes: there `token: next`
or `auth=off` is mostly plain text. When in doubt it hides more, since a sample has to show the
form of a command and not its values. A variable or a substitution as the value stays."""

import re
from collections.abc import Iterator

from juno.core import maskforms as forms
from juno.core.redact import redact

MASK = "[masked]"
READER_CHARS = 300  # how far behind a printed value the command that reads it is looked for
URL_END_RE = re.compile(r"[\s\"'<>]|$")
URL_PORT_RE = re.compile(r"\d{1,5}/")
Span = tuple[int, int]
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


def shown(command: str) -> str:
    """A command that may be shown or kept: without its secrets, on one line. It is shortened
    after this, so that no secret is cut to a piece that is not recognised."""
    return " ".join(mask(redact(command)).split())


class _Command:
    def __init__(self, text: str) -> None:
        self.text = text
        self.inside, self.quote_ends = quote_states(text)
        self.paren_ends = paren_ends(text)
        self.hidden = 0  # the end of the value the current rule hid last

    def spans(self) -> Iterator[Span]:
        for rule in (forms.ASSIGN_RE, forms.FLAG_RE):
            for start, value in self.found(rule):
                yield from self.hide(value, self.argument_end(start, value))
        for rule in (forms.JSON_RE, forms.SQL_RE):
            for _, value in self.found(rule):
                yield from self.hide(value, self.json_end(value))
        for _, value in self.found(forms.HEADER_RE):
            scheme = forms.SCHEME_RE.match(self.text, value)
            yield from self.hide(scheme.end() if scheme else value, self.header_end(value))
        for rule in forms.PLAIN:
            for _, value in self.found(rule):
                yield from self.hide(value, self.word_end(value))
        yield from self.urls()
        yield from self.printed()
        for program, option in forms.ARGUMENTS:
            for run in self.runs(program):
                for start, value in self.found(option, *run):
                    yield from self.hide(value, self.argument_end(start, value))
        for run in self.runs(forms.CURL_RE):
            yield from self.curl(*run)

    def curl(self, start: int, end: int) -> Iterator[Span]:
        for _, value in self.found(forms.CURL_USER_RE, start, end):
            stop = self.word_end(value)
            colon = self.text.find(":", value, stop)
            if colon >= 0:
                yield from self.hide(colon + 1, self.before_quote(value, stop))
        for _, value in self.found(forms.CURL_COOKIE_RE, start, end):
            stop = self.word_end(value)
            if "=" in self.text[value:stop]:  # else it names a file
                yield from self.hide(value, stop)

    def found(
        self, rule: re.Pattern[str], start: int = 0, end: int | None = None
    ) -> Iterator[Span]:
        """(start, where the value starts) of each match that is not part of the value before:
        without that, one long word is read again from each name in it."""
        self.hidden = 0
        for match in rule.finditer(self.text, start, len(self.text) if end is None else end):
            if match.end() >= self.hidden:
                yield match.start(), match.end()

    def urls(self) -> Iterator[Span]:
        """`scheme://user:pass@host`, up to the last `@` of the word, since a password may hold
        one; and `https://token@host`."""
        text, at = self.text, 0
        while (found := text.find("://", at)) >= 0:
            start = at = found + 3
            ended = URL_END_RE.search(text, start)
            stop = ended.start() if ended else len(text)
            host = text.rfind("@", start, stop)
            if host < 0:
                at = max(stop, start)
                continue
            slash = text.find("/", start, stop)
            colon = text.find(":", start, host)
            if colon >= 0 and not 0 <= slash < colon:
                if URL_PORT_RE.match(text, colon + 1):  # a port: the `@` stands in the path
                    continue
                yield from self.hide(colon + 1, host)
                at = host
            elif colon < 0 or slash >= 0:
                host = text.rfind("@", start, slash if slash >= 0 else stop)
                if host > start and text[max(found - 5, 0) : found].endswith(("http", "https")):
                    yield from self.hide(start, host)

    def printed(self) -> Iterator[Span]:
        """`echo x | docker login --password-stdin`, and `<<< x` for a command that reads one."""
        for start, end in self.runs(forms.PRINT_RE):
            if self.text[end : end + 1] == "|" and self.text[end + 1 : end + 2] != "|":
                reader = self.text[end : end + READER_CHARS].split("\n", 1)[0].split(";", 1)[0]
                if forms.READS_RE.search(reader):
                    yield from self.hide(start, start + len(self.text[start:end].rstrip()))
        for start, value in self.found(forms.HERE_RE):
            before = self.text[max(start - READER_CHARS, 0) : start]
            if forms.READS_RE.search(before.rsplit("\n", 1)[-1]):
                yield from self.hide(value, self.word_end(value))

    def hide(self, start: int, end: int) -> Iterator[Span]:
        if end > start and not self.harmless(start, end):
            self.hidden = end
            yield start, end

    def harmless(self, start: int, end: int) -> bool:
        """A value that is only a reference, or hidden already. `'$x'` is no reference."""
        value = self.text[start:end]
        for quote in ('\\"', '"'):
            if len(value) >= 2 * len(quote) and value.startswith(quote) and value.endswith(quote):
                value = value[len(quote) : -len(quote)]
                start += len(quote)
                break
        if not value or forms.KEPT_RE.fullmatch(value):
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
            and not forms.SHELL_CODE_RE.search(self.text[max(start - 300, 0) : start - 1])
        ):
            return self.quote_end(value)
        return self.word_end(value)

    def json_end(self, value: int) -> int:
        found = forms.JSON_VALUE_RE.match(self.text, value)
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
