"""Issues #117, #123, #124: whatever verb runs, no line a person wrote is lost, copied or put under
other words, and undo gives the bytes back.

Random files hold bullets with nested ones, wrapped lines, lead-ins, headings, tables, fences and
comments. Every written line ends in a word of its own (`tok12`) or in one that several items share
(`tok7` in "only on staging tok7"), and `chains` reads what each of them stands under without any
code of Juno. The second test does the same for undo: the writes go again in a random order, and
every line that stays, a new one too, keeps what it stands under. More seeds: `JUNO_ITEM_SEEDS=1000:3000 python -m unittest tests.test_item_property`."""

import os
import random
import re
from collections import Counter
from collections.abc import Callable

from juno.adapters import overflowio
from tests.test_item_blocks import HEAD, KNOW, QUOTE
from tests.test_overflow_subjects import REL, Base, profile, words

START, STOP = (int(x) for x in os.environ.get("JUNO_ITEM_SEEDS", "0:14").split(":"))
TOKEN_RE = re.compile(r"^(.*?\btok\d+)\b(.*)$")
FRONT_RE = re.compile(r"\A\ufeff?---\n.*?\n---\n", re.S)
BULLET_RE = re.compile(r"[-*] ")
Lines = Counter[tuple[str, ...]]


class File:
    """One random section."""

    def __init__(self, rng: random.Random, name: str) -> None:
        self.rng, self.name, self.count = rng, name, 0
        self.shared = [self.text() for _ in range(2)]
        self.out: list[str] = []

    def text(self) -> str:
        self.count += 1
        tool = f"`{self.name}{self.count}.py` " if self.rng.random() < 0.7 else ""
        return f"{tool}{words(str(self.rng.random()), 3)} tok{self.count}"

    def line(self) -> str:
        return self.rng.choice(self.shared) if self.rng.random() < 0.25 else self.text()

    def fence(self, pad: str) -> list[str]:
        mark = self.rng.choice(("```", "````", "~~~"))
        inner = [f"- {self.text()}", self.rng.choice(("## " + self.text(), "``` " + self.text()))]
        if mark == "```":
            inner[1] = "<!-- " + self.text()
        return [pad + x for x in (f"{mark}sh", *inner, mark)]

    def table(self, pad: str = "") -> list[str]:
        return [pad + x for x in (f"| a | {self.text()} |", "|---|---|", f"| b | {self.text()} |")]

    def item(self, pad: str = "", depth: int = 0) -> list[str]:
        out = [f"{pad}- {self.text()}"]
        for _ in range(self.rng.choice((0, 0, 1, 2))):
            out.append(f"{pad}  but never {self.line()}")
        kind = self.rng.random()
        if kind < 0.3 and depth < 3:
            for _ in range(self.rng.randint(1, 2)):
                out += self.item(pad + "  ", depth + 1)
        elif kind < 0.4:
            out += self.fence(pad + "  ")
        elif kind < 0.5:
            out += ["", *self.table(pad + "  ")]
        elif kind < 0.6:
            out += ["", f"{pad}  Second part {self.text()}."]
        return out

    def part(self) -> list[str]:
        """What stands alone, a blank line around it."""
        items = [x for _ in range(self.rng.randint(1, 3)) for x in self.item()]
        kind = self.rng.randrange(6)
        if kind == 0:
            return self.fence("")
        if kind == 1:
            return self.table()
        if kind == 2:
            return [f"<!-- old {self.text()}", *items, "-->"]
        gap = [""] if self.rng.random() < 0.5 else []
        if kind == 3:
            return [f"### Heading {self.text()}", *gap, *items]
        lead = [f"Never do any of these on a cluster somebody else works on {self.text()}"]
        if self.rng.random() < 0.5:
            lead.append(f"on production {self.text()}")
        return [*lead[:-1], lead[-1] + self.rng.choice((":", ".")), *gap, *items]

    def body(self, parts: int) -> list[str]:
        items = [self.item() for _ in range(self.rng.randint(1, 5))]
        if self.rng.random() < 0.3:
            at = self.rng.randrange(len(items) + 1)
            items[at:at] = [[f"<!-- old {self.text()}", *self.item(), "-->"]]
        out = [x for item in items for x in item]
        for _ in range(parts):
            out += ["", *self.part()]
        return out


def key(line: str) -> str:
    """A written line without its indent, its bullet and what a verb adds at its end."""
    found = TOKEN_RE.match(line.strip().removeprefix("- "))
    return found[1] if found else ""


