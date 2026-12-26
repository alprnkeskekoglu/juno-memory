import re
from dataclasses import dataclass

from juno.core import fold, vaultfmt
from juno.core.errors import FORMAT, LENGTH, PATH, Refused

RUN_MAX = 100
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

    a, b = old.splitlines(), new.splitlines()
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


def touched(items: list[Hunk]) -> set[str]:
    return {line for h in items for line in (*h.old, *h.new) if line.strip()}


def revert(current: str, items: list[Hunk]) -> str | None:
    lines = current.splitlines()
    for h in sorted(items, key=lambda x: x.start):  # h.start is in old coordinates: go forward
        if h.new:
            at = find_run(lines, h.new, h.start)
            if at is None:
                return None
            lines[at : at + len(h.new)] = h.old
        else:
            lines[min(h.start, len(lines)) : min(h.start, len(lines))] = h.old
    return "\n".join(lines) + "\n" if lines else ""


def find_run(lines: list[str], block: list[str], near: int) -> int | None:
    spots = [i for i in range(len(lines) - len(block) + 1) if lines[i : i + len(block)] == block]
    return min(spots, key=lambda i: abs(i - near)) if spots else None


def conflicts(mine: list[Hunk], created: bool, later: list[list[Hunk]]) -> bool:
    if created:
        return bool(later)
    lines = {line for h in mine for line in h.new if line.strip()}
    if not lines:
        lines = touched(mine)
    return any(lines & touched(other) for other in later)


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


def add_item(
    text: str,
    line: str,
    preset: str,
    section: str | None = None,
    base: str = "",
    exact: bool = False,
) -> tuple[str, str]:
    """(text, `added`, `updated` or `same`); `exact`: only the same text counts as there."""
    lines = (text or base).splitlines()
    start, end = 0, len(lines)
    mask = vaultfmt.fence_mask(lines)
    if section is not None:
        head = f"## {section}"
        at = next((i for i, x in enumerate(lines) if not mask[i] and x.strip() == head), None)
        if at is None:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ["", head, ""]
            at = len(lines) - 2
        start = at + 1
        mask = vaultfmt.fence_mask(lines)
        end = next(
            (i for i in range(start, len(lines)) if not mask[i] and lines[i].startswith("## ")),
            len(lines),
        )
    items = [i for i in range(start, end) if lines[i].startswith("- ") and not mask[i]]
    said = [claim(lines[i]) for i in items]
    if exact and fold.fold(claim(line), preset) in [fold.fold(x, preset) for x in said]:
        return text, "same"
    found = None if exact else duplicate(said, claim(line), preset)
    if found:
        from juno.core import sameline

        index, equal = found
        have = sameline.compare(claim(lines[items[index]]), claim(line), preset)
        if equal or have == "old":  # the line there says all of it, and the reason too
            return text, "same"
        lines[items[index]] = line
        return join(lines), "updated"
    if items:
        lines.insert(items[-1] + 1, line)
    else:
        spot = start if section is not None else end
        while section is None and spot > 0 and not lines[spot - 1].strip():
            spot -= 1
        block = ["", line] if section is not None else [line]
        if section is not None and spot < len(lines) and lines[spot].strip():
            block.append("")
        lines[spot:spot] = block
    return join(lines), "added"


def frontmatter(fields: dict[str, str]) -> str:
    return "---\n" + "".join(f"{k}: {v}\n" for k, v in fields.items()) + "---\n"


def set_field(text: str, name: str, value: str) -> str:
    lines = text.splitlines()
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
    lines = text.splitlines()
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
    lines = text.splitlines()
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
