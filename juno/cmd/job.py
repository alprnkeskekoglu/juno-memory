"""`juno job`: the Iris learning job (`iris-learn`).

`juno job write` runs outside any Claude session (Iris's launchd tick) under the job identity of
`write.guard_job`, like the weekly stale fixer. It only adds or archives lines in private
`knowledge/channel-*` and `knowledge/iris-*` files: private files are never injected, searched or
offered triggers, so what Iris learns stays out of the user's own sessions. Every row cites a job
that Iris's verify command confirms, passes the usual line scans, and the run is undone as one with
`juno undo --run <id>`.

`juno job setup iris-learn` asks the user, in a terminal, how often Iris may write: off, weekly or
daily. Leaving `off` adds the approved exception sentence to the core.md Privacy invariant.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping
from typing import Any

from juno import config
from juno.adapters import checks, fs, gate, writelog
from juno.adapters import env as envmod
from juno.cmd import fix, forget, write
from juno.core import itemblock, linkline, migrate, tomlio, topics, vaultfmt, writegate
from juno.core.errors import CAP, CONFLICT, EVIDENCE, FORMAT, MISSING, PATH, SESSION, USAGE, Refused
from juno.core.ledger import Segment

JOB = checks.IRIS_JOB
ACTOR = f"job:{JOB}"
MODES = ("off", "weekly", "daily")
SOURCE = "iris"
TOPIC_RE = re.compile(r"^(channel|iris)-[a-z0-9][a-z0-9-]{0,62}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
RUN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
BATCH_MAX_BYTES = 256 * 1024
BATCH_MAX_ROWS = 200
LOG_MAX_BYTES = 512 * 1024
OPS = ("add", "forget")


def add_arguments(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="action", required=True)
    put = sub.add_parser("write", help="write a batch of lines as the iris-learn job (no session)")
    put.add_argument("--job", required=True, choices=(JOB,))
    put.add_argument("--run", required=True, help="the run id; `juno undo --run <id>` reverts it")
    put.add_argument(
        "--batch-file",
        required=True,
        help='JSON lines: {"op":"add","topic":"channel-x","text":"...","ref":"<iris job id>"} or '
        '{"op":"forget","topic":"channel-x","line":N,"was":"...","ref":"<iris job id>"}',
    )
    put.add_argument("--json", action="store_true")
    setup = sub.add_parser("setup", help="choose how often the iris-learn job may write (terminal)")
    setup.add_argument("job", choices=(JOB,))
    setup.add_argument("--mode", choices=MODES, help="skip the question")


# ---------------------------------------------------------------- write


def check_id(value: object, label: str) -> str:
    text = str(value or "").strip()
    if not (RUN_RE if label == "run" else ID_RE).match(text):
        raise Refused(f"{label} {text!r} is not a valid id (letters, digits, . _ : -)", FORMAT)
    return text


def check_topic(value: object) -> str:
    topic = writegate.check_slug(str(value or ""), "topic")
    if not TOPIC_RE.match(topic):
        raise Refused(f"topic {topic!r} is outside the iris-learn job (channel-* or iris-*)", PATH)
    return topic


def read_batch(path: str) -> list[dict[str, Any]]:
    raw = fs.read_bytes(path)
    if raw is None:
        raise Refused(f"cannot read the batch file {path}", MISSING)
    if len(raw) > BATCH_MAX_BYTES:
        raise Refused(f"the batch file is over {BATCH_MAX_BYTES} bytes", CAP)
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(raw.decode("utf-8").split("\n"), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            raise Refused(f"batch line {number} is not JSON", FORMAT) from None
        if not isinstance(row, dict):
            raise Refused(f"batch line {number} is not a JSON object", FORMAT)
        rows.append(row)
    if len(rows) > BATCH_MAX_ROWS:
        raise Refused(f"{len(rows)} batch rows (cap {BATCH_MAX_ROWS})", CAP)
    return rows


class Verifier:
    """Asks Iris whether a job id is real: `<verify_cmd> <id>` exits 0. One call per id."""

    def __init__(self, cfg: config.Config) -> None:
        self.cmd = list(cfg.get("iris", "verify_cmd"))
        self.timeout = float(cfg.get_int("iris", "verify_timeout_seconds"))
        self.env = dict(cfg.env)
        self.seen: dict[str, bool] = {}

    def __call__(self, ref: str) -> None:
        if ref not in self.seen:
            self.seen[ref] = self.ask(ref)
        if not self.seen[ref]:
            raise Refused(f"Iris does not confirm job {ref}", EVIDENCE)

    def ask(self, ref: str) -> bool:
        if not self.cmd:
            raise Refused("[iris] verify_cmd is empty", EVIDENCE)
        try:
            done = subprocess.run(
                [*self.cmd, ref],
                capture_output=True,
                timeout=self.timeout,
                env=self.env,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise Refused(f"the verify command failed: {error}", EVIDENCE) from None
        return done.returncode == 0


def private_fields(rel: str, text: str) -> None:
    """An existing target must be a private file without triggers: anything else could be
    injected into the user's sessions."""
    fields, _ = vaultfmt.parse_frontmatter(text)
    if not vaultfmt.is_private(fields):
        raise Refused(f"{rel} is not private (visibility: private); iris-learn leaves it", PATH)
    if topics.field_list(fields.get("triggers"), "none"):
        raise Refused(f"{rel} has triggers; iris-learn writes only untriggered files", PATH)


