"""Wave 3 tests for pyproject lint/type config and AST gate script."""

from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]

REPO_ROOT = Path(__file__).resolve().parent.parent
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"
GATE_SCRIPT = REPO_ROOT / "scripts" / "check_types_and_lint.py"


def _cyclomatic_complexity(node: ast.AST) -> int:
    """Compute McCabe-style cyclomatic complexity for a function AST node."""
    complexity = 1
    branch_nodes = (
        ast.If,
        ast.For,
        ast.AsyncFor,
        ast.While,
        ast.With,
        ast.AsyncWith,
        ast.ExceptHandler,
        ast.IfExp,
        ast.Assert,
    )
    for child in ast.walk(node):
        if isinstance(child, branch_nodes):
            complexity += 1
        elif isinstance(child, ast.BoolOp):
            complexity += max(0, len(child.values) - 1)
        elif isinstance(child, ast.comprehension):
            complexity += 1 + len(child.ifs)
    return complexity


def test_pyproject_dev_dependencies_and_tool_configs() -> None:
    """Verify dev extras, [tool.ruff.lint], and [tool.mypy] settings."""
    data = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    dev_deps = data["project"]["optional-dependencies"]["dev"]
    assert "ruff>=0.6" in dev_deps
    assert "mypy>=1.11" in dev_deps
    assert "hypothesis>=6.100.0" in dev_deps

    ruff_select = data["tool"]["ruff"]["lint"]["select"]
    for family in ("E", "F", "W", "I", "B"):
        assert family in ruff_select

    mypy_cfg = data["tool"]["mypy"]
    assert mypy_cfg["check_untyped_defs"] is True
    assert mypy_cfg["no_implicit_optional"] is True


def test_check_types_and_lint_ast_only_exits_zero() -> None:
    """Verify scripts/check_types_and_lint.py --ast-only exits 0."""
    proc = subprocess.run(
        [sys.executable, str(GATE_SCRIPT), "--ast-only"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}\nstdout: {proc.stdout}"
    assert "AST gate passed" in proc.stdout


def test_check_types_and_lint_core4_ast_limits() -> None:
    """Verify every function in check_types_and_lint.py obeys LOC<=60, CC<=15, params<=6."""
    tree = ast.parse(GATE_SCRIPT.read_text(encoding="utf-8"), filename=str(GATE_SCRIPT))
    funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    assert funcs, "Expected functions in check_types_and_lint.py"

    for fn in funcs:
        loc = (fn.end_lineno or fn.lineno) - fn.lineno + 1
        cc = _cyclomatic_complexity(fn)
        params = len(fn.args.posonlyargs) + len(fn.args.args) + len(fn.args.kwonlyargs)
        if fn.args.vararg is not None:
            params += 1
        if fn.args.kwarg is not None:
            params += 1

        assert loc <= 60, f"{fn.name} LOC={loc} exceeds 60"
        assert cc <= 15, f"{fn.name} CC={cc} exceeds 15"
        assert params <= 6, f"{fn.name} params={params} exceeds 6"


def test_no_github_workflow_edits_in_git_status() -> None:
    """Verify Wave 3 type/error gates do not modify .github/workflows/**."""
    proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return
    workflow_changes = [
        line for line in proc.stdout.splitlines() if ".github/workflows/" in line.replace("\\", "/")
    ]
    assert not workflow_changes, f"Unexpected workflow changes: {workflow_changes}"
