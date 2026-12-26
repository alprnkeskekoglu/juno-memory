"""A shell command as a guard reads it: what the shell takes literally is blanked out (#119).

A guard looks for a wrong command form such as an unquoted `--include=*`. The same text inside
quotes, behind a backslash, in a comment or in a heredoc body is not that mistake, so it becomes
`_`: `--include='*.py'` reads `--include='_'`. A command substitution runs, also inside double
quotes, so its words stay. `bashview` cannot serve here: it tells what a command is about, and its
tokens no longer say what was quoted.

This is a reader for well-meant commands, not a shell parser. What it cannot follow (a quote or a
heredoc without an end) is blanked to the end, so it errs on the side of no match."""

import re

from juno.core.patterns import SCAN_CHARS

BLANK = "_"
PLAIN_RE = re.compile(r"[^\\'\"`$#<\n()]+")
QUOTED_RE = re.compile(r"[^\\\"`$]+")
BRACE_RE = re.compile(r"[^\\'\"`$}]+")
ANSI_RE = re.compile(r"'(?:[^'\\]|\\.)*+'", re.S)
HEREDOC_RE = re.compile(r"<<(-?)[ \t]*((?:'[^'\n]*'|\"[^\"\n]*\"|\\.|[\w.+%@:,=/-])+)")
WORD_BREAK = " \t\n;&|()"


def blank(command: str) -> str:
    """The first `SCAN_CHARS` characters of `command` with its literal text blanked out."""
    scan = _Scan(command[:SCAN_CHARS])
    try:
        while scan.pos < len(scan.text):
            scan.code("")
            scan.keep(1)  # a closing bracket nobody opened
    except RecursionError:
        return ""
    return "".join(scan.out)


class _Scan:
    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.out: list[str] = []

    def keep(self, count: int) -> None:
        self.out.append(self.text[self.pos : self.pos + count])
        self.pos += count

    def hide(self, end: int) -> None:
        """Skip to `end`; anything skipped shows as one mark."""
        if end > self.pos and (not self.out or self.out[-1] != BLANK):
            self.out.append(BLANK)
        self.pos = min(end, len(self.text))

    def at(self, mark: str) -> bool:
        return self.text.startswith(mark, self.pos)

    def code(self, closer: str, arithmetic: bool = False) -> None:
        """Words the shell reads as code, up to `closer` (left in place) or the end."""
        bodies: list[tuple[str, bool]] = []
        while self.pos < len(self.text):
            plain = PLAIN_RE.match(self.text, self.pos)
            if plain:
                self.keep(plain.end() - self.pos)
                continue
            char = self.text[self.pos]
            if char == closer or char == ")":
                return
            if char == "\\":
                self.escaped()
            elif char == "'":
                self.single()
            elif char == '"':
                self.double()
            elif char in "`$(":
                self.expansion(arithmetic)
            elif char == "#" and self.word_start():
                end = self.text.find("\n", self.pos)
                self.pos = len(self.text) if end < 0 else end
            elif char == "<" and not arithmetic:
                self.redirect(bodies)
            else:
                self.keep(1)
                if char == "\n":
                    for i, (word, tabs) in enumerate(bodies):
                        self.pos += bool(i) and self.at("\n")
                        self.body(word, tabs)
                    bodies = []

    def word_start(self) -> bool:
        return self.pos == 0 or self.text[self.pos - 1] in WORD_BREAK

    def escaped(self) -> None:
        if self.at("\\\n"):
            self.pos += 2  # the line goes on
        else:
            self.hide(self.pos + 2)

    def single(self) -> None:
        end = self.text.find("'", self.pos + 1)
        self.keep(1)
        self.hide(len(self.text) if end < 0 else end)
        self.keep(1)

    def double(self) -> None:
        self.keep(1)
        while self.pos < len(self.text) and not self.at('"'):
            literal = QUOTED_RE.match(self.text, self.pos)
            if literal:
                self.hide(literal.end())
            elif self.at("\\"):
                self.hide(self.pos + 2)
            elif self.at("$(") or self.at("${") or self.at("`"):
                self.expansion(False, quoted=True)
            else:
                self.hide(self.pos + 1)  # a plain `$`
        self.keep(1)

    def expansion(self, arithmetic: bool, quoted: bool = False) -> None:
        """At a backtick, `(` or `$`: what is inside a substitution or a subshell is code."""
        if self.at("`"):
            self.keep(1)
            self.backticks()
        elif self.at("$'"):
            self.keep(1)
            ansi = ANSI_RE.match(self.text, self.pos)
            self.keep(1)
            self.hide(ansi.end() - 1 if ansi else len(self.text))
            self.keep(1)
        elif self.at("${"):
            self.keep(2)
            self.brace(quoted)
        elif self.at("$(") or self.at("("):
            self.keep(2 if self.at("$") else 1)
            self.code(")", arithmetic or self.at("("))
            self.keep(1)
        else:
            self.keep(1)

    def backticks(self) -> None:
        while self.pos < len(self.text):
            self.code("`")
            closed = self.at("`")
            self.keep(1)
            if closed:
                return

    def brace(self, quoted: bool) -> None:
        while self.pos < len(self.text) and not self.at("}"):
            literal = BRACE_RE.match(self.text, self.pos)
            if literal and quoted:
                self.hide(literal.end())
            elif literal:
                self.keep(literal.end() - self.pos)
            elif self.at("\\"):
                self.escaped()
            elif self.at('"'):
                self.double()
            elif self.at("'"):
                self.hide(self.pos + 1) if quoted else self.single()
            else:
                self.expansion(False, quoted)
        self.keep(1)

    def redirect(self, bodies: list[tuple[str, bool]]) -> None:
        if self.at("<<<"):
            self.keep(3)
            return
        found = HEREDOC_RE.match(self.text, self.pos)
        if not found:
            self.keep(1)
            return
        word = re.sub(r"\\(.)|['\"]", r"\1", found.group(2))
        bodies.append((word, bool(found.group(1))))
        self.keep(2)
        self.hide(found.end())

    def body(self, word: str, tabs: bool) -> None:
        """Skip a heredoc body and its closing line, up to the line break after it."""
        lead = r"\t*" if tabs else ""
        end = re.compile(rf"^{lead}{re.escape(word)}(?=\n|\)|$)", re.M).search(self.text, self.pos)
        self.hide(end.end() if end else len(self.text))