def full(line: str) -> str:
    """Any line without its indent and its bullet."""
    return line.strip().removeprefix("- ")


def chains(text: str, key: Callable[[str], str] = key) -> Lines:
    """(line, what it stands under, innermost first), for every written line."""
    found: Lines = Counter()
    bullets: list[tuple[int, str]] = []
    head, lead, fence, comment, blank, open_lead = "", "", "", "", True, False
    for raw in FRONT_RE.sub("", text.replace("\r\n", "\n")).split("\n"):
        line, indent = raw.strip(), len(raw) - len(raw.lstrip())
        me = key(raw)
        if comment and not fence:
            found[me, "<!--"] += bool(me)
            comment = "" if line == "-->" else comment
            continue
        if fence:
            place = [fence]
            fence = "" if line == fence else fence
        elif not line:
            blank = True
            continue
        else:
            place = []
            if blank and not indent and bullets and not BULLET_RE.match(line):
                lead = ""  # the list ended
            if blank or BULLET_RE.match(line):
                bullets = [b for b in bullets if b[0] < indent]
            if mark := re.match(r"`{3,}|~{3,}", line):
                fence = mark[0]
            elif line.startswith("<!--"):  # what is in a comment stands under nothing
                found[me, "<!--"] += bool(me)
                comment = "" if "-->" in line else "<!--"
                continue
            elif line.startswith("#"):
                head, lead, bullets = me, "", []  # a heading of the file or of Juno says nothing
            elif not BULLET_RE.match(line) and not indent and not line.startswith("|"):
                begun = lead if open_lead and not blank else ""
                found[me, *(x for x in (begun, head) if x)] += bool(me)
                lead, bullets, open_lead, blank = begun + me, [], True, False
                continue
            open_lead = blank = False
        if me:
            above = [b[1] for b in reversed(bullets)] + [x for x in (lead, head) if x and x != me]
            found[me, *place, *above] += 1
        if not fence and BULLET_RE.match(line):
            bullets.append((indent, me))
    return +found


def tokens(chain: tuple[str, ...]) -> set[str]:
    return set(re.findall(r"tok\d+", " ".join(chain)))


def lines_of(found: Lines) -> Counter[str]:
    out: Counter[str] = Counter()
    for chain, count in found.items():
        out[chain[0]] += count
    return out


def marks(text: str) -> Counter[str]:
    rows = [x.strip() for x in text.split("\n")]
    return Counter(x for x in rows if x in ("```", "````", "~~~", "```sh", "````sh", "~~~sh"))