def add_row(
    cfg: config.Config, seg: Segment, row: dict[str, Any], src: str, extra: dict[str, object]
) -> gate.Result:
    topic = check_topic(row.get("topic"))
    text = gate.scan_line(cfg, str(row.get("text") or ""), "fact")
    rel = f"knowledge/{topic}.md"
    day = write.today()
    old_text = gate.read(cfg, rel)
    if old_text:
        private_fields(rel, old_text)
    head = writegate.frontmatter(
        {
            "topic": topic,
            "visibility": "private",
            "sources": f"[{SOURCE}]",
            "valid_from": day,
            "verified": day,
        }
    )
    old, tail = linkline.detach(old_text)
    new, state = writegate.add_item(
        old, f"- {text} · src: {src} · {day}", write.preset(cfg), base=f"{head}\n# {topic}\n\n"
    )
    if state == "same":
        return gate.Result(None, rel, False)
    if state == "updated":
        raise Refused(
            f"a near-duplicate line is already in {rel}; iris-learn only adds lines "
            "(archive the old one with a forget row first)",
            CONFLICT,
        )
    if tail:
        new = linkline.attach(new, tail)
    return gate.commit(cfg, seg, "knowledge", rel, new, src, extra=extra, run_cap=False)


def forget_row(
    cfg: config.Config, seg: Segment, row: dict[str, Any], src: str, extra: dict[str, object]
) -> gate.Result:
    topic = check_topic(row.get("topic"))
    rel = f"knowledge/{topic}.md"
    text = gate.read(cfg, rel)
    if not text:
        raise Refused(f"{rel} is not in the vault (its last line may be archived)", MISSING)
    private_fields(rel, text)
    number = row.get("line")
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        raise Refused("a forget row needs a line number", USAGE)
    _, lines, index = fix.locate(cfg, f"{rel}:{number}", str(row.get("was") or ""), forget=True)
    if f"· src: {SOURCE} " not in lines[index]:
        raise Refused(f"{rel}:{number} was not written by iris-learn; it stays", PATH)
    if itemblock.span(lines, index)[1] > index + 1:  # a job line is one line
        raise Refused(f"{rel}:{number} has lines below it that iris-learn did not write", PATH)
    return forget.move(cfg, seg, rel, lines, index, src, extra=extra, run_cap=False)


def run_used(cfg: config.Config, rid: str) -> bool:
    return any(r.get("run") == rid and r.get("actor") == ACTOR for r in writelog.read(cfg))


def core_refusal(cfg: config.Config) -> str | None:
    text = gate.read(cfg, "core.md")
    if migrate.iris_has_exception(text):
        return None
    return "core.md Privacy has no Iris learning job exception; run `juno job setup iris-learn`"


def log_path(cfg: config.Config) -> str:
    return os.path.join(cfg.state, "jobs", JOB, "runs.jsonl")


