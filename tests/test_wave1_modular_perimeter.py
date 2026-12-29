"""Wave 1 modular perimeter verification tests for MeshScout (TASK-1863).

Hermetic unit tests covering:
1. FastAPI sub-router mounting, OpenAPI route uniqueness, and monkeypatch surface.
2. CLI parser and dispatch table coverage.
3. MCP schema parity (16 tools, 8 resources, 3 prompts).
4. Core-4 Python AST limits (LOC <= 60, CC <= 15) and JS/HTML module hygiene.
"""

from __future__ import annotations

import ast
from collections import Counter
import importlib
from pathlib import Path
import re
from typing import Any, Iterable, Tuple

from fastapi.routing import APIRoute
import pytest

from meshscout import cli as meshscout_cli
from meshscout.mcp_server import (
    MCP_PROMPTS_MANIFEST,
    MCP_RESOURCES_MANIFEST,
    MCP_TOOLS_MANIFEST,
    MeshScoutMCPServer,
    create_fastmcp_app,
)
from meshscout.web.packs_stage_routes import build_packs_stage_router
from meshscout.web.rf_routes import build_rf_router
from meshscout.web.sites_routes import build_sites_router
from meshscout.web.telemetry_routes import build_telemetry_router

web_app_module = importlib.import_module("meshscout.web.app")

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "src" / "meshscout" / "web"
STATIC_DIR = WEB_DIR / "static"
MODULES_DIR = STATIC_DIR / "modules"

CORE_ROUTE_FILES = (
    WEB_DIR / "sites_routes.py",
    WEB_DIR / "rf_routes.py",
    WEB_DIR / "telemetry_routes.py",
    WEB_DIR / "packs_stage_routes.py",
)

EXPECTED_JS_MODULES = (
    "icons.js",
    "vector_map.js",
    "leaflet_sync.js",
    "fresnel_chart.js",
    "modals_tabs.js",
)

EMPTY_CATCH_RE = re.compile(r"catch\s*(?:\([^)]*\))?\s*\{\s*\}")


def _cyclomatic_complexity(node: ast.AST) -> int:
    """Compute standard McCabe cyclomatic complexity (matching ruff C901 / mccabe)."""
    complexity = 1
    for child in ast.walk(node):
        if isinstance(
            child,
            (
                ast.If,
                ast.For,
                ast.AsyncFor,
                ast.While,
                ast.ExceptHandler,
                ast.IfExp,
            ),
        ):
            complexity += 1
        elif isinstance(child, ast.comprehension):
            complexity += 1 + len(child.ifs)
        elif hasattr(ast, "Match") and isinstance(child, ast.Match):
            complexity += max(0, len(child.cases) - 1)
    return complexity


def _iter_function_metrics(path: Path) -> Iterable[Tuple[str, int, int]]:
    """Yield `(qualified_name, loc, cc)` for every function in `path`."""
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end_lineno = getattr(node, "end_lineno", node.lineno)
            loc = end_lineno - node.lineno + 1
            cc = _cyclomatic_complexity(node)
            yield (node.name, loc, cc)


# ---------------------------------------------------------------------------
# 1. FastAPI sub-router mounting, OpenAPI uniqueness, & monkeypatch surface
# ---------------------------------------------------------------------------


