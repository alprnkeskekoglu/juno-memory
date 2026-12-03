import json
import re

HEADER_RE = re.compile(r"^\s*\[")
UNSAFE = ('"', "\\", "\n")


def read_key(text: str, key: str) -> str | None:
    match = re.search(rf'^{re.escape(key)} = "(.*)"$', text, re.M)
    return match.group(1) if match else None


def set_runtime(text: str, python: str, plugin_root: str) -> str:
    for value in (python, plugin_root):
        if any(ch in value for ch in UNSAFE):
            raise ValueError(f"unsupported character in path: {value!r}")
    wanted = {"python": python, "plugin_root": plugin_root}
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == "[runtime]"), None)
    if start is None:
        block = ["[runtime]"] + [f'{k} = "{v}"' for k, v in wanted.items()]
        return "\n".join(block) + "\n" + ("\n" + text if text.strip() else "")
    end = next(
        (i for i in range(start + 1, len(lines)) if HEADER_RE.match(lines[i])),
        len(lines),
    )
    body = lines[start + 1 : end]
    for key, value in wanted.items():
        new_line = f'{key} = "{value}"'
        index = next(
            (i for i, line in enumerate(body) if re.match(rf"^{key}\s*=", line)),
            None,
        )
        if index is None:
            body.insert(0 if key == "python" else len(body), new_line)
        else:
            body[index] = new_line
    return "\n".join(lines[: start + 1] + body + lines[end:]) + "\n"


def runtime_is_first_table(text: str) -> bool:
    for line in text.splitlines():
        if HEADER_RE.match(line):
            return line.strip() == "[runtime]"
    return False


def drop_table(text: str, name: str) -> str:
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == f"[{name}]"), None)
    if start is None:
        return text
    end = next(
        (i for i in range(start + 1, len(lines)) if HEADER_RE.match(lines[i])),
        len(lines),
    )
    rest = lines[:start] + lines[end:]
    while rest and not rest[0].strip():
        rest.pop(0)
    return "\n".join(rest) + "\n" if rest else ""


def set_table_bool(text: str, table: str, key: str, value: bool) -> str:
    new_line = f"{key} = {'true' if value else 'false'}"
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == f"[{table}]"), None)
    if start is None:
        block = [f"[{table}]", new_line]
        head = "\n".join(lines).rstrip("\n")
        return (head + "\n\n" if head else "") + "\n".join(block) + "\n"
    end = next(
        (i for i in range(start + 1, len(lines)) if HEADER_RE.match(lines[i])),
        len(lines),
    )
    body = lines[start + 1 : end]
    index = next((i for i, line in enumerate(body) if re.match(rf"^{key}\s*=", line)), None)
    if index is None:
        body.insert(0, new_line)
    else:
        body[index] = new_line
    return "\n".join(lines[: start + 1] + body + lines[end:]) + "\n"


def set_table_str(text: str, table: str, key: str, value: str) -> str:
    """Set `key` of `[table]` to a string, adding the table when it is missing."""
    new_line = f"{key} = {json.dumps(value)}"
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == f"[{table}]"), None)
    if start is None:
        head = "\n".join(lines).rstrip("\n")
        return (head + "\n\n" if head else "") + f"[{table}]\n{new_line}\n"
    end = next(
        (i for i in range(start + 1, len(lines)) if HEADER_RE.match(lines[i])),
        len(lines),
    )
    body = lines[start + 1 : end]
    index = next((i for i, line in enumerate(body) if re.match(rf"^{key}\s*=", line)), None)
    if index is None:
        body.insert(0, new_line)
    else:
        body[index] = new_line
    return "\n".join(lines[: start + 1] + body + lines[end:]) + "\n"


def set_table_list(text: str, table: str, key: str, items: list[str]) -> str:
    """Set `key` of `[table]` to a list of strings, replacing a list written over several lines."""
    new_line = f"{key} = [{', '.join(json.dumps(i) for i in items)}]"
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == f"[{table}]"), None)
    if start is None:
        head = "\n".join(lines).rstrip("\n")
        return (head + "\n\n" if head else "") + f"[{table}]\n{new_line}\n"
    end = next(
        (i for i in range(start + 1, len(lines)) if HEADER_RE.match(lines[i])),
        len(lines),
    )
    body = lines[start + 1 : end]
    index = next((i for i, line in enumerate(body) if re.match(rf"^{key}\s*=", line)), None)
    if index is None:
        body.insert(0, new_line)
    else:
        last, depth = index, 0
        while True:
            depth += body[last].count("[") - body[last].count("]")
            if depth <= 0 or last + 1 >= len(body):
                break
            last += 1
        body[index : last + 1] = [new_line]
    return "\n".join(lines[: start + 1] + body + lines[end:]) + "\n"