def execute(cfg: config.Config, rid: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply the rows as one run; the result lists each row's outcome."""
    reason = checks.job_refusal(cfg, job=JOB) or core_refusal(cfg)
    if reason:
        raise Refused(reason, SESSION)
    if run_used(cfg, rid):
        raise Refused(f"run {rid} was used before; give a new run id", CONFLICT)
    seg = write.guard_job(cfg, JOB, rid)
    verify = Verifier(cfg)
    # Ask Iris about every job id before the vault lock: the verify command may take seconds.
    for row in rows:
        ref = str(row.get("ref") or "").strip()
        if ID_RE.match(ref) and ref not in verify.seen:
            verify.seen[ref] = verify.ask(ref)
    room = cfg.get_int("iris", "max_changes_per_run")
    extra: dict[str, object] = {"actor": ACTOR, "run": rid}
    out: list[dict[str, Any]] = []
    with write.locked(cfg):
        for number, row in enumerate(rows, 1):
            item: dict[str, Any] = {"row": number, "op": row.get("op")}
            try:
                if room <= 0:
                    raise Refused("run cap reached ([iris] max_changes_per_run)", CAP)
                if row.get("op") not in OPS:
                    raise Refused(f"op must be one of {', '.join(OPS)}", USAGE)
                ref = check_id(row.get("ref"), "ref")
                verify(ref)
                src = f"{SOURCE} {ref}"
                apply = add_row if row["op"] == "add" else forget_row
                res = apply(cfg, seg, row, src, extra)
                item.update(file=res.rel, status="written" if res.changed else "same")
                if res.changed:
                    item["write"] = res.id
                    room -= 1
            except Refused as error:
                item.update(status="refused", reason=str(error))
            out.append(item)
    written = sum(1 for i in out if i["status"] == "written")
    summary = {
        "run": rid,
        "t": round(time.time(), 3),
        "mode": cfg.get_str("iris", "learn"),
        "rows": len(out),
        "written": written,
        "same": sum(1 for i in out if i["status"] == "same"),
        "refused": sum(1 for i in out if i["status"] == "refused"),
    }
    fs.append_log(log_path(cfg), json.dumps(summary, sort_keys=True), LOG_MAX_BYTES)
    return {**summary, "items": out, "undo": f"juno undo --run {rid}" if written else None}


def do_write(cfg: config.Config, args: argparse.Namespace) -> int:
    rid = check_id(args.run, "run")
    result = execute(cfg, rid, read_batch(args.batch_file))
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    for item in result["items"]:
        if item["status"] == "refused":
            print(f"Juno: row {item['row']} refused: {item['reason']}")
    print(
        f"Juno: iris-learn run {rid}: {result['written']} written, {result['same']} already "
        f"there, {result['refused']} refused"
    )
    if result["undo"]:
        print(f"Juno: revert with `{result['undo']}`")
    return 0


# ---------------------------------------------------------------- setup

QUESTION = (
    "How often may Iris write what it learns into your Juno memory?\n"
    "  off     never; you approve each lesson yourself in video-review\n"
    "  weekly  once a week, after Iris's full review\n"
    "  daily   every day (light pass) and weekly (full review)\n"
    "Iris writes only private knowledge/channel-* and knowledge/iris-* files; every run is undoable"
    " with `juno undo --run <id>`.\n"
)


def interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def setup_refusal(env: Mapping[str, str]) -> str | None:
    """Only the user, in a terminal, picks the mode: never launchd, `claude -p` or an agent."""
    if envmod.agent_context(env):
        return "agent context"
    if envmod.test_override(env):
        return None
    if not interactive():
        return "not a terminal; run `juno job setup iris-learn` yourself"
    return None


def ask() -> str:
    sys.stdout.write(QUESTION)
    try:
        answer = input("Mode [off/weekly/daily] (default off): ").strip().lower()
    except EOFError:
        answer = ""
    return answer or "off"


def apply_mode(cfg: config.Config, mode: str) -> list[str]:
    """Write the mode to juno.toml; leaving `off` adds the core.md exception sentence first."""
    lines: list[str] = []
    if mode != "off":
        path = os.path.join(cfg.vault, "core.md")
        raw = fs.read_bytes(path)
        text = (raw or b"").decode("utf-8")
        updated = migrate.add_iris_exception(text)
        if not migrate.iris_has_exception(updated):
            raise Refused("core.md has no Privacy block to extend; see juno doctor", MISSING)
        if updated != text:
            fs.atomic_write(path, updated.encode("utf-8"))
            lines.append("core.md: Privacy now names the Iris learning job exception")
    raw = fs.read_bytes(cfg.path)
    toml = tomlio.set_table_str((raw or b"").decode("utf-8"), "iris", "learn", mode)
    fs.atomic_write(cfg.path, toml.encode("utf-8"), 0o600)
    lines.append(f'config: [iris] learn = "{mode}"')
    return lines


ASKED_MARKER = "iris-learn-asked"


def offer(cfg: config.Config, tty: bool) -> None:
    """`juno init`: ask once for the mode, only when Iris is installed (`iris` on PATH)."""
    marker = os.path.join(cfg.state, ASKED_MARKER)
    if not tty or ("iris", "learn") in cfg.explicit or os.path.exists(marker):
        return
    if shutil.which("iris", path=cfg.env.get("PATH")) is None:
        return
    mode = ask()
    fs.atomic_write(marker, b"asked\n", 0o600)
    if mode not in MODES:
        print("iris learning: left off; choose later with juno job setup iris-learn")
        return
    try:
        for line in apply_mode(cfg, mode):
            print(line)
    except Refused as error:
        print(f"iris learning: left off ({error}); then run juno job setup iris-learn")


def do_setup(cfg: config.Config, args: argparse.Namespace) -> int:
    reason = setup_refusal(cfg.env)
    if reason:
        raise Refused(reason, SESSION)
    mode = args.mode or ask()
    if mode not in MODES:
        raise Refused(f"mode must be one of {', '.join(MODES)}", USAGE)
    for line in apply_mode(cfg, mode):
        print(line)
    return 0


def run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    cfg = config.load(env)
    if not os.path.isdir(cfg.vault):
        sys.stderr.write(f"Juno: vault not found at {cfg.vault}\n")
        return 2
    try:
        if args.action == "write":
            return do_write(cfg, args)
        return do_setup(cfg, args)
    except Refused as error:
        sys.stderr.write(f"Juno: refused: {error}\n")
        return write.REFUSED