class Whole(Base):
    maxDiff = None

    def raw(self, rel: str) -> str:
        return self.snapshot().get(rel, b"").decode()

    def everywhere(self) -> tuple[Counter[str], Counter[str]]:
        """Every written line and every fence mark of the vault."""
        texts = [v.decode() for k, v in self.snapshot().items() if k.endswith(".md")]
        lines, fences = Counter[str](), Counter[str]()
        for text in texts:
            lines += lines_of(chains(text))
            fences += marks(text)
        return lines, fences

    def run_verb(self, rng: random.Random) -> tuple[str, int, str]:
        kind = rng.choice(
            ("forget", "forget", "add", "gotchas", "decision", "move", "merge", "overflow", "fix")
        )
        fresh = words(str(rng.random()), 6)
        rel = rng.choice((KNOW, REL))
        rows = self.raw(rel).replace("\r\n", "\n").split("\n")
        live = [i for i, x in enumerate(rows) if key(x)]
        evidence = ("--evidence", QUOTE)
        if kind == "add":
            return kind, *self.juno("knowledge", "add", "--topic", "exports", *evidence, fresh)
        if kind == "gotchas":
            return kind, *self.juno("project", "gotchas", "--repo", "demo", *evidence, fresh)
        if kind == "decision":
            return kind, *self.juno("decision", "--topic", "demo", *evidence, fresh)
        if kind == "overflow":
            if not overflowio.propose(self.cfg, "weekly"):
                return kind, 2, ""
            return kind, *self.accept(self.pending())
        if not live:
            return kind, 2, ""
        at = rng.choice(live)
        was = key(rows[at]).lstrip("-|# ").replace("<!-- ", "")
        if kind == "forget":
            return kind, *self.juno("forget", f"{rel}:{at + 1}", "--was", was, *evidence)
        tops = [i for i in live if rows[i].startswith("- ")]
        if kind == "fix" and tops:
            at = rng.choice([i for i in live if rows[i].lstrip().startswith("- ")])
            ref, said = f"{rel}:{at + 1}", key(rows[at])
            return kind, *self.juno("fix", ref, "--was", said, *evidence, f"{said} is so {fresh}")
        if len(tops) < 2:
            return kind, 2, ""
        two = sorted(rng.sample(tops, 2))
        old = [y for i in two for y in ("--was", rows[i][2:])]
        if kind == "merge":
            ref = f"{rel}:{two[0] + 1},{two[1] + 1}"
            code, out = self.juno("fix", "--merge", ref, *old, *evidence, fresh)
            if not code:  # what stood under the first line stands under the merged one
                first = key(rows[two[0]])
                was_there = self.before[rel].items()
                self.before[rel] = Counter()
                for (me, *above), count in was_there:
                    chain = (me, *("" if x == first else x for x in above))
                    self.before[rel][chain] += count
            return kind, code, out
        rows = self.raw(REL).replace("\r\n", "\n").split("\n")
        tops = [i for i, x in enumerate(rows) if x.startswith("- ") and key(x)]
        if not tops:
            return kind, 2, ""
        at = rng.choice(tops)
        return kind, *self.juno(
            "knowledge", "move", f"{REL}:{at + 1}", "--topic", "tools", "--triggers", "zz-tool",
            "--was", rows[at][2:], *evidence
        )  # fmt: skip

    def check(self, said: str, total: list[Counter[str]]) -> None:
        now = self.everywhere()
        for have, want, what in zip(now, total, ("line", "fence mark"), strict=True):
            self.assertEqual((have - want, want - have), ({}, {}), f"{said}: {what} copied or lost")
        left: Lines = Counter()
        for rel, old in self.before.items():
            stay = chains(self.raw(rel))
            self.assertEqual(dict(stay - old), {}, f"{said}: a line of {rel} changed its place")
            left += old - stay
        for rel in sorted(self.snapshot()):
            if rel in self.before or not rel.endswith(".md"):
                continue
            for chain, count in chains(self.raw(rel)).items():
                if rel.startswith("knowledge/"):
                    self.assertGreaterEqual(left[chain], count, f"{said}: {chain} is not as it was")
                elif len(chain) < 2 or chain[1] not in ("```", "````", "~~~"):
                    # An entry of the archive hangs on no other entry.
                    known = [c for c in left if c[0] == chain[0] and tokens(chain) <= tokens(c)]
                    self.assertGreaterEqual(sum(left[c] for c in known), count, f"{said}: {chain}")

    def test_no_verb_loses_copies_or_turns_a_line(self) -> None:
        self.accepted: Counter[str] = Counter()
        for seed in range(START, STOP):
            with self.subTest(seed=seed):
                self.tearDown()
                self.setUp()  # an empty write log and queue
                self.one(seed)
        if STOP - START < 14:
            return
        for kind in "forget add gotchas decision move merge overflow fix".split():
            self.assertGreater(self.accepted[f"{kind} 0"], 0, self.accepted)

    def one(self, seed: int) -> None:
        rng = random.Random(seed)
        know = HEAD + "\n".join(File(rng, "one").body(rng.randint(0, 3))) + "\n"
        other = File(rng, "two")
        other.count = 1000
        other.shared = [other.text() for _ in range(2)]
        repo = profile(*other.body(rng.randint(0, 2)), "", "### Plain", "")
        for rel, text in ((KNOW, know), (REL, repo)):
            kind = rng.randrange(5)
            text = text.replace("\n", "\r\n") if kind == 0 else text
            text = text.removesuffix("\n") if kind == 1 else text
            text = text.replace(" tok2", "\u2028\x0c\x85 tok2") if kind == 2 else text
            self.put(rel, "")
            with open(self.vp(rel), "wb") as handle:
                handle.write(text.encode())
        first = self.snapshot()
        total = list(self.everywhere())
        self.before = {rel: chains(self.raw(rel)) for rel in (KNOW, REL)}
        written = dict(self.before)
        ids: list[str] = []
        for _ in range(3):
            kind, code, out = self.run_verb(rng)
            self.accepted[f"{kind} {code}"] += 1
            self.assertIn(code, (0, 2), out)
            if code == 0 and (wid := re.search(r"\bw-[0-9a-f]{8}", out)):
                ids.append(wid[0])
            self.check(f"{kind}\n{out}", total)
        rng.shuffle(ids)
        while ids:  # in any order the log allows
            done = next((w for w in ids if self.juno("undo", w)[0] == 0), None)
            self.assertIsNotNone(done, "no write can be undone")
            ids.remove(str(done))
            for rel, old in self.before.items():
                other = chains(self.raw(rel)) - (old | written[rel])
                self.assertEqual(dict(other), {}, f"undo {done} in {rel}")
        now = self.snapshot()
        for rel, data in first.items():
            self.assertEqual(now.get(rel), data, f"undo of {rel}")
        gone = "".join(v.decode() for k, v in now.items() if k not in first and k.endswith(".md"))
        self.assertEqual(chains(gone), Counter(), "undo left lines behind")

    def test_an_undo_leaves_every_other_line_where_it_stands(self) -> None:
        for seed in range(START, STOP):
            with self.subTest(seed=seed):
                self.tearDown()
                self.setUp()
                self.undo_all(random.Random(seed))

    def files(self, rng: random.Random) -> dict[str, str]:
        """A knowledge file and a profile: with items of their own, with nothing but lists under
        a heading or lead-in, or without the section a verb writes to."""
        know, repo = File(rng, "one"), File(rng, "two")
        repo.count = 1000
        repo.shared = [repo.text() for _ in range(2)]
        parts = [x for _ in range(rng.randint(1, 2)) for x in ("", *know.part())]
        body = know.body(1) if rng.random() < 0.4 else parts[1:]
        kind = rng.random()
        if kind < 0.4:
            text = "\n".join(["# demo", "", "## Purpose", *repo.item(), ""])
        elif kind < 0.7:
            text = "\n".join(["# demo", "", "## Gotchas", *repo.part(), "", "## Links", ""])
        else:
            text = profile(*repo.body(1), "", "### Plain", "")
        return {KNOW: HEAD + "\n".join(body) + "\n", REL: text}

    def undo_all(self, rng: random.Random) -> None:
        for rel, text in self.files(rng).items():
            self.put(rel, text.removesuffix("\n") if rng.random() < 0.2 else text)
        first, root, ids = self.snapshot(), dict[str, str](), list[str]()

        def name(line: str) -> str:
            """A corrected line counts as the one it was."""
            line = full(line)
            while line in root:
                line = root[line]
            return line

        seen = {rel: chains(self.raw(rel), name) for rel in (KNOW, REL)}
        for _ in range(rng.randint(3, 6)):
            old = {rel: self.raw(rel).split("\n") for rel in seen}
            if rng.random() < 0.6:
                verb = rng.choice(
                    (
                        ("knowledge", "add", "--topic", "exports"),
                        ("project", "gotchas", "--repo", "demo"),
                        ("decision", "--topic", "demo"),
                    )
                )
                code, out = self.juno(*verb, "--evidence", QUOTE, words(str(rng.random()), 6))
                kind = "add"
            else:
                self.before = {rel: Counter() for rel in seen}
                kind, code, out = self.run_verb(rng)
            if code:
                continue
            ids += re.findall(r"\bw-[0-9a-f]{8}", out)[:1]
            for rel, rows in old.items():
                now = self.raw(rel).split("\n")
                at = next((i for i, (a, b) in enumerate(zip(rows, now)) if a != b), -1)  # noqa: B905
                if kind in ("fix", "merge") and at >= 0:
                    root[full(now[at])] = full(rows[at])
                seen[rel] |= chains(self.raw(rel), name)
        want = ""
        while ids:
            wid = want or rng.choice(ids)
            old_lines = {rel: chains(self.raw(rel), name) for rel in seen}
            code, out = self.juno("undo", wid)
            if code:
                found = re.search(r"`juno undo (w-[0-9a-f]{8})` first", out)
                self.assertTrue(found and found[1] in ids and found[1] != wid, out)
                want = found[1] if found else ""
                continue
            want = ""
            ids.remove(wid)
            for rel, was in old_lines.items():
                now_lines = chains(self.raw(rel), name)
                new, more = now_lines - was, lines_of(now_lines) - lines_of(was)
                self.assertEqual(lines_of(new) - more, {}, f"undo {wid} moved a line of {rel}")
                self.assertEqual(new - seen[rel], {}, f"undo {wid}: a line of {rel} came back")
        now = self.snapshot()
        self.assertEqual({rel: now.get(rel) for rel in first}, first)


del Base
