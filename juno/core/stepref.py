"""The steps of a procedure as a script sees them (#133): what stands around them, and what one step
says about another.

Taking steps out of a list is safe only when nothing else speaks about them. "Only on a Friday"
above the list, a paragraph below it or `skip step 4 when it has no images` in step 1 would no
longer be read at the place where it counts. So text of the steps section that belongs to no step
means that there is no script, and a step that names others ends every script those could be in.
When it is unclear which ones it means, it means all of them.
"""

import re
from collections.abc import Sequence

from juno.core import fold, procmatch, procrun

# What ends a list item at the start of a line: a heading, a comment, a quote, another list.
BLOCK_RE = re.compile(r"[#<>|=+*_-]|```|~~~|\d+[.)]")
TITLE_RE = re.compile(r"# .*")
LINK = r"\[\[[^\[\]\n]+\]\](?: \([^()\n]*\))?"
LINKS_RE = re.compile(rf"Links: {LINK}(?:, {LINK})*\s*")

LATIN = str.maketrans("\u0131\u015f\u011f\u00fc\u00f6\u00e7\u2019", "isguoc'", "\u0307")
STEP = r"(?:steps?|adim\w*(?:'\w+)?)"
JOIN = r"\s*(?:-|\u2013|\u2014|,|&|/|to|till|until|through|and|or|ile|ila|ve|veya|ya da)+\s*"
NUMBER = r"#?\d+(?:\.(?=\s)|\.?'\w+)?"
SEVERAL = rf"{NUMBER}(?:{JOIN}(?:{STEP}\s*)?{NUMBER})*"
NAMED_RE = re.compile(
    rf"(?<![\w.]){STEP}\s*(?:no\.?|number|numara)?\s*{SEVERAL}(?!\w)"
    rf"|(?<![\w.]){SEVERAL}\s*(?:numarali|nolu)?\s*{STEP}(?!\w)"
)
UNCLEAR_RE = re.compile(
    rf"(?<!\w)(?:{STEP}|others|(?:the|any|all|every) other(?:s| ones| two| three)?(?=\W*$|[.,;:])"
    r"|digerler\w*|otekiler\w*|oburler\w*)(?!\w)"
)
LATER_RE = re.compile(
    r"(?<!\w)(?:next|following|remaining|remainder|rest|subsequent|below"
    r"|sonraki\w*|kalan\w*|geri\s?kalan\w*|gerisi\w*|devami\w*|asagi\w*|izleyen\w*|takip eden\w*"
    r"|mutea?kip)(?!\w)"
)
LEAD_RE = re.compile(r"\s*next\s*[,:]")  # `Next, open the page` only says that it is its turn


class Steps(list[str]):
    """The numbered steps; `why` says which text around them means that there is no script."""

    why = ""


def steps_of(body: str) -> Steps:
    """The numbered steps, each with the lines that belong to it: those that follow directly or
    are indented. A step with such lines is never scripted itself."""
    found = procrun.STEPS_RE.search(body)
    lines = (found.group(1) if found else body).split("\n")
    steps, open_ = Steps(), False
    for n, line in enumerate(lines):
        if match := procrun.STEP_RE.match(line):
            steps.append(match.group(1))
            open_ = True
        elif not line.strip():
            open_ = False
        elif steps and (line[0].isspace() or (open_ and not BLOCK_RE.match(line))):
            steps[-1] += "\n" + line
        elif LINKS_RE.fullmatch(line) and not (named(line) or unclear(line) or later(line)):
            open_ = False
        elif found or any(x.strip() for x in lines[:n]) or not TITLE_RE.fullmatch(line):
            said = " ".join(line.split())
            said = said if len(said) <= 60 else said[:60] + "\u2026"
            steps.why = steps.why or f"text that belongs to no step stands with them ({said!r})"
    return steps


def plain(step: str) -> str:
    """Folded, without the commands, whose words name no step."""
    return fold.fold(procmatch.CODE_RE.sub(" ` ", step), "multi").translate(LATIN)


def named(step: str) -> set[int]:
    """The numbers of the steps it names, with all those between them."""
    out: set[int] = set()
    for match in NAMED_RE.finditer(plain(step)):
        numbers = [int(x) for x in re.findall(r"\d{1,4}", match.group())]
        out |= set(range(min(numbers), max(numbers) + 1))
    return out


def unclear(step: str) -> bool:
    """It speaks of steps and does not say which."""
    return UNCLEAR_RE.search(NAMED_RE.sub(" ` ", plain(step))) is not None


def later(step: str) -> bool:
    return LATER_RE.search(LEAD_RE.sub(" ", plain(step), count=1)) is not None


def ended(steps: Sequence[str]) -> list[set[int]]:
    """Per step the numbers of the others it speaks of."""
    every = set(range(1, len(steps) + 1))
    out = []
    for number, step in enumerate(steps, 1):
        meant = every if unclear(step) else named(step)
        meant = meant | {n for n in every if n > number and later(step)}
        out.append((meant & every) - {number})
    return out


def free(first: int, last: int, meant: Sequence[set[int]]) -> bool:
    """No step outside `first` to `last` speaks of one of them."""
    inside = range(first, last + 1)
    return not any(
        meant[n - 1].intersection(inside) for n in range(1, len(meant) + 1) if n not in inside
    )


def reasons(steps: Sequence[str]) -> dict[int, str]:
    """Per step that speaks of others, what it does."""
    out = {}
    for number, (step, meant) in enumerate(zip(steps, ended(steps), strict=True), 1):
        if meant:
            some = ", ".join(map(str, sorted(meant)))
            vague = unclear(step) or later(step)
            how = "speaks of other steps, which may be" if vague else "speaks of"
            out[number] = f"it {how} step{'s' if len(meant) > 1 else ''} {some}"
    return out
