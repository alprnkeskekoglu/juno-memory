import re
from collections.abc import Sequence
from dataclasses import dataclass

from juno.core import fold, mdscan, vaultfmt
from juno.core.errors import FORMAT, LENGTH, PATH, Refused

RUN_MAX = 100
BOM = "\ufeff"
END_RE = re.compile(r"\r\n|\r|\n")
LINE_MIN = 8
LINE_MAX = 300
TASK_LINE_MAX = 1000
NEAR_RATIO = 0.88
TEXT_MAX = {"note": 2000, "idea": 1500, "card": 1500, "procedure": 3000}
FORGET_DENIED = ("rules", "protocol", "_generated", "archive", ".git")
FIX_DENIED_FILES = ("core.md", "juno-brain.toml")
REF_RE = re.compile(r"^(?P<rel>[^:\n]+\.md):(?P<line>[1-9][0-9]{0,5})$")
WRITE_ID_RE = re.compile(r"^w-[0-9a-f]{8}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,59}$")


@dataclass(frozen=True)
class Hunk:
    start: int
    old: list[str]
    new: list[str]


def check_slug(value: str, label: str = "slug") -> str:
    if not SLUG_RE.match(value):
        raise Refused(f"{label} must match ^[a-z0-9][a-z0-9-]{{1,59}}$", FORMAT)
    return value


def check_length(text: str, kind: str) -> None:
    if len(text) > TEXT_MAX[kind]:
        raise Refused(
            f"{kind} text is longer than {TEXT_MAX[kind]} characters "
            f"(got {len(text)}, {len(text) - TEXT_MAX[kind]} over)",
            LENGTH,
        )


def check_line(text: str, label: str, limit: int = LINE_MAX) -> None:
    if not LINE_MIN <= len(text) <= limit:
        miss = f"{len(text) - limit} over" if len(text) > limit else f"{LINE_MIN - len(text)} under"
        raise Refused(
            f"{label} must be {LINE_MIN}-{limit} characters (got {len(text)}, {miss})", LENGTH
        )


def duplicate(lines: list[str], text: str, preset: str) -> tuple[int, bool] | None:
    """(index, exact) of the line that says the same (`sameline`); the first equal one, else the
    first that differs only by a reason."""
    from juno.core import sameline  # late: only a write pays for it

    wanted = fold.fold(text, preset)
    longer: int | None = None
    for index, line in enumerate(lines):
        found = sameline.compare(line, text, preset)
        if found == "equal":
            return index, fold.fold(line, preset) == wanted
        if found and longer is None:
            longer = index
    return None if longer is None else (longer, False)


def hunks(old: str, new: str) -> list[Hunk]:
    import difflib

    a, b = mdscan.rows(old), mdscan.rows(new)
    found: list[Hunk] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            found.append(Hunk(i1, a[i1:i2], b[j1:j2]))
    return found


def encode(items: list[Hunk]) -> list[list[object]]:
    return [[h.start, h.old, h.new] for h in items]


def decode(raw: object) -> list[Hunk]:
    found: list[Hunk] = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, list) and len(item) == 3:
            found.append(Hunk(int(item[0]), [str(x) for x in item[1]], [str(x) for x in item[2]]))
    return found


def as_it_ends(raw: str, old: str, new: str) -> str:
    """`new`, made from `old` (the file `raw` as `store.read_text` gives it), with what that reading
    left out: the BOM and the end of every line that stays."""
    ends = END_RE.findall(raw)
    bom = BOM if raw.startswith(BOM) else ""
    if not (bom or "\r" in raw) or not new:
        return new
    import difflib

    usual = max(set(ends), key=ends.count) if ends else "\n"
    a, b = mdscan.rows(old), mdscan.rows(new)
    given = [usual] * len(b)
    same = difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
    for start, at, size in same:
        given[at : at + size] = [*ends[start : start + size], usual][:size]
    text = "".join(x + end for x, end in zip(b, given, strict=True))
    return bom + (text if new.endswith("\n") else text.removesuffix(given[-1]))


def open_end(raw: str) -> str:
    """The line end the last line of the file lacks; "" when it has one."""
    if not raw or raw.endswith("\n"):
        return ""
    return "\r\n" if "\r\n" in raw else "\n"


