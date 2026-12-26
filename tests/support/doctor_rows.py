"""Shared pieces of the doctor contract test (tests/test_doctor_contract.py): the row type, the
typed quote, and the rows added since the main table filled the module (language, empty handoffs,
rule scope, rule duplicates, glossary)."""

from collections.abc import Callable
from dataclasses import dataclass

from tests.support.write import WriteCase

QUOTE = "this is the first typed prompt"

Setup = Callable[[WriteCase], None]


@dataclass(frozen=True)
class Row:
    key: str
    needle: str  # the command as it is written in the doctor source literal
    check: str  # doctor check name
    marker: str  # a piece of the detail that picks this message out
    argv: tuple[str, ...]
    setup: Setup
    lists: bool = False  # the command only lists: the message stays and says so


def turkish_knowledge(case: WriteCase) -> None:
    case.put(
        "knowledge/dil.md",
        "---\ntitle: Dil\nsources: [x]\ntriggers: [dil]\n---\n"
        "- typed prompt bu satır Türkçe yazıldı\n",
    )


def turkish_rule(case: WriteCase) -> None:
    case.put("rules/global.md", "- 2026-01-01 · typed prompt bu kural Türkçe · src: x\n")


def turkish_task(case: WriteCase) -> None:
    case.put(
        "tasks/ABC-12.md",
        "---\njira: ABC-12\ncreated: 2026-01-01\ntitle: Report cleanup\nstatus: dev\n---\n\n"
        "## Decisions\n\n- typed prompt eski raporlara gerek yok bakmaya (user x, 2026-01-01)\n",
    )


def repo_rule(case: WriteCase) -> None:
    case.put("projects/alpha.md", "# alpha\n\n## Purpose\nAlpha service.\n")
    case.put(
        "rules/global.md",
        '- 2026-01-01 · typed prompt runs alpha tests first · src: user abcd1234 · "q"\n',
    )


def duplicate_rules(case: WriteCase) -> None:
    case.put(
        "rules/global.md",
        '- 2026-01-01 · Keep typed prompt summaries under five lines · src: user abcd1234 · "q"\n'
        "- 2026-01-02 · Always keep typed prompt summaries under five lines · "
        'src: user abcd1234 · "q"\n',
    )


def muted_item(case: WriteCase) -> None:
    from juno.adapters import judgeio

    case.set_config("[judge]\nmute = true\n")
    body = "- typed prompt queue is drained at night"
    case.put("knowledge/queue.md", f"---\ntitle: Queue\ntriggers: queue drain\n---\n{body}\n")
    name = "knowledge-queue"
    item = judgeio.items(case.cfg, [name])[name]
    row = {"run": "mute-1234abcd", "sha": item.sha, "rel": item.rel, "text": item.text, "t": 1.0}
    counts = {"reason": "not_relevant", "shown": 20, "not_relevant": 20}
    judgeio.save(case.cfg, judgeio.MUTES_FILE, {"muted": {name: row | counts}})


PITFALL_TEXT = "Use the lease flag"
PITFALL_TAIL = "x; segment abcd1234 · 2026-01-01"


def fires(case: WriteCase, name: str, trigger: str, count: int = 301) -> None:
    import json
    import os
    import time

    now = time.time()
    rows = "".join(
        json.dumps({"t": now - i, "name": name, "trigger": trigger, "agent": "main", "sid": "s"})
        + "\n"
        for i in range(count)
    )
    with open(os.path.join(case.sb.state, "topic-fires.jsonl"), "w", encoding="utf-8") as handle:
        handle.write(rows)


def noisy_knowledge(case: WriteCase) -> None:
    case.put(
        "knowledge/flags.md",
        "---\ntitle: Flags\nsources: [x]\ntriggers: [head, flags-x]\n---\n# Flags\n\n"
        "- The flags-x switch works · src: x · 2026-01-01\n",
    )
    fires(case, "knowledge-flags", "head")


def noisy_pitfall(case: WriteCase) -> None:
    from juno.core import topics

    case.put(
        "pitfalls.md",
        f"# Pitfalls\n\n- {PITFALL_TEXT} · triggers: dev-pipeline, --force-with-lease · "
        f"{PITFALL_TAIL}\n",
    )
    fires(case, topics.pitfall_name(PITFALL_TEXT), "dev-pipeline")


