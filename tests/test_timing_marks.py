import ast
import os
import unittest
from collections.abc import Callable

from tests.support import REPO, timing_slack

CLOCKS = {"perf_counter", "perf_counter_ns", "monotonic", "monotonic_ns"}
BOUNDS = {"assertLess", "assertLessEqual", "assertGreater", "assertGreaterEqual"}
UPPER = {"assertLess", "assertLessEqual"}


def test_functions(path: str) -> list[tuple[str, ast.FunctionDef, bool]]:
    """(name, function, marked @timing) for every test method of the module."""
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    found = []
    for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
        cls_marked = any(ast.unparse(d) == "timing" for d in cls.decorator_list)
        for fn in cls.body:
            if isinstance(fn, ast.FunctionDef) and fn.name.startswith("test_"):
                marked = cls_marked or any(ast.unparse(d) == "timing" for d in fn.decorator_list)
                found.append((f"{os.path.basename(path)}::{cls.name}.{fn.name}", fn, marked))
    return found


def method_calls(node: ast.AST) -> list[ast.Call]:
    return [
        n for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    ]


def unmarked(path: str) -> list[str]:
    found = []
    for name, fn, marked in test_functions(path):
        calls = {c.func.attr for c in method_calls(fn) if isinstance(c.func, ast.Attribute)}
        if calls & CLOCKS and calls & BOUNDS and not marked:
            found.append(name)
    return found


def unslacked(path: str) -> list[str]:
    """Upper bounds in @timing tests that JUNO_TIMING_SLACK cannot widen."""
    found = []
    for name, fn, marked in test_functions(path):
        if not marked:
            continue
        for call in method_calls(fn):
            if not (isinstance(call.func, ast.Attribute) and call.func.attr in UPPER):
                continue
            bound = call.args[1] if len(call.args) > 1 else None
            names = {
                n.func.id
                for n in ast.walk(bound or ast.Constant(None))
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
            }
            if "slack" not in names:
                found.append(f"{name} line {call.lineno}")
    return found


def scan(check: Callable[[str], list[str]]) -> list[str]:
    tests = os.path.join(REPO, "tests")
    missing: list[str] = []
    for name in sorted(os.listdir(tests)):
        if name.startswith("test_") and name.endswith(".py"):
            missing += check(os.path.join(tests, name))
    return missing


class TimingMarks(unittest.TestCase):
    def test_wall_clock_tests_run_in_the_serial_phase(self) -> None:
        self.assertEqual(scan(unmarked), [], "mark these @timing so they run serially")

    def test_timing_bounds_take_the_ci_slack(self) -> None:
        self.assertEqual(scan(unslacked), [], "wrap these bounds in slack() so CI can widen them")


class Slack(unittest.TestCase):
    def test_multiplier_parses_and_never_tightens(self) -> None:
        self.assertEqual(timing_slack({}), 1.0)
        self.assertEqual(timing_slack({"JUNO_TIMING_SLACK": "4"}), 4.0)
        self.assertEqual(timing_slack({"JUNO_TIMING_SLACK": "2.5"}), 2.5)
        for raw in ("", "0.5", "-3", "fast", "nan"):
            self.assertEqual(timing_slack({"JUNO_TIMING_SLACK": raw}), 1.0, raw)


if __name__ == "__main__":
    unittest.main()
