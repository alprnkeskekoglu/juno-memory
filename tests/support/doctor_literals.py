"""The strings of a doctor module that name a `juno` command (tests/test_doctor_contract.py)."""

import ast
import os
import re

from tests.support import REPO

COMMAND_RE = re.compile(r"\bjuno ([a-z]+)")


def literals(path: str) -> list[str]:
    """String literals of one module that are code, not docstrings; f-strings keep `{}` holes."""
    with open(os.path.join(REPO, path), encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    skip: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                skip.add(id(first.value))
        if isinstance(node, ast.JoinedStr):
            skip.update(id(part) for part in node.values)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            found.append(node.value)
        elif isinstance(node, ast.JoinedStr):
            found.append(
                "".join(
                    p.value if isinstance(p, ast.Constant) else "{}"
                    for p in node.values
                    if isinstance(p, (ast.Constant, ast.FormattedValue))
                )
            )
    return [x for x in found if COMMAND_RE.search(x)]
