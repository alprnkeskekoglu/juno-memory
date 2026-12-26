"""A small shell reader: the words, redirects and operators of a Bash command.

It keeps what a flat word list loses and attribution needs (#118): a redirect inside quotes or a
heredoc body is text, `2>&1` writes no file, and `$(...)` runs commands of its own. It does not
expand anything; a word names its substitutions with `MARK` and `Word.subs` holds their tokens."""

import re
from dataclasses import dataclass, field

MARK = "\0"  # stands in a word's text for its next command substitution
SPACE = " \t\r"
BREAKS = frozenset(" \t\r\n;&|<>()")
PLAIN_RE = re.compile(r"[^\s;&|<>()'\"`$\\]+")
OPERATOR_RE = re.compile(r"&>>|&>|&&|;;&|;;|;&|\|\||\|&|>>|>\||>&|<<<|<<-|<<|<&|<>|[;&|<>()]")
WRITES = frozenset({">", ">>", ">|", "&>", "&>>", ">&", "<>"})
READS = frozenset({"<", "<&", "<<<"})


class Unclosed(ValueError):
    """A quote or a substitution that does not end: the rest cannot be told apart."""


@dataclass
class Word:
    text: str = ""
    subs: list[list[Token]] = field(default_factory=list)
    quoted: bool = False


@dataclass(frozen=True)
class Op:
    text: str


@dataclass(frozen=True)
class Redirect:
    op: str
    target: Word


type Token = Word | Op | Redirect


class Reader:
    def __init__(self, text: str) -> None:
        self.text = text
        self.at = 0

    def peek(self, size: int = 1) -> str:
        return self.text[self.at : self.at + size]

    def tokens(self, closing: bool = False) -> list[Token]:
        """The tokens up to the end, or up to the `)` that closes a substitution."""
        found: list[Token] = []
        heredocs: list[tuple[str, bool]] = []
        depth = 0
        while self.at < len(self.text):
            ch = self.peek()
            if ch in SPACE:
                self.at += 1
            elif ch == "\n":
                self.at += 1
                self.skip_heredocs(heredocs)
                heredocs = []
                found.append(Op(";"))
            elif ch == "#":
                end = self.text.find("\n", self.at)
                self.at = len(self.text) if end < 0 else end
            elif self.peek(2) == "\\\n":
                self.at += 2
            elif self.peek(2) == "((":
                self.arithmetic()
            elif self.peek(2) in ("<(", ">("):
                self.at += 2
                found.append(Word(MARK, [self.tokens(closing=True)]))
            elif (match := OPERATOR_RE.match(self.text, self.at)) is None:
                found.append(self.word())
            else:
                op = match.group()
                self.at = match.end()
                if op == ")" and closing and depth == 0:
                    return found
                depth += (op == "(") - (op == ")")
                if op in ("<<", "<<-"):
                    heredocs.append((self.target().text, op == "<<-"))
                elif op in WRITES or op in READS:
                    self.redirect(found, op)
                else:
                    found.append(Op(op))
        if closing:
            raise Unclosed("substitution")
        return found

    def target(self) -> Word:
        while self.peek() and self.peek() in SPACE:
            self.at += 1
        return self.word() if self.peek() and self.peek() not in BREAKS else Word()

    def redirect(self, found: list[Token], op: str) -> None:
        last = found[-1] if found else None
        before = self.text[self.at - len(op) - 1 : self.at - len(op)]
        if isinstance(last, Word) and last.text.isdigit() and before == last.text[-1:]:
            found.pop()  # the file descriptor of `2>`
        target = self.target()
        if op != ">&" or not (target.text.rstrip("-").isdigit() or target.text == "-"):
            found.append(Redirect(op, target))

    def skip_heredocs(self, heredocs: list[tuple[str, bool]]) -> None:
        for ending, tabs in heredocs:
            while self.at < len(self.text):
                end = self.text.find("\n", self.at)
                end = len(self.text) if end < 0 else end
                line = self.text[self.at : end]
                self.at = min(end + 1, len(self.text))
                if (line.lstrip("\t") if tabs else line).rstrip("\r") == ending:
                    break

    def arithmetic(self) -> None:
        end = self.text.find("))", self.at)
        if end < 0:
            raise Unclosed("arithmetic")
        self.at = end + 2

    def word(self) -> Word:
        word = Word()
        parts: list[str] = []
        while self.at < len(self.text):
            ch = self.peek()
            if ch in BREAKS:
                break
            match = PLAIN_RE.match(self.text, self.at)
            if match:
                parts.append(match.group())
                self.at = match.end()
            elif ch == "'" or self.peek(2) == "$'":
                word.quoted = True
                parts.append(self.single(ch == "$"))
            elif ch == '"':
                word.quoted = True
                self.at += 1
                self.double(word, parts)
            elif ch == "\\":
                parts.append(self.peek(2)[1:].replace("\n", ""))
                self.at += 2
            elif ch in "$`":
                self.dollar(word, parts)
            else:  # a space character the shell does not split on
                parts.append(ch)
                self.at += 1
        word.text = "".join(parts)
        return word

    def single(self, ansi: bool) -> str:
        start = self.at + (2 if ansi else 1)
        end = start
        while True:
            end = self.text.find("'", end)
            if end < 0:
                raise Unclosed("quote")
            if not ansi or not self.text[start:end].endswith("\\"):
                break
            end += 1
        self.at = end + 1
        return self.text[start:end]

    def double(self, word: Word, parts: list[str]) -> None:
        while self.at < len(self.text):
            ch = self.peek()
            if ch == '"':
                self.at += 1
                return
            if ch == "\\":
                pair = self.peek(2)
                parts.append(pair[1:].replace("\n", "") if pair[1:] in '$`"\\\n' else pair)
                self.at += 2
            elif ch in "$`":
                self.dollar(word, parts)
            else:
                parts.append(ch)
                self.at += 1
        raise Unclosed("quote")

    def dollar(self, word: Word, parts: list[str]) -> None:
        """`$(...)`, `` `...` ``, `$((...))`, or a `$` that stays as it is."""
        if self.peek() == "`":
            end = self.at + 1
            while end < len(self.text) and self.text[end] != "`":
                end += 2 if self.text[end] == "\\" else 1
            if end >= len(self.text):
                raise Unclosed("substitution")
            inner = self.text[self.at + 1 : end].replace("\\`", "`")
            self.at = end + 1
            word.subs.append(Reader(inner).tokens())
            parts.append(MARK)
        elif self.peek(3) == "$((":
            self.arithmetic()
            parts.append("$")
        elif self.peek(2) == "$(":
            self.at += 2
            word.subs.append(self.tokens(closing=True))
            parts.append(MARK)
        else:
            parts.append("$")
            self.at += 1


def read(command: str) -> list[Token]:
    return Reader(command).tokens()