def split(text: str, old_way: bool) -> list[str]:
    """`old_way`: as a row of the write log counts lines that has no `cut`."""
    return text.splitlines() if old_way else mdscan.rows(text)


def line_ends(text: str, lines: Sequence[str]) -> list[str]:
    """What ends each of the lines `split` made of the text: not always "\\n" the old way."""
    ends, at = [], 0
    for line in lines:
        at += len(line)
        size = 2 if text.startswith("\r\n", at) else 1
        ends.append(text[at : at + size])
        at += size
    return ends


def odd(text: str) -> bool:
    """Whether a line of the text holds a character `str.splitlines` ends a line at."""
    return any(x in text for x in "\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")


def revert(
    current: str, items: list[Hunk], spots: Sequence[int], old_way: bool = False
) -> str | None:
    """`spots`: where the lines of each hunk (in order) stand in `current` by now."""
    lines = split(current, old_way)
    for h, spot in reversed(list(zip(items, spots, strict=True))):  # from the end: the rest stay
        at = find_run(lines, h.new, spot) if h.new else min(spot, len(lines))
        if at is None:
            return None
        lines[at : at + len(h.new)] = h.old
    end = "\n" if not current or current.endswith("\n") else ""
    return "\n".join(lines) + end if lines else ""


def find_run(lines: list[str], block: list[str], near: int) -> int | None:
    spots = [i for i in range(len(lines) - len(block) + 1) if lines[i : i + len(block)] == block]
    return min(spots, key=lambda i: abs(i - near)) if spots else None


def split_ref(ref: str) -> tuple[str, int]:
    match = REF_RE.match(ref.strip())
    if not match:
        raise Refused("ref must look like <vault-relative file>.md:<line number>", FORMAT)
    rel = match["rel"].replace("\\", "/").lstrip("/")
    if ".." in rel.split("/"):
        raise Refused("ref must stay inside the vault", PATH)
    return rel, int(match["line"])


def check_target(rel: str, forget: bool) -> None:
    # As a Mac opens it: `Rules/global.md` is `rules/global.md`.
    name = fold.nfc(rel).casefold()
    if name.split("/", 1)[0] in FORGET_DENIED or name in FIX_DENIED_FILES:
        raise Refused(f"{rel} is not corrected through fix/forget (rules use `juno rule`)")
    if forget and name == "threads.md":
        raise Refused(
            "close threads with `juno thread close` (--line N --was TEXT --evidence YOUR_WORDS)"
        )