def _iter_api_routes(routes: Iterable[Any]) -> Iterable[APIRoute]:
    """Recursively yield all APIRoute instances from FastAPI routes and included sub-routers."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "routes"):
            yield from _iter_api_routes(route.routes)
        elif hasattr(route, "original_router") and hasattr(route.original_router, "routes"):
            yield from _iter_api_routes(route.original_router.routes)


def test_fastapi_subrouters_mounted_and_routes_unique(tmp_path: Path) -> None:
    """All Wave-1 sub-routers mount onto create_web_app() with unique (method, path) routes."""
    app = web_app_module.create_web_app(
        db_path=tmp_path / "mesh_state.db",
        tower_db_path=tmp_path / "towers.db",
        telemetry_db_path=tmp_path / "telemetry.db",
        hosted_mode=False,
    )

    registered_pairs: list[tuple[str, str]] = []
    for route in _iter_api_routes(app.routes):
        for method in sorted(route.methods or ()):
            registered_pairs.append((method, route.path))

    counts = Counter(registered_pairs)
    duplicates = {pair: count for pair, count in counts.items() if count > 1}
    assert not duplicates, f"Duplicate (method, path) routes detected: {duplicates}"

    registered_set = set(registered_pairs)
    for builder in (
        build_sites_router,
        build_rf_router,
        build_telemetry_router,
        build_packs_stage_router,
    ):
        subrouter = builder()
        sub_pairs = {
            (method, route.path)
            for route in subrouter.routes
            if isinstance(route, APIRoute)
            for method in (route.methods or ())
        }
        assert sub_pairs, f"{builder.__name__} yielded no APIRoute entries"
        missing = sub_pairs - registered_set
        assert not missing, f"{builder.__name__} routes missing from app: {missing}"

    schema = app.openapi()
    assert "paths" in schema and len(schema["paths"]) > 0


@pytest.mark.parametrize(
    "attr_name",
    [
        "_build_fixture_candidate_map",
        "load_regional_fixtures",
        "parse_fcc_asr_bulk",
        "load_civic_highsites",
        "UnifiedTelemetryCache",
    ],
)
def test_web_app_preserves_monkeypatch_attributes(attr_name: str) -> None:
    """Legacy monkeypatch target attributes remain exposed on meshscout.web.app."""
    assert hasattr(web_app_module, attr_name)
    assert getattr(web_app_module, attr_name) is not None


# ---------------------------------------------------------------------------
# 2. CLI dispatch table & subcommand parser coverage
# ---------------------------------------------------------------------------


def test_cli_dispatch_table_matches_parser_subcommands() -> None:
    """build_parser() subcommands align 1:1 with _CLI_COMMAND_HANDLERS."""
    parser = meshscout_cli.build_parser()
    subparsers_actions = [
        action
        for action in parser._actions
        if getattr(action, "choices", None) is not None
    ]
    assert len(subparsers_actions) == 1
    parser_commands = set(subparsers_actions[0].choices.keys())
    handler_commands = set(meshscout_cli._CLI_COMMAND_HANDLERS.keys())

    assert parser_commands == handler_commands
    for cmd_name, handler in meshscout_cli._CLI_COMMAND_HANDLERS.items():
        assert callable(handler), f"Handler for '{cmd_name}' is not callable"


def test_cli_subcommands_help_exits_cleanly() -> None:
    """Every CLI subcommand handles `--help` cleanly with exit code 0."""
    for cmd_name in sorted(meshscout_cli._CLI_COMMAND_HANDLERS.keys()):
        exit_code = meshscout_cli.main([cmd_name, "--help"])
        assert exit_code == 0, f"Subcommand '{cmd_name} --help' returned {exit_code}"

    assert meshscout_cli.main([]) != 0


# ---------------------------------------------------------------------------
# 3. MCP schema parity (16 tools, 8 resources, 3 prompts)
# ---------------------------------------------------------------------------


def test_mcp_schema_parity_counts_and_rpc_dispatch() -> None:
    """MCP server and manifests expose exact counts: 16 tools, 8 resources, 3 prompts."""
    assert len(MCP_TOOLS_MANIFEST) == 16
    assert len(MCP_RESOURCES_MANIFEST) == 8
    assert len(MCP_PROMPTS_MANIFEST) == 3

    server = MeshScoutMCPServer()
    assert len(server._handlers) == 16

    tools_resp = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    resources_resp = server.handle_request(
        {"jsonrpc": "2.0", "id": 2, "method": "resources/list"}
    )
    prompts_resp = server.handle_request(
        {"jsonrpc": "2.0", "id": 3, "method": "prompts/list"}
    )

    assert len(tools_resp["result"]["tools"]) == 16
    assert len(resources_resp["result"]["resources"]) == 8
    assert len(prompts_resp["result"]["prompts"]) == 3

    fastmcp_app = create_fastmcp_app()
    assert fastmcp_app is not None


# ---------------------------------------------------------------------------
# 4. Core-4 Python AST limits & JS/HTML module hygiene
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("route_path", CORE_ROUTE_FILES, ids=lambda p: p.name)
def test_core4_route_modules_within_loc_and_cc_limits(route_path: Path) -> None:
    """Every function in Core-4 route modules stays within LOC <= 60 and CC <= 15."""
    assert route_path.exists(), f"Missing Core-4 route module: {route_path}"
    violations: list[str] = []
    for fn_name, loc, cc in _iter_function_metrics(route_path):
        if loc > 60 or cc > 15:
            violations.append(f"{fn_name}(LOC={loc}, CC={cc})")
    assert not violations, f"{route_path.name} exceeded limits: {', '.join(violations)}"


def test_js_modules_and_app_js_hygiene() -> None:
    """Static JS modules export cleanly and neither modules nor app.js contain empty catch blocks."""
    app_js = STATIC_DIR / "app.js"
    assert app_js.exists(), "Missing static/app.js"
    app_text = app_js.read_text(encoding="utf-8")
    app_empty_catches = EMPTY_CATCH_RE.findall(app_text)
    assert not app_empty_catches, (
        f"Found {len(app_empty_catches)} empty catch block(s) in app.js"
    )

    for module_name in EXPECTED_JS_MODULES:
        mod_path = MODULES_DIR / module_name
        assert mod_path.exists(), f"Missing JS module: {mod_path}"
        mod_text = mod_path.read_text(encoding="utf-8")
        assert mod_text.strip(), f"JS module {module_name} is empty"
        assert (
            "MeshScoutModules" in mod_text or "module.exports" in mod_text
        ), f"JS module {module_name} missing MeshScoutModules/module.exports export"
        mod_empty_catches = EMPTY_CATCH_RE.findall(mod_text)
        assert not mod_empty_catches, (
            f"Found empty catch block(s) in {module_name}: {len(mod_empty_catches)}"
        )


def test_index_html_loads_all_five_modules_before_app_js() -> None:
    """index.html includes all 5 module <script> tags strictly before /static/app.js."""
    index_html = STATIC_DIR / "index.html"
    assert index_html.exists(), "Missing static/index.html"
    html_text = index_html.read_text(encoding="utf-8")

    app_tag = '<script src="/static/app.js"></script>'
    app_pos = html_text.find(app_tag)
    assert app_pos != -1, f"Missing {app_tag} in index.html"

    for module_name in EXPECTED_JS_MODULES:
        mod_tag = f'<script src="/static/modules/{module_name}"></script>'
        mod_pos = html_text.find(mod_tag)
        assert mod_pos != -1, f"Missing {mod_tag} in index.html"
        assert mod_pos < app_pos, f"{mod_tag} must appear before {app_tag} in index.html"
