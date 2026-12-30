"""Follow-on remediation verification tests for EPIC-251 / TASK-1881."""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _iter_uses_refs(workflow_path: Path) -> list[tuple[int, str]]:
    """Return (line_number, action_ref) for each `uses:` line in a workflow."""
    refs: list[tuple[int, str]] = []
    pattern = re.compile(r"^\s*(?:-\s*)?uses:\s*([^\s#]+)")
    for lineno, raw_line in enumerate(
        workflow_path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if raw_line.lstrip().startswith("#"):
            continue
        match = pattern.match(raw_line)
        if match:
            refs.append((lineno, match.group(1).strip("'\"")))
    return refs


def test_github_actions_sha_pinning() -> None:
    """Every workflow `uses:` pins a 40-char lowercase hex SHA with zero `@v*` tags."""
    workflows_dir = REPO_ROOT / ".github" / "workflows"
    workflow_files = sorted(workflows_dir.glob("*.yml"))
    assert workflow_files, f"No workflow files found in {workflows_dir}"

    sha_pattern = re.compile(r"^[^@]+@[0-9a-f]{40}$")
    mutable_tag_pattern = re.compile(r"@v\d")
    checked_refs = 0

    for wf in workflow_files:
        for lineno, ref in _iter_uses_refs(wf):
            checked_refs += 1
            assert not mutable_tag_pattern.search(ref), (
                f"{wf.name}:{lineno} uses mutable tag: {ref}"
            )
            assert sha_pattern.match(ref), (
                f"{wf.name}:{lineno} is not pinned to a 40-char hex SHA: {ref}"
            )

    assert checked_refs > 0, "Expected at least one `uses:` reference in workflows"


def test_gitignore_excludes_evidence_and_plans() -> None:
    """`.gitignore` contains `docs/evidence/` and `docs/plans/`."""
    gitignore_path = REPO_ROOT / ".gitignore"
    assert gitignore_path.is_file(), f"Missing {gitignore_path}"
    lines = {
        line.strip()
        for line in gitignore_path.read_text(encoding="utf-8").splitlines()
    }
    assert "docs/evidence/" in lines
    assert "docs/plans/" in lines


def _is_broad_exception_type(node: ast.expr | None) -> bool:
    if isinstance(node, ast.Name):
        return node.id == "Exception"
    if isinstance(node, ast.Tuple):
        return any(_is_broad_exception_type(elt) for elt in node.elts)
    return False


def test_zero_broad_except_exception_in_core() -> None:
    """AST scan and lint script confirm 0 `except Exception` handlers in core/."""
    core_dir = REPO_ROOT / "src" / "meshscout" / "core"
    core_files = sorted(core_dir.glob("*.py"))
    assert core_files, f"No Python files found in {core_dir}"

    violations: list[str] = []
    for py_file in core_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and _is_broad_exception_type(
                node.type
            ):
                violations.append(f"{py_file.name}:{node.lineno}")

    assert not violations, f"Broad `except Exception` in core/: {violations}"

    proc = subprocess.run(
        [sys.executable, "scripts/check_types_and_lint.py", "--ast-only"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"check_types_and_lint.py failed ({proc.returncode}): "
        f"{proc.stdout}\n{proc.stderr}"
    )
    assert "core=0" in proc.stdout, f"Expected core=0 in output, got: {proc.stdout}"


def test_app_js_deduplication_and_module_delegation() -> None:
    """`app.js` stays modular (< 250 LOC), imports v2 ES modules, and has no empty catch/emojis."""
    app_js = REPO_ROOT / "src" / "meshscout" / "web" / "static" / "app.js"
    assert app_js.is_file(), f"Missing {app_js}"
    content = app_js.read_text(encoding="utf-8")
    loc = len(content.splitlines())
    assert loc < 250, f"app.js too large: {loc} LOC"

    required_modules = (
        "./modules/api.js",
        "./modules/chrome_header.js",
        "./modules/chrome_rail.js",
        "./modules/fresnel_drawer.js",
        "./modules/map_engine.js",
        "./modules/panel_plan.js",
        "./modules/panel_optimize.js",
        "./modules/panel_live.js",
        "./modules/panel_field.js",
        "./modules/state.js",
    )
    for mod_ref in required_modules:
        assert mod_ref in content, f"Missing import {mod_ref} in app.js"

    assert loc < 7500, f"Expected app.js < 7500 LOC, got {loc}"

    empty_catch_re = re.compile(r"catch\s*(?:\([^)]*\))?\s*\{\s*\}")
    empty_catches = empty_catch_re.findall(content)
    assert not empty_catches, f"Found empty catch blocks in app.js: {len(empty_catches)}"

    emoji_re = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\uFE0F]")
    emojis = emoji_re.findall(content)
    assert not emojis, f"Found Unicode emojis in app.js: {len(emojis)}"
