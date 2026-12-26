import os
import re
from typing import Any, NamedTuple

from juno.core import fold, prompts, shellwork
from juno.core.detect import Tickets
from juno.core.redact import redact

WRITE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
ASK_TOOL = "AskUserQuestion"
BOUNDARY_RE = shellwork.COMMIT_RE
PR_URL_RE = re.compile(r"github\.com/[^/\s]+/[^/\s]+/pull/\d+")


def shell_tokens(command: str) -> list[str]:
    import shlex

    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        return list(lexer)
    except ValueError:
        return [t for t in re.split(r"[\s;&|<>()`]+", command) if t]


def expand_home(token: str, home: str) -> str:
    return os.path.expanduser(token.replace("${HOME}", home).replace("$HOME", home))


def bash_path_candidates(tokens: list[str], home: str) -> list[tuple[str, bool]]:
    found: list[tuple[str, bool]] = []
    for i, token in enumerate(tokens):
        if token == "-C" and i > 0 and tokens[i - 1] == "git" and i + 1 < len(tokens):
            target = expand_home(tokens[i + 1], home)
            if "$" not in target:
                found.append((target, True))
        elif token.startswith(("/", "~", "$HOME", "${HOME}")):
            target = expand_home(token, home)
            if "$" not in target:
                found.append((target, False))
    return found


def is_boundary(command: str, stdout: str) -> bool:
    return bool(BOUNDARY_RE.search(command)) or PR_URL_RE.search(stdout) is not None


def commit_dirs(command: str, cwd: str, home: str) -> list[str]:
    """The directories in which a command commits, pushes or opens a pull request: after its
    own `cd` and `git -C`, not the directory the call started in. An unknown one is left out."""
    found = shellwork.events(command, cwd, home)
    return list(dict.fromkeys(e.path for e in found if e.kind == shellwork.COMMIT))


def write_target(tool_in: dict[str, Any]) -> str | None:
    path = tool_in.get("file_path") or tool_in.get("notebook_path")
    return path if isinstance(path, str) and path else None


def asked_questions(tool_in: dict[str, Any]) -> list[dict[str, Any]]:
    questions = tool_in.get("questions")
    return [q for q in questions if isinstance(q, dict)] if isinstance(questions, list) else []


def option_list(question: dict[str, Any]) -> list[str]:
    options = question.get("options")
    labels: list[str] = []
    for option in options if isinstance(options, list) else []:
        label = option.get("label") if isinstance(option, dict) else None
        labels.append(fold.nfc(label) if isinstance(label, str) else "")
    return labels


def option_labels(question: dict[str, Any]) -> set[str]:
    return {label for label in option_list(question) if label}


def split_selection(answer: str, options: set[str]) -> list[str]:
    tokens = answer.split(", ")
    picked: list[str] = []
    other: list[str] = []
    i = 0
    while i < len(tokens):
        end = next(
            (j for j in range(len(tokens), i, -1) if ", ".join(tokens[i:j]) in options), None
        )
        if end is None:
            other.append(tokens[i])
            i += 1
            continue
        if other:
            picked.append(", ".join(other))
            other = []
        picked.append(", ".join(tokens[i:end]))
        i = end
    return picked + ([", ".join(other)] if other else [])


def answer_texts(question: dict[str, Any], answer: object) -> list[str]:
    options = option_labels(question)
    if isinstance(answer, list):
        picked = [fold.nfc(a) for a in answer if isinstance(a, str)]
    elif isinstance(answer, str):
        answer = fold.nfc(answer)
        picked = (
            split_selection(answer, options) if question.get("multiSelect") is True else [answer]
        )
    else:
        return []
    return picked


class Chosen(NamedTuple):
    text: str
    label: bool  # an option's own text, not typed in the `Other` field or as a note
    question: int


def chosen_texts(tool_in: dict[str, Any], response: object) -> list[str]:
    return [one.text for one in chosen(tool_in, response)]


def raw_chosen(tool_in: dict[str, Any], response: object) -> list[Chosen]:
    data = response if isinstance(response, dict) else {}
    raw_answers, raw_notes = data.get("answers"), data.get("annotations")
    answers: dict[str, Any] = raw_answers if isinstance(raw_answers, dict) else {}
    notes: dict[str, Any] = raw_notes if isinstance(raw_notes, dict) else {}
    out: list[Chosen] = []
    for q, question in enumerate(asked_questions(tool_in)):
        name = question.get("question")
        if not isinstance(name, str):
            continue
        labels, note = option_labels(question), notes.get(name)
        out += [Chosen(t, t in labels, q) for t in answer_texts(question, answers.get(name))]
        typed = note.get("notes") if isinstance(note, dict) else None
        if isinstance(typed, str):
            out.append(Chosen(fold.nfc(typed), False, q))
    return out


