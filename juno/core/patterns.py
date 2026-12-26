"""The patterns a pitfall line may carry (#119, #126): what is accepted and how it is compiled.

Every reader and writer of a `guard:` or `error:` pattern goes through this module, so the verb
that saves one, the index the hooks read and the replay agree. A pattern runs inside a hook with a
timeout of a few seconds and `re` has none of its own, so the shapes that backtrack without end are
refused here; `adapters/patternrun` bounds the time of the ones that pass."""

import re
import warnings
from collections.abc import Callable, Iterable
from typing import Any

from juno.core import pitfallfmt

CHARS = (3, 200)
MIN_LITERAL = 2  # characters every match must contain: `.*` or `\w+` alone says nothing
MANY = 10  # a repeat this large counts as unbounded for the nesting check
WILDCARDS = 3
SCAN_CHARS = 20000
Search = Callable[[str, str], bool]  # (pattern, text); an adapter passes one with a time limit
FLAGS = re.MULTILINE  # `^` and `$` mean a line: of the error output, or of a long command
DENIAL_RE = re.compile(r"denied|permission", re.I)

# The parse tree of `re` itself: an own scanner would read some pattern differently from the engine.
_parser: Any = getattr(re, "_parser")  # noqa: B009  (private, so typeshed does not know it)


def compiled(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, FLAGS)


def problem(pattern: str) -> str | None:
    """Why `pattern` cannot be saved or run, or None."""
    low, high = CHARS
    if not low <= len(pattern) <= high:
        return f"it must be {low} to {high} characters"
    if "·" in pattern or not pattern.isprintable():
        return "it has a '·', a line break or a control character"
    if pattern != pattern.strip():
        return "it starts or ends with a space"
    if "[[" in pattern:
        return "it has '[[', which the vault reads as a link"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            regex = compiled(pattern)
            tree = _parser.parse(pattern, FLAGS)
    except (re.PatternError, OverflowError, RecursionError, Warning) as error:
        return f"it is not a valid regular expression ({error})"
    if regex.search("") or tree.getwidth()[0] == 0:
        return "it matches the empty string"
    slow = _slow(tree, 1)
    if slow:
        return f"it can take very long on some texts ({slow})"
    if _count(tree, _is_wildcard) > WILDCARDS:
        return f"it can take very long on some texts (more than {WILDCARDS} open wildcards)"
    if literal_chars(pattern) < MIN_LITERAL:
        return "it names no text a match must contain"
    return None


def line_problem(line: str) -> str | None:
    """Why a pitfalls.md line cannot be saved: a pattern it carries is not usable."""
    fields = pitfallfmt.parse(line)
    if fields is None:
        return None
    for label, pattern in ((pitfallfmt.GUARD, fields.guard), (pitfallfmt.ERROR, fields.error)):
        why = problem(pattern) if pattern else None
        if why:
            return f"the `{label}` pattern {pattern!r} is not usable: {why}"
    return None


def usable(pattern: str) -> str:
    """The pattern, or "" when it may not run."""
    return pattern if pattern and problem(pattern) is None else ""


def literal_chars(pattern: str) -> int:
    """How many characters of its own text every match contains: the measure of how specific a
    pattern is."""
    return _literals(_parser.parse(pattern, FLAGS))


def for_denials(pattern: str) -> bool:
    """Written for a denied permission: it names one."""
    return DENIAL_RE.search(pattern) is not None


def search(pattern: str, text: str) -> bool:
    """Whether `pattern` matches `text`: its start and its end when it is long."""
    regex = compiled(pattern)
    return any(regex.search(part) for part in windows(text))


def windows(text: str) -> tuple[str, ...]:
    """The parts of a text that are searched: all of it, or its start and its end."""
    if len(text) <= SCAN_CHARS:
        return (text,)
    half = SCAN_CHARS // 2
    return text[:half], text[-half:]


def _parts(op: str, arg: Any) -> list[Any]:
    """The sub-patterns of one node."""
    if op.endswith("_REPEAT"):
        return [arg[2]]
    if op == "BRANCH":
        return list(arg[1])
    if op == "SUBPATTERN":
        return [arg[-1]]
    if op == "ATOMIC_GROUP":
        return [arg]
    if op in ("ASSERT", "ASSERT_NOT"):
        return [arg[1]]
    if op == "GROUPREF_EXISTS":
        return [part for part in arg[1:] if part is not None]
    return []


def _slow(tree: Iterable[Any], times: int) -> str:
    """The shape that can backtrack without end, or "". `times`: how often the enclosing repeats
    may run this part."""
    for code, arg in tree:
        op = str(code)
        inner = times
        if op.startswith("GROUPREF"):
            return "a backreference"
        if op.endswith("_REPEAT"):
            low, high = int(arg[0]), int(arg[1])
            if times >= MANY and low != high and op != "POSSESSIVE_REPEAT":
                return "a repeat inside a repeat"
            inner = min(times * max(high, 1), MANY)
        if op == "BRANCH" and times >= MANY and not _distinct(arg[1]):
            return "alternatives inside a repeat that can start the same way"
        for part in _parts(op, arg):
            found = _slow(part, inner)
            if found:
                return found
    return ""


def _distinct(branches: Iterable[Any]) -> bool:
    first = [str(b[0][0]) + str(b[0][1]) if len(b) else "" for b in branches]
    literal = all(f.startswith("LITERAL") for f in first)
    return literal and len(set(first)) == len(first)


def _is_wildcard(op: str, arg: Any) -> bool:
    if op not in ("MAX_REPEAT", "MIN_REPEAT") or int(arg[1]) < MANY or len(arg[2]) != 1:
        return False
    code, inner = arg[2][0]
    return str(code) == "ANY" or (str(code) == "IN" and str(inner[0][0]) == "NEGATE")


def _count(tree: Iterable[Any], wanted: Any) -> int:
    found = 0
    for code, arg in tree:
        op = str(code)
        found += bool(wanted(op, arg))
        found += sum(_count(part, wanted) for part in _parts(op, arg))
    return found


def _literals(tree: Iterable[Any]) -> int:
    total = 0
    for code, arg in tree:
        op = str(code)
        if op == "LITERAL":
            total += 1
        elif op == "IN":
            # `[Ee]` stands for one character of text; `[^"]` or `[\w-]` does not.
            total += len(arg) <= 2 and all(str(c) == "LITERAL" for c, _ in arg)
        elif op == "BRANCH":
            total += min((_literals(b) for b in arg[1]), default=0)
        elif op.endswith("_REPEAT"):
            total += min(int(arg[0]), 1) * _literals(arg[2])
        elif op in ("SUBPATTERN", "ATOMIC_GROUP"):
            total += sum(_literals(part) for part in _parts(op, arg))
    return total
