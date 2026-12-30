"""Parity, cache-hygiene, and reference-digest integrity tests for MeshScout v2 UI."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import warnings

import pytest

from meshscout.web.app import create_web_app

REPO_ROOT = Path(__file__).resolve().parent.parent
REF_DIR = REPO_ROOT / "research" / "references" / "uisp_design_center"
DIGEST_PATH = REF_DIR / "reference_digest.json"


def _make_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> object:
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
        db_path=tmp_path / "mesh.db",
        tower_db_path=tmp_path / "towers.db",
        telemetry_db_path=":memory:",
        hosted_mode=False,
    )


def test_v2_asset_cache_headers_and_shell(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify /, /v2, and ES modules use no-cache while fonts/vendor remain immutable."""
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=r".*BlockingPortal.*", category=DeprecationWarning)
        from fastapi.testclient import TestClient

    app = _make_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        for route in ("/", "/v2"):
            r_html = client.get(route)
            assert r_html.status_code == 200
            assert "no-cache" in r_html.headers.get("cache-control", "")

        for js_path in ("/static/app.js", "/static/modules/rf_format.js", "/static_v2/app.js"):
            r_js = client.get(js_path)
            assert r_js.status_code == 200
            assert "no-cache" in r_js.headers.get("cache-control", "")

        r_rf = client.get("/static/modules/rf_format.js")
        assert "shortLabel" in r_rf.text

        for imm_path in (
            "/static/fonts/SpaceGrotesk-Bold.woff2",
            "/static/vendor/leaflet/leaflet.js",
            "/static_v2/fonts/SpaceGrotesk-Bold.woff2",
        ):
            r_imm = client.get(imm_path)
            assert r_imm.status_code == 200
            assert "immutable" in r_imm.headers.get("cache-control", "")


def test_v2_backend_api_contract_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Smoke-check core endpoints backing all 8 MeshScout v2 domain workflows."""
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=r".*BlockingPortal.*", category=DeprecationWarning)
        from fastapi.testclient import TestClient

    app = _make_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        assert client.get("/api/status").status_code == 200
        assert client.get("/api/map/topo-grid?min_lat=44.3&max_lat=44.6&min_lon=-73.3&max_lon=-72.7&steps=8").status_code == 200
        assert client.get("/api/presets").status_code == 200
        assert client.get("/api/telemetry/nodes").status_code == 200
        assert client.get("/api/v1/packs").status_code == 200
        assert client.post("/api/solar/simulate", json={"lat": 44.47, "lon": -73.21}).status_code == 200
        assert client.post("/api/v1/topology/resilience", json={"region": "vt_chittenden"}).status_code == 200
        assert client.post("/api/v1/topology/fabric", json={"region": "vt_chittenden"}).status_code == 200
        assert client.post("/api/link", json={"source_lat": 44.47, "source_lon": -73.21, "target_lat": 44.54, "target_lon": -72.81}).status_code == 200


def test_uisp_reference_digest_and_sha256_integrity() -> None:
    """Saved UISP Design Center digest must be CAPTURED with 5 hash-verified PNGs."""
    if not DIGEST_PATH.is_file():
        pytest.skip("Internal UISP reference dossier excluded from public export")
    digest = json.loads(DIGEST_PATH.read_text(encoding="utf-8"))
    assert digest["schema_version"] == 1
    assert digest["status"] == "CAPTURED"
    assert digest["source_url"] == "https://ispdesign.ui.com/"
    shots = digest["screenshots"]
    assert len(shots) == 5
    for shot in shots:
        png = REF_DIR / shot["path"]
        assert png.is_file(), f"Missing screenshot: {png}"
        data = png.read_bytes()
        assert len(data) == shot["bytes"] and len(data) > 0
        assert hashlib.sha256(data).hexdigest() == shot["sha256"]