def noisy_topic(case: WriteCase) -> None:
    case.put(
        "rules/topics/typed.md",
        "# Rules: topic:typed\ntriggers: deploy, release-train\n\n"
        "- 2026-01-01 · Keep the output short · src: unquoted\n",
    )
    fires(case, "topic-typed", "deploy", 600)


def noisy_procedure(case: WriteCase) -> None:
    case.put(
        "procedures/ship.md",
        "---\ntitle: Ship it\nupdated: 2026-01-01\nsource: abcd1234\n"
        "triggers: [deploy, make release-train]\n---\n\n1. Run make\n2. Check it\n",
    )
    fires(case, "procedure-ship", "deploy")


def full_threads(case: WriteCase) -> None:
    lines = "".join(f"- [t{n}] question {n} · since 2026-12-01\n" for n in range(30))
    case.put("threads.md", "# Threads\n\n" + lines)
    case.juno("thread", "add", "--tag", "app", "some new open question here")


def empty_files(case: WriteCase) -> None:
    case.put("knowledge/app-old.md", "---\ntitle: x\ntriggers: [batch-run]\n---\n\n# app-old\n")
    case.put("rules/topics/old.md", "# Rules: topic:old\ntriggers: alpha-x\n\n")


def empty_handoff(case: WriteCase) -> None:
    case.put("handoffs/old-demo.md", "# Handoffs · old-demo\n")


FIX = ("fix", "knowledge/dil.md:6", "--was", "bu satır", "--evidence", QUOTE)


def index_behind(case: WriteCase) -> None:
    """An index built, then seven notes added behind its back (no gate write, so no sync)."""
    case.juno("search", "anything")
    for n in range(7):
        case.put(f"notes/lag-{n}.md", f"# Lag {n}\n\nA note the index has not seen.\n")


def iris_without_sentence(case: WriteCase) -> None:
    case.set_config('[iris]\nlearn = "daily"')


def procedure_led_by_a_skill(case: WriteCase) -> None:
    import time

    from juno.adapters import procrunio

    head = f"---\ntitle: Deploy\nupdated: {time.strftime('%Y-%m-%d')}\n---\n\n"
    case.put("procedures/deploy.md", head + "1. Run `make deploy`\n2. Run `make smoke`\n")
    row = {"sid": "s", "t": 1.0, "outcome": "led", "led": "other:deploy", "src": "other"}
    procrunio.save(case.cfg, runs={"deploy": [row]}, led={"deploy": [row]})
    case.set_config("[procedures]\nled_archive_runs = 1")


RUN_STEPS = ("tool start RUN-202601010000 --fast", "tool finish RUN-202601010000")


def literal_run_id(case: WriteCase) -> None:
    case.put(
        "procedures/nightly-run.md",
        "---\ntitle: Run a nightly flow\nupdated: 2026-01-01\nsource: abcd1234\n---\n\n"
        + "".join(f"{n}. {s}\n" for n, s in enumerate(RUN_STEPS, 1)),
    )


OLD_PROCEDURE = "---\ntitle: Old flow\nstatus: archived\n{}---\n\n1. Run `tool go`\n"


def archived_without_reason(case: WriteCase) -> None:
    case.put("procedures/old-flow.md", OLD_PROCEDURE.format(""))


