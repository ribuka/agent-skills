"""Check two repository rules that written instructions alone did not enforce.

- Rule A (AGENTS.md, Python): a script does not run an executable by its bare name.
- Rule B (.agents/docs/python.md, Tests): doc tests do not add slices by heading or step.

Prints `code rules OK` and exits 0, or prints one line per violation and exits 1.

Run with: uv run --no-project .github/scripts/check_code_rules.py
"""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SELF = ".github/scripts/check_code_rules.py"

SUBPROCESS_FUNCTIONS = {"run", "Popen", "call", "check_call", "check_output"}

DOC_TEST_PATTERNS = ("skills/*/tests/test_*.py", "hooks/*/tests/test_*.py")
SLICE_METHODS = {"split", "rsplit", "partition", "rpartition", "index", "rindex", "find", "rfind"}
SLICE_MARKER = re.compile(r"^\n*(#{1,6} |\d+\. |(- )?\*\*)")
# Slices that existed when the rule got this check. Lower a limit when a test
# drops slices; never raise one. A file not listed here has the limit 0.
SLICE_LIMITS = {
    "skills/ci-trimmer/tests/test_ci_trimmer_docs.py": 13,
    "skills/detoxer/tests/test_detoxer_docs.py": 36,
    "skills/implement-review-merge/tests/test_implement_review_merge_docs.py": 73,
    "skills/lookback/tests/test_lookback_docs.py": 9,
    "skills/refine-issue/tests/test_refine_issue_docs.py": 22,
    "skills/review-reset/tests/test_review_reset_docs.py": 1,
}


def tracked_python_files() -> list[str]:
    """Return the repository-relative paths of the Python files git tracks."""
    git = shutil.which("git")
    if not git:
        raise OSError("git not found")
    completed = subprocess.run([git, "ls-files", "-z", "*.py"], cwd=ROOT, capture_output=True,
                               text=True, encoding="utf-8", errors="surrogateescape")
    if completed.returncode != 0:
        raise OSError(f"git ls-files failed: {' '.join(completed.stderr.split())}")
    return [path for path in completed.stdout.split("\0") if path]


def read_error(path: str, error: OSError) -> str:
    return f"{path}: cannot read: {error.strerror}; make the file readable or remove it from git"


def parse_error(path: str, error: SyntaxError | ValueError) -> str:
    reason = f"{error.msg} (line {error.lineno})" if isinstance(error, SyntaxError) else str(error)
    return f"{path}: cannot parse: {reason}; fix the syntax"


def bare_executable(call: ast.Call) -> str | None:
    """Return the command name a subprocess call passes as a literal, if any."""
    function = call.func
    if not (isinstance(function, ast.Attribute) and function.attr in SUBPROCESS_FUNCTIONS
            and isinstance(function.value, ast.Name) and function.value.id == "subprocess"):
        return None
    command = call.args[0] if call.args else next(
        (keyword.value for keyword in call.keywords if keyword.arg == "args"), None)
    if isinstance(command, (ast.List, ast.Tuple)) and command.elts:
        command = command.elts[0]
    if isinstance(command, ast.Constant) and isinstance(command.value, str):
        return command.value
    return None


def check_executables(path: str) -> list[str]:
    """Rule A: report every subprocess call in the file that names its executable."""
    try:
        tree = ast.parse((ROOT / path).read_bytes())
    except OSError as error:
        return [read_error(path, error)]
    except (SyntaxError, ValueError) as error:
        return [parse_error(path, error)]
    found = [(node.lineno, name) for node in ast.walk(tree) if isinstance(node, ast.Call)
             and (name := bare_executable(node)) is not None]
    return [f"{path}:{line}: {json.dumps(name, ensure_ascii=False)} is a bare executable name; "
            "resolve it with shutil.which and pass the resolved path" for line, name in sorted(found)]


def is_slice(node: ast.AST) -> bool:
    """Whether the node is a string method call that cuts at a heading, step, or bold label."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in SLICE_METHODS and node.args):
        return False
    marker = node.args[0]
    if isinstance(marker, ast.JoinedStr) and marker.values:
        marker = marker.values[0]
    return (isinstance(marker, ast.Constant) and isinstance(marker.value, str)
            and SLICE_MARKER.match(marker.value) is not None)


def count_slices(tree: ast.Module) -> int:
    """Count the slices in a doc test, and the calls of its helpers that slice."""
    nodes = list(ast.walk(tree))
    helpers = {node.name for node in nodes
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
               and not node.name.startswith("test_") and any(map(is_slice, ast.walk(node)))}
    return sum(is_slice(node) or (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                                  and node.func.id in helpers) for node in nodes)


def check_doc_slices() -> Iterator[str]:
    """Rule B: report every doc test whose number of slices differs from its limit."""
    paths = {path.relative_to(ROOT).as_posix()
             for pattern in DOC_TEST_PATTERNS for path in ROOT.glob(pattern)}
    for path in sorted(paths | SLICE_LIMITS.keys()):
        if path not in paths:
            yield f"{path}: file not found; remove its line from SLICE_LIMITS in {SELF}"
            continue
        limit = SLICE_LIMITS.get(path, 0)
        try:
            source = (ROOT / path).read_bytes()
            is_doc_test = b"SKILL.md" in source or b"references" in source
            count = count_slices(ast.parse(source)) if is_doc_test else 0
        except OSError as error:
            yield read_error(path, error)
            continue
        except (SyntaxError, ValueError) as error:
            yield parse_error(path, error)
            continue
        if count > limit:
            yield (f"{path}: {count} doc slices by heading or step, limit {limit}; "
                   "check mechanical promises instead (.agents/docs/python.md, Tests)")
        elif count < limit:
            yield f"{path}: {count} doc slices, limit {limit}; lower the limit to {count} in {SELF}"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        scripts = [path for path in tracked_python_files() if "tests" not in path.split("/")[:-1]]
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    violations = [violation for path in scripts for violation in check_executables(path)]
    violations += check_doc_slices()
    print("\n".join(violations) if violations else "code rules OK")
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
