#!/usr/bin/env python3
"""Static AST, config, and optional ruff/mypy gate for MeshScout.

Runs standalone with Python stdlib when ``--ast-only`` is passed.
"""

from __future__ import annotations

import argparse
import ast
from pathlib import Path
import shutil
import subprocess
import sys
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]

REPO_ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN_CORE_IMPORTS = frozenset(
    {
        "requests",
        "httpx",
        "urllib",
        "socket",
        "subprocess",
        "fastapi",
        "uvicorn",
        "ftplib",
        "smtplib",
    }
)
ADAPTER_INVENTORY_FILES = (
    "pack_builder.py",
    "pack_client.py",
    "tower_ingest.py",
    "source_fetch.py",
)


def validate_pyproject(pyproject_path: Path) -> list[str]:
    """Validate [tool.ruff] and [tool.mypy] sections in pyproject.toml."""
    if not pyproject_path.is_file():
        return [f"Missing pyproject.toml at {pyproject_path}"]

    try:
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return [f"Invalid pyproject.toml: {exc}"]

    errors: list[str] = []
    tool = data.get("tool", {})
    ruff = tool.get("ruff")
    mypy = tool.get("mypy")
    if not isinstance(ruff, dict):
        errors.append("Missing [tool.ruff] section in pyproject.toml")
    elif not isinstance(ruff.get("lint"), dict) or not ruff["lint"].get("select"):
        errors.append("Missing [tool.ruff.lint].select in pyproject.toml")

    if not isinstance(mypy, dict):
        errors.append("Missing [tool.mypy] section in pyproject.toml")
    else:
        if mypy.get("check_untyped_defs") is not True:
            errors.append("[tool.mypy].check_untyped_defs must be true")
        if mypy.get("no_implicit_optional") is not True:
            errors.append("[tool.mypy].no_implicit_optional must be true")

    return errors


def _parse_python_file(path: Path) -> tuple[ast.Module | None, str | None]:
    """Parse a Python file into an AST, returning (tree, error)."""
    try:
        source = path.read_text(encoding="utf-8")
        return ast.parse(source, filename=str(path)), None
    except (OSError, SyntaxError) as exc:
        return None, f"{path}: {exc}"


def _check_core_imports(path: Path, tree: ast.Module) -> list[str]:
    """Return forbidden I/O import violations for a core module."""
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".")[0]
                if root_mod in FORBIDDEN_CORE_IMPORTS:
                    violations.append(f"{path.name}:{node.lineno} forbidden import '{alias.name}'")
        elif isinstance(node, ast.ImportFrom) and node.module:
            root_mod = node.module.split(".")[0]
            if root_mod in FORBIDDEN_CORE_IMPORTS:
                violations.append(f"{path.name}:{node.lineno} forbidden import '{node.module}'")
    return violations


def _count_broad_excepts(tree: ast.Module) -> int:
    """Count bare except and except Exception handlers in an AST."""
    count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if node.type is None or (isinstance(node.type, ast.Name) and node.type.id == "Exception"):
                count += 1
    return count


def run_ast_checks(repo_root: Path) -> tuple[list[str], dict[str, int]]:
    """Run syntax, core import-layer, and broad-except inventory checks."""
    errors = validate_pyproject(repo_root / "pyproject.toml")
    inventory: dict[str, int] = {"core_broad_excepts": 0, "adapter_broad_excepts": 0}
    src_root = repo_root / "src" / "meshscout"
    if not src_root.is_dir():
        errors.append(f"Missing source directory: {src_root}")
        return errors, inventory

    for py_file in sorted(src_root.rglob("*.py")):
        tree, parse_err = _parse_python_file(py_file)
        if parse_err is not None or tree is None:
            errors.append(parse_err or f"Failed parsing {py_file}")
            continue
        rel = py_file.relative_to(src_root)
        if rel.parts[0] == "core":
            errors.extend(_check_core_imports(py_file, tree))
            core_broad = _count_broad_excepts(tree)
            inventory["core_broad_excepts"] += core_broad
            if core_broad > 0:
                errors.append(
                    f"{py_file.relative_to(repo_root)} has {core_broad} broad except handler(s); "
                    "src/meshscout/core/ requires 0"
                )
        elif rel.parts[0] == "adapters" and py_file.name in ADAPTER_INVENTORY_FILES:
            inventory["adapter_broad_excepts"] += _count_broad_excepts(tree)

    return errors, inventory


def _run_external_tool(cmd: list[str], cwd: Path) -> int:
    """Run an external linter/typechecker if installed; skip gracefully if missing."""
    exe = shutil.which(cmd[0])
    if exe is None:
        print(f"Note: {cmd[0]} not installed; skipping.", file=sys.stderr)
        return 0
    proc = subprocess.run([exe, *cmd[1:]], cwd=str(cwd), check=False)
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for type and lint gates."""
    parser = argparse.ArgumentParser(description="MeshScout type, lint, and AST gate.")
    parser.add_argument("--ast-only", action="store_true", help="Run stdlib AST and config checks only.")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help="Repository root path.")
    args = parser.parse_args(argv)

    errors, inventory = run_ast_checks(args.repo_root)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    print(
        "AST gate passed: pyproject.toml valid, core I/O clean, "
        f"broad except inventory (core={inventory['core_broad_excepts']}, "
        f"adapters={inventory['adapter_broad_excepts']})."
    )
    if args.ast_only:
        return 0

    ruff_rc = _run_external_tool(["ruff", "check", "src", "tests", "scripts"], args.repo_root)
    mypy_rc = _run_external_tool(["mypy", "src/meshscout"], args.repo_root)
    return 1 if (ruff_rc != 0 or mypy_rc != 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
