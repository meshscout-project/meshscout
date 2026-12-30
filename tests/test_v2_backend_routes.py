"""Red-First tests for MeshScout v2 web routes, static_v2 assets, CSP, and topo-grid API."""

from __future__ import annotations

from pathlib import Path
import sys
import warnings

import pytest

from meshscout.web.app import create_web_app


def _make_isolated_web_app(sandbox_dir: Path, monkeypatch: pytest.MonkeyPatch) -> object:
    """Build a FastAPI app with heavy startup fixtures stubbed for route checks."""
    pytest.importorskip("fastapi")
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=r".*BlockingPortal.*", category=DeprecationWarning)
        import meshscout.web.app as _unused_web_app  # noqa: F401

    web_mod = sys.modules["meshscout.web.app"]
    monkeypatch.setattr(web_mod, "_build_fixture_candidate_map", lambda: {})
    monkeypatch.setattr(web_mod, "load_regional_fixtures", lambda *_a, **_kw: (None, []))
    monkeypatch.setattr(web_mod, "parse_fcc_asr_bulk", lambda *_a, **_kw: [])
    monkeypatch.setattr(web_mod, "load_civic_highsites", lambda *_a, **_kw: [])
    monkeypatch.setattr(web_mod.UnifiedTelemetryCache, "seed_from_sample_fixture", lambda *_a, **_kw: None)
    return create_web_app(
        db_path=sandbox_dir / "mesh.db",
        tower_db_path=sandbox_dir / "towers.db",
        telemetry_db_path=":memory:",
        hosted_mode=False,
    )


@pytest.fixture()
def v2_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Yield an isolated TestClient for v2 route and API verification."""
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=r".*BlockingPortal.*", category=DeprecationWarning)
        from fastapi.testclient import TestClient

    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    app = _make_isolated_web_app(sandbox, monkeypatch)
    with TestClient(app) as client:
        yield client


def test_v2_shell_html_and_csp(v2_client) -> None:
    """GET / and GET /v2 both return 200 HTML with light theme attribute and updated CSP."""
    for route in ("/", "/v2"):
        resp = v2_client.get(route)
        assert resp.status_code == 200
        assert "text/html" in resp.headers.get("content-type", "")
        assert 'data-theme="light"' in resp.text
        assert "no-cache" in resp.headers.get("cache-control", "")

        csp = resp.headers.get("content-security-policy", "")
        assert "script-src 'self'" in csp
        directives = {
            part.strip().split()[0]: part.strip()
            for part in csp.split(";")
            if part.strip()
        }
        assert "img-src" in directives
        assert "https://*.tile.opentopomap.org" in directives["img-src"]


@pytest.mark.parametrize(
    "asset_path",
    [
        "/static/fonts/SpaceGrotesk-Bold.woff2",
        "/static/vendor/leaflet/leaflet.js",
        "/static_v2/fonts/SpaceGrotesk-Bold.woff2",
        "/static_v2/vendor/leaflet/leaflet.js",
    ],
)
def test_static_v2_assets_cached_immutable(v2_client, asset_path: str) -> None:
    """GET /static_v2 assets return 200 with immutable Cache-Control header."""
    resp = v2_client.get(asset_path)
    assert resp.status_code == 200
    cache_control = resp.headers.get("cache-control", "")
    assert "public, max-age=86400, immutable" in cache_control


def test_topo_grid_valid_bbox_and_steps(v2_client) -> None:
    """GET /api/map/topo-grid returns a 12x12 numeric elevation grid and metadata."""
    resp = v2_client.get(
        "/api/map/topo-grid",
        params={
            "min_lat": 44.3,
            "max_lat": 44.6,
            "min_lon": -73.3,
            "max_lon": -72.7,
            "steps": 12,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["steps"] == 12

    min_m = data["min_m"]
    max_m = data["max_m"]
    assert isinstance(min_m, (int, float)) and not isinstance(min_m, bool)
    assert isinstance(max_m, (int, float)) and not isinstance(max_m, bool)
    assert max_m >= min_m

    bounds = data["bounds"]
    assert isinstance(bounds, dict)
    for key in ("min_lat", "max_lat", "min_lon", "max_lon"):
        assert key in bounds

    grid = data["grid"]
    assert isinstance(grid, list) and len(grid) == 12
    for row in grid:
        assert isinstance(row, list) and len(row) == 12
        for cell in row:
            assert isinstance(cell, (int, float)) and not isinstance(cell, bool)

    # Confirm real 2D topographic variation along both latitude and longitude (not 1D vertical stripes).
    mid_col = [grid[r][6] for r in range(12)]
    mid_row = grid[6]
    assert len(set(mid_col)) > 3, f"Expected north-south variation, got {mid_col}"
    assert len(set(mid_row)) > 3, f"Expected east-west variation, got {mid_row}"


@pytest.mark.parametrize(
    "params",
    [
        {"min_lat": 44.3, "max_lat": 44.3, "min_lon": -73.3, "max_lon": -72.7, "steps": 12},
        {"min_lat": 44.3, "max_lat": 44.6, "min_lon": -73.3, "max_lon": -73.3, "steps": 12},
    ],
)
def test_topo_grid_invalid_bbox_returns_400(v2_client, params: dict) -> None:
    """GET /api/map/topo-grid rejects degenerate bounding boxes with HTTP 400."""
    resp = v2_client.get("/api/map/topo-grid", params=params)
    assert resp.status_code == 400


@pytest.mark.parametrize("steps", [2, 40])
def test_topo_grid_out_of_range_steps_returns_422(v2_client, steps: int) -> None:
    """GET /api/map/topo-grid rejects out-of-range steps with HTTP 422."""
    resp = v2_client.get(
        "/api/map/topo-grid",
        params={
            "min_lat": 44.3,
            "max_lat": 44.6,
            "min_lon": -73.3,
            "max_lon": -72.7,
            "steps": steps,
        },
    )
    assert resp.status_code == 422


def test_legacy_root_returns_html(v2_client) -> None:
    """Canonical GET / serves MeshScout Workbench v2 HTML."""
    resp = v2_client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers.get("content-type", "")
    assert "MeshScout Workbench v2" in resp.text


def test_topo_grid_uses_downloaded_regional_tower_anchors(v2_client) -> None:
    """GET /api/map/topo-grid blends downloaded region-pack tower elevations outside VT."""
    from meshscout.core.contracts import Coordinate, SiteCandidate, SiteType

    t_reg = v2_client.app.state.tower_registry
    for idx, (lat, lon, elev) in enumerate([
        (39.70, -105.45, 2900.0),
        (39.85, -105.10, 1650.0),
        (39.55, -105.15, 2100.0),
        (39.75, -105.60, 3400.0),
    ]):
        cand = SiteCandidate(
            site_id=f"CO-PACK-{idx}",
            name=f"CO Tower {idx}",
            location=Coordinate(lat=lat, lon=lon, elevation_m=elev),
            site_type=SiteType.COMMUNICATIONS_TOWER,
            mast_height_m=25.0,
        )
        t_reg.upsert_tower(cand, owner="Test", owner_category="civic_public_safety", source_dataset="civic", friction_tier=1)

    resp = v2_client.get(
        "/api/map/topo-grid",
        params={"min_lat": 39.5, "max_lat": 39.9, "min_lon": -105.7, "max_lon": -105.0, "steps": 8},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["max_m"] > 1500.0
    assert data["max_m"] > data["min_m"]