def held_back_flow(case: WriteCase) -> None:
    """#82: a session-end flow was not written, since the archived file calls it a copy."""
    import json
    import os
    import time

    case.put("procedures/old-flow.md", OLD_PROCEDURE.format("archived_reason: copy\n"))
    os.makedirs(os.path.join(case.sb.state, "cards"), exist_ok=True)
    row = {
        "t": time.time(),
        "status": "ok",
        "sections": {"procedures": "dropped:archived_copy"},
        "archived_copy": {"slug": "new-flow", "archived": "old-flow", "reason": "copy"},
    }
    with open(os.path.join(case.sb.state, "cards", "runs.jsonl"), "w", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")


OVERFLOW_ID = "r0f0f0f"


def waiting_flow(case: WriteCase) -> None:
    from tests.support import procflows

    procflows.seen_before(case.cfg, procflows.item("new-flow", procflows.NEW_ONE), 1)


def queued_overflow(case: WriteCase) -> None:
    """#85: the weekly run queued the Gotchas move; the user chose its id."""
    from juno.adapters import overflowio, queues
    from tests.test_gotchas_fit import profile

    case.put("projects/alpha.md", profile())
    overflowio.propose(case.cfg, "weekly")
    queues.update(case.cfg, queues.RULES, lambda q: q[0].update(id=OVERFLOW_ID))
    case.prompt(f"yes, move them: {OVERFLOW_ID}", "pid00009")


def glossary(text: str) -> Setup:
    def setup(case: WriteCase) -> None:
        case.put("glossary.md", text)

    return setup


def skills_over_budget(case: WriteCase) -> None:
    """A tested procedure exported model-invocable, then a budget its listing no longer fits."""
    from juno.adapters import skillsync

    case.put(
        "procedures/deploy.md",
        "---\ntitle: Deploy staging\nupdated: 2026-01-01\nsource: abcd1234\nverified: test\n---"
        "\n\n## Steps\n\n1. Run make deploy-staging\n2. Run ./scripts/smoke.sh\n",
    )
    skillsync.reconcile(case.cfg)
    case.set_config("[skills]\nlisting_chars = 10")


GLOSSARY_REMOVE = ("glossary", "remove", "2", "--evidence", QUOTE)


GLOB_A = "Quote the pattern of a file flag"
GLOB_B = "A star that hits nothing ends the command"
MERGED = (
    "- Quote every pattern with a star · triggers: grep · "
    "zsh: no matches found: --include=*.txt; segment abcd1234 · 2026-11-01"
)


def same_error_pitfalls(case: WriteCase) -> None:
    line = "- {} · triggers: {} · zsh: no matches found: --include=*.{}; segment a · 2026-11-01\n"
    case.put("pitfalls.md", line.format(GLOB_A, "grep", "txt") + line.format(GLOB_B, "star", "md"))


def twin_text_pitfalls(case: WriteCase) -> None:
    line = "- {} of the shop export · triggers: export · evidence; segment a · 2026-11-01\n"
    case.put("pitfalls.md", line.format(GLOB_A) + line.format(GLOB_A + " twice"))


def guarded_pitfalls(*guards: str) -> Setup:
    """Near-duplicate pitfalls, one per guard; an empty one has none."""

    def setup(case: WriteCase) -> None:
        texts = (f"{GLOB_A} of the shop export", f"{GLOB_A} twice of the shop export")
        rows = [
            f"- {text} · triggers: export{f' · guard: {g}' if g else ''} · evidence; segment a "
            "· 2026-11-01\n"
            for text, g in zip(texts, guards, strict=True)
        ]
        case.put("pitfalls.md", "".join(rows))

    return setup


def pair_argv(flag: str, *more: str) -> tuple[str, ...]:
    was = ("--was", GLOB_A, "--was", GLOB_B)
    return ("fix", flag, "pitfalls.md:1,2", *was, "--evidence", QUOTE, *more)


def contradicted_pitfall(case: WriteCase) -> None:
    """A lesson a session contradicted: the stale fixer does not read pitfalls.md."""
    import time

    from juno.adapters import evidenceio, judgeio
    from juno.core import evidence, judge, linekey, topics

    line = f"- {PITFALL_TEXT} · triggers: --force-with-lease · {PITFALL_TAIL}"
    case.put("pitfalls.md", f"# Pitfalls\n\n{line}\n")
    name = topics.pitfall_name(PITFALL_TEXT)
    item = judgeio.items(case.cfg, [name])[name]
    sid = "0000abcd-0000-4000-8000-000000000000"
    judgeio.record(case.cfg, sid, [item], {name: judge.CONTRADICTED}, time.time() - 60)
    mark = {"id": "w-1234abcd", "rel": item.rel, "reasons": [evidence.CONTRADICTED], "t": 1.0}
    spot = evidenceio.spot(item.rel, linekey.key(line))
    evidenceio.save(case.cfg, evidenceio.DOUBTS_FILE, "lines", {spot: mark})


EXTRA_ROWS = (
    Row(
        "contradicted pitfall wrong",
        "juno fix {}",
        "injected items",
        "correct it with `juno fix pitfalls.md:3`",
        (
            *("fix", "pitfalls.md:3", "--was", PITFALL_TEXT, "--evidence", QUOTE),
            f"Never use the lease flag · triggers: --force-with-lease · {PITFALL_TAIL}",
        ),
        contradicted_pitfall,
    ),
    Row(
        "contradicted pitfall right",
        "juno evidence {}",
        "injected items",
        "`juno evidence w-1234abcd --confirm",
        ("evidence", "w-1234abcd", "--confirm", "--evidence", QUOTE),
        contradicted_pitfall,
    ),
    Row(
        "possible duplicates list",
        "juno consolidate",
        "possible duplicates",
        "juno consolidate pitfalls.md",
        ("consolidate", "pitfalls.md"),
        same_error_pitfalls,
        lists=True,
    ),
    Row(
        "possible duplicates merge",
        "juno fix --merge",
        "possible duplicates",
        "juno fix --merge",
        pair_argv("--merge", MERGED),
        same_error_pitfalls,
    ),
    Row(
        "possible duplicates distinct",
        "juno fix --distinct",
        "possible duplicates",
        "juno fix --distinct",
        pair_argv("--distinct"),
        same_error_pitfalls,
    ),
    Row(
        "near duplicate distinct",
        "juno fix --distinct",
        "pitfalls",
        "near-duplicate pair",
        (
            *("fix", "--distinct", "pitfalls.md:1,2", "--was", GLOB_A, "--was", GLOB_A),
            *("--evidence", QUOTE),
        ),
        twin_text_pitfalls,
    ),
    Row(
        "near duplicate beside a guard",
        "juno forget",
        "pitfalls",
        "keep 2, it has a pattern: juno forget pitfalls.md:1 ",
        ("forget", "pitfalls.md:1", "--was", GLOB_A, "--evidence", QUOTE),
        guarded_pitfalls("", "--include="),
    ),
    Row(
        "near duplicates with two guards",
        "juno guard list",
        "pitfalls",
        "both have a guard, keep the one `juno guard list`",
        ("guard", "list"),
        guarded_pitfalls("--exclude=", "--include="),
        lists=True,
    ),
    Row(
        "skill listing",
        "juno procedures sync",
        "skills",
        "over the 10 of",
        ("procedures", "sync"),
        skills_over_budget,
    ),
    Row(
        "overflow move",
        "juno rule accept",
        "pack fit",
        "juno rule accept",
        ("rule", "accept", OVERFLOW_ID),
        queued_overflow,
    ),
    Row(
        "iris sentence",
        "juno job",
        "iris",
        "no Iris learning job exception",
        ("job", "setup", "iris-learn", "--mode", "daily"),
        iris_without_sentence,
    ),
    Row(
        "index behind",
        "juno search",
        "index",
        "files behind the vault",
        ("search", "anything"),
        index_behind,
    ),
    Row(
        "noisy knowledge",
        "juno knowledge triggers",
        "topics",
        "narrow it: juno knowledge triggers",
        ("knowledge", "triggers", "knowledge/flags.md", "--set", "flags-x", "--evidence", QUOTE),
        noisy_knowledge,
    ),
    Row(
        "noisy pitfall",
        "juno fix {}",
        "topics",
        "narrow it: juno fix pitfalls.md",
        (
            "fix",
            "pitfalls.md:3",
            "--was",
            PITFALL_TEXT,
            "--evidence",
            QUOTE,
            f"{PITFALL_TEXT} · triggers: --force-with-lease · {PITFALL_TAIL}",
        ),
        noisy_pitfall,
    ),
    Row(
        "noisy rule topic",
        "juno rule triggers",
        "topics",
        "narrow it: juno rule triggers",
        (
            *("rule", "triggers", "--scope", "topic:typed", "--set", "release-train"),
            *("--quote", QUOTE),
        ),
        noisy_topic,
    ),
    Row(
        "noisy procedure",
        "juno fix {}",
        "topics",
        "narrow it: juno fix procedures/ship.md:5",
        (
            *("fix", "procedures/ship.md:5", "--was", "triggers: [deploy", "--evidence", QUOTE),
            "triggers: [make release-train]",
        ),
        noisy_procedure,
    ),
    Row(
        "threads full",
        "juno thread close",
        "threads",
        "threads.md is full",
        ("thread", "close", "--line", "3", "--was", "question 0", "--evidence", QUOTE),
        full_threads,
    ),
    Row(
        "empty files",
        "juno migrate --empty",
        "empty files",
        "juno migrate --empty",
        ("migrate", "--empty"),
        empty_files,
    ),
    Row(
        "empty handoff",
        "juno migrate --cards",
        "handoffs",
        "hold no card",
        ("migrate", "--cards"),
        empty_handoff,
    ),
    Row(
        "glossary unparsed",
        "juno glossary remove",
        "glossary",
        "cannot be parsed",
        GLOSSARY_REMOVE,
        glossary("- auth = login\n- typed = = prompt\n"),
    ),
    Row(
        "glossary single term",
        "juno glossary remove",
        "glossary",
        "with a single term",
        GLOSSARY_REMOVE,
        glossary("- auth = login\n- lonely\n"),
    ),
    Row(
        "glossary shared term",
        "juno glossary remove",
        "glossary",
        "in two or more groups",
        GLOSSARY_REMOVE,
        glossary("- auth = login\n- login = sign in\n"),
    ),
    Row(
        "rule scope",
        "juno rule move",
        "rules scope",
        "name only one",
        ("rule", "move", "--from", "global", "--to", "repo:alpha", "--quote", QUOTE, "1"),
        repo_rule,
    ),
    Row(
        "rule duplicates",
        "juno rule remove",
        "rules duplicates",
        "say the same in other words",
        ("rule", "remove", "--scope", "global", "--quote", QUOTE, "2"),
        duplicate_rules,
    ),
    Row(
        "language fix",
        "juno fix <file>",
        "language",
        "not in English",
        (*FIX, "- typed prompt this line is in English"),
        turkish_knowledge,
    ),
    Row(
        "language fix task",
        "juno fix <file>",
        "language",
        "not in English",
        (
            "fix",
            "tasks/ABC-12.md:10",
            "--was",
            "eski raporlara",
            "--evidence",
            QUOTE,
            "- typed prompt old reports are out of scope (user x, 2026-01-01)",
        ),
        turkish_task,
    ),
    Row(
        "language rule",
        "juno rule remove",
        "language",
        "not in English",
        ("rule", "remove", "--scope", "global", "--quote", QUOTE, "1"),
        turkish_rule,
    ),
    Row(
        "literal run id",
        "juno procedure --slug",
        "procedures",
        "steps repeat a literal run id",
        (
            "procedure",
            "--slug",
            "nightly-run",
            "--title",
            "Run a nightly flow",
            "--evidence",
            QUOTE,
            *RUN_STEPS,
        ),
        literal_run_id,
    ),
    Row(
        "procedure repeats a skill",
        "juno procedures archive",
        "procedures",
        "repeats another skill",
        (
            "procedures",
            "archive",
            "deploy",
            "--reason",
            "copy",
            "--covered-by",
            "other:deploy",
            "--evidence",
            QUOTE,
        ),
        procedure_led_by_a_skill,
    ),
    Row(
        "archive reason",
        "juno procedures archive",
        "procedures",
        "archived with no reason",
        ("procedures", "archive", "old-flow", "--reason", "copy", "--evidence", QUOTE),
        archived_without_reason,
    ),
    Row(
        "held back flow",
        "juno procedures restore",
        "learning drops",
        "copies of archived files",
        ("procedures", "restore", "old-flow", "--evidence", QUOTE),
        held_back_flow,
    ),
    Row(
        "flows that wait",
        "juno procedures candidates",
        "procedures",
        "wait to repeat",
        ("procedures", "candidates"),
        waiting_flow,
        lists=True,
    ),
    Row(
        "muted item",
        "juno undo --run",
        "injected items",
        "muted (not relevant",
        ("undo", "--run", "mute-1234abcd"),
        muted_item,
    ),
)