def chosen(tool_in: dict[str, Any], response: object) -> list[Chosen]:
    """What the user answered, without pastes and secrets."""
    cleaned = (
        one._replace(text=redact(prompts.strip_pastes(one.text)))
        for one in raw_chosen(tool_in, response)
    )
    return [one for one in cleaned if one.text.strip()]


def asked(tool_in: dict[str, Any], response: object) -> list[tuple[int, str, bool]]:
    """Per answered question its number, its options and text, a line each, and whether a paste
    was left out of the answer (`guardconsent` reads what a question was about)."""
    found = raw_chosen(tool_in, response)
    cut = {one.question for one in found if prompts.has_paste(one.text)}
    out = []
    for q, question in enumerate(asked_questions(tool_in)):
        if any(one.question == q for one in found):
            texts = [*option_list(question), str(question.get("question"))]
            out.append((q, redact("\n".join(" ".join(t.split()) for t in texts)), q in cut))
    return out


def ask_rows(tool_in: dict[str, Any], response: object) -> list[dict[str, Any]]:
    data = response if isinstance(response, dict) else {}
    raw = data.get("answers")
    answers: dict[str, Any] = raw if isinstance(raw, dict) else {}
    rows: list[dict[str, Any]] = []
    for q, question in enumerate(asked_questions(tool_in)):
        name = question.get("question")
        if not isinstance(name, str) or name not in answers:
            continue
        options = option_list(question)
        picked_texts = answer_texts(question, answers[name])
        picked = sorted({options.index(t) for t in picked_texts if t in options})
        rows.append(
            {
                "q": q,
                "n_options": len(options),
                "rec": next((i for i, o in enumerate(options) if "(Recommended)" in o), -1),
                "picked": picked,
                "other": any(t not in options for t in picked_texts),
                "multi": question.get("multiSelect") is True,
            }
        )
    return rows


TICKET_FIELDS = frozenset(
    {"issueidorkey", "issuekey", "key", "issue_key", "issue_id_or_key", "ticket", "ticketkey"}
)
RESPONSE_SCAN_CHARS = 8192
MAX_TOOL_KEYS = 5
RESPONSE_KEY_RE = re.compile(r'"key"\s*:\s*"([^"\\]{1,40})"')


def whole_key(tickets: Tickets, value: object) -> str | None:
    if not isinstance(value, str) or tickets.pattern is None or len(value) > 40:
        return None
    match = tickets.pattern.fullmatch(value.strip())
    return match.group(0).upper() if match else None


def response_text(response: object) -> str:
    """Leading text of a tool response (a string, or MCP content blocks), capped."""
    if isinstance(response, dict):
        response = response.get("content", response.get("text"))
    if isinstance(response, str):
        return response[:RESPONSE_SCAN_CHARS]
    out = ""
    if isinstance(response, list):
        for part in response[:20]:
            text = part.get("text") if isinstance(part, dict) else part
            if isinstance(text, str):
                out += text[: RESPONSE_SCAN_CHARS - len(out)]
            if len(out) >= RESPONSE_SCAN_CHARS:
                break
    return out


def tool_ticket_keys(
    tool: object, tool_in: dict[str, Any], response: object, tickets: Tickets
) -> list[str]:
    """Ticket keys an MCP tool call names (input id fields) or, for a create call, returns."""
    if not tickets.enabled or not isinstance(tool, str) or not tool.startswith("mcp__"):
        return []
    found: list[str] = []
    for name, value in tool_in.items():
        if isinstance(name, str) and name.casefold() in TICKET_FIELDS:
            key = whole_key(tickets, value)
            if key and key not in found:
                found.append(key)
    if "create" in tool.casefold():
        if isinstance(response, dict):
            key = whole_key(tickets, response.get("key"))
            if key and key not in found:
                found.append(key)
        for raw in RESPONSE_KEY_RE.findall(response_text(response)):
            key = whole_key(tickets, raw)
            if key and key not in found:
                found.append(key)
    return found[:MAX_TOOL_KEYS]