def loose_comment(text: str) -> bool:
    """A comment mark without its other half: it would hide the lines after it, or show those a
    person has hidden."""
    marks = re.findall(r"<!--|-->", text)
    return marks != ["<!--", "-->"] * (len(marks) // 2)


def check_line_fix(line: str) -> None:
    stripped = line.strip()
    if not stripped:
        raise Refused("that line is blank")
    if stripped.startswith(("#", "---", "<!--")):
        raise Refused("only content lines can be fixed or forgotten, not headings or markers")


def core_text(line: str) -> str:
    first = (line[2:] if line.startswith("- ") else line).split(" · ")[0]
    return re.sub(r"\s*\([^()]*\)$", "", first).strip()


SOURCE_RE = re.compile(r"(?:; segment [0-9a-f]{8}|\(user [^()]*, \d{4}-\d{2}-\d{2})\)(?=\.?$)")


def claim(line: str) -> str:
    """What the line says, without the fields and the source in brackets that Juno put after it; the
    source may hold brackets itself. `(on staging)` is part of the claim."""
    text = line.removeprefix("- ").split(" · ")[0].strip()
    end = SOURCE_RE.search(text)
    depth = 0
    for at in range(end.end() - 1 if end else -1, -1, -1):
        depth += (text[at] == ")") - (text[at] == "(")
        if not depth:
            return text[:at].rstrip()
    return text


def join(lines: list[str]) -> str:
    return "\n".join(lines).rstrip("\n") + "\n"


def section_bounds(lines: list[str], section: str) -> tuple[int, int] | None:
    """[start, end) of the lines under `## section`."""
    mask = vaultfmt.fence_mask(lines)
    head = f"## {section}"
    at = next((i for i, x in enumerate(lines) if not mask[i] and x.strip() == head), None)
    if at is None:
        return None
    after = (i for i in range(at + 1, len(lines)) if not mask[i] and lines[i].startswith("## "))
    return at + 1, next(after, len(lines))


def add_item(
    text: str,
    line: str,
    preset: str,
    section: str | None = None,
    base: str = "",
    flat: bool = False,
) -> tuple[str, str]:
    """The text with the line as an item of its section or of the file (`itemblock.insert`). It
    takes the place of a near-duplicate only where that is one line that stands under nothing: the
    rest of a longer item belongs to the old words."""
    from juno.core import itemblock, sameline  # late: the hooks read this module and add nothing

    lines = mdscan.rows(text or base)
    start, end = 0, len(lines)
    if section is not None:
        found = section_bounds(lines, section)
        if found is None:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ["", f"## {section}"]
            found = len(lines), len(lines)
        start, end = found
    part = itemblock.Items(lines[start:end])
    items = part.bullets() if flat else itemblock.free(part)
    alone = [i for i in items if part.span(i)[1] == i + 1]
    wanted = claim(line)
    same = duplicate([claim(part.lines[i]) for i in items], wanted, preset)
    if same and (
        same[1] or sameline.compare(claim(part.lines[items[same[0]]]), wanted, preset) == "old"
    ):
        return text, "same"  # the line there says all of it, and the reason too
    near = duplicate([claim(part.lines[i]) for i in alone], wanted, preset)
    if near:
        lines[start + alone[near[0]]] = line
        return join(lines), "updated"
    itemblock.insert(lines, [line], start, end if section is not None else None, flat)
    return join(lines), "added"


def frontmatter(fields: dict[str, str]) -> str:
    return "---\n" + "".join(f"{k}: {v}\n" for k, v in fields.items()) + "---\n"


def set_field(text: str, name: str, value: str) -> str:
    lines = mdscan.rows(text)
    if not lines or lines[0].rstrip() != "---":
        return text
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), None)
    if end is None:
        return text
    for i in range(1, end):
        if lines[i].startswith(name + ":"):
            lines[i] = f"{name}: {value}"
            return join(lines)
    lines.insert(end, f"{name}: {value}")
    return join(lines)


def without_fields(text: str, *names: str) -> str:
    """The text without the front matter keys in `names` and the list lines under them."""
    lines = mdscan.rows(text)
    if not lines or lines[0].rstrip() != "---":
        return text
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), 0)
    heads = tuple(name.casefold() + ":" for name in names)
    out, gone = lines[:1], False
    for line in lines[1:end]:
        gone = line.casefold().startswith(heads) or (gone and under_key(line))
        out += [] if gone else [line]
    return join([*out, *lines[end:]]) if end else text


def under_key(line: str) -> bool:
    """A front matter line that belongs to the key above it."""
    return line[:1] in (" ", "\t") or line.startswith("- ")


def with_field(text: str, name: str, value: str) -> str:
    """The text with front matter key `name` set to `value` (one line): replaced in place with
    any list lines under it, added before the closing `---`, or the front matter made."""
    lines = mdscan.rows(text)
    end = (
        next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), None)
        if lines and lines[0].rstrip() == "---"
        else None
    )
    if end is None:
        return frontmatter({name: value}) + "\n" + text
    for i in range(1, end):
        if lines[i].startswith(name + ":"):
            stop = i + 1
            while stop < end and under_key(lines[stop]):
                stop += 1
            lines[i:stop] = [f"{name}: {value}"]
            return join(lines)
    lines.insert(end, f"{name}: {value}")
    return join(lines)


def closest(lines: list[str], fragment: str, folded: list[str], n: int = 3) -> str:
    """Where `--was` is in the file, or the lines most like it: a retry then aims at the right
    line instead of guessing. `folded` is `lines` folded like `fragment`."""
    import difflib  # late: only a refused fix pays for it

    exact = [i for i, line in enumerate(folded) if fragment and fragment in line]
    if exact:
        return "; --was is on line " + ", ".join(str(i + 1) for i in exact[:n])
    scored = sorted(
        (
            (difflib.SequenceMatcher(None, fragment, line).ratio(), i)
            for i, line in enumerate(folded)
            if line.strip()
        ),
        reverse=True,
    )
    picks = [(i, r) for r, i in scored[:n] if r >= 0.3]
    if not picks:
        return ""
    shown = [f"{i + 1}: {lines[i].strip()[:90]}" for i, _ in picks]
    return "; closest lines: " + " | ".join(shown)
