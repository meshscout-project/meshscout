"""Security boundary regression tests shipped with MeshScout."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import sys
import warnings
import zipfile

import pytest

from meshscout import mcp_server
from meshscout.adapters.mqtt import MAX_MQTT_STREAM_BYTES, ingest_mqtt_packets
from meshscout.adapters.pack_builder import _safe_extract_zip, build_region_packs
from meshscout.adapters.pack_client import PackClient, _read_bounded_stream, _resolve_pack_dest
from meshscout.core.contracts import Result
from meshscout.core.packs import RegionPackInfo, build_pack_manifest
from meshscout.web.app import create_web_app


def _make_isolated_web_app(sandbox_dir: Path, monkeypatch: pytest.MonkeyPatch, hosted: bool) -> object:
    """Build a FastAPI app with heavy startup fixtures stubbed for boundary checks."""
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
        hosted_mode=hosted,
        club_token="secret" if hosted else None,
    )


def test_web_hosted_auth_and_local_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hosted mode requires auth across mutating routes and local mode enforces Host/Origin/path bounds."""
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=r".*BlockingPortal.*", category=DeprecationWarning)
        from fastapi.testclient import TestClient

    hosted_app = _make_isolated_web_app(tmp_path / "hosted", monkeypatch, hosted=True)
    with TestClient(hosted_app) as hc:
        assert hc.post("/api/state", json={}).status_code == 403
        assert hc.post("/api/stage/field-kit", json={"dry_run": True}).status_code == 403
        assert hc.post("/api/towers/ingest", json={"source": "civic"}).status_code == 403
        assert hc.post("/api/v1/packs/install", json={"region_codes": ["VT"]}).status_code == 403
        assert hc.delete("/api/v1/packs/towers-vt").status_code == 403

    sandbox = tmp_path / "sandbox"
    outside = tmp_path / "outside"
    sandbox.mkdir()
    outside.mkdir()
    local_app = _make_isolated_web_app(sandbox, monkeypatch, hosted=False)
    with TestClient(local_app) as lc:
        assert lc.post("/api/stage/field-kit", json={"target_directory": str(outside / "k"), "dry_run": True}).status_code == 400
        assert lc.post("/api/towers/ingest", json={"source": "civic", "path": str(outside / "x.json")}).status_code == 400
        assert lc.post("/api/v1/packs/install", json={"region_codes": ["VT"], "manifest_url": "http://169.254.169.254/m"}).status_code == 400
        assert lc.post("/api/v1/packs/install", json={"region_codes": ["VT"], "cache_dir": str(outside / "c")}).status_code == 400
        assert lc.get("/api/status", headers={"Host": "evil.example"}).status_code == 400
        assert lc.post("/api/state", json={}, headers={"Origin": "https://evil.example"}).status_code == 403
        assert lc.post("/api/state", content=b"{}", headers={"Content-Length": "-1"}).status_code == 400
        assert lc.post("/api/state", content=b"{}", headers={"Content-Length": "99999999"}).status_code == 413
        assert lc.get("/api/towers/search?limit=5000").status_code == 422


def test_pack_client_scheme_host_size_and_digest_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PackClient and core.packs reject file://, cleartext HTTP, unpinned paths, bad IDs, and digest mismatches."""
    client = PackClient(cache_dir=tmp_path / "cache")
    assert client._is_host_allowed("file:///C:/Windows/win.ini") is False
    assert client._is_host_allowed("http://127.0.0.1:8080/x") is False
    assert client._is_host_allowed("https://github.com/attacker/repo/manifest.json") is False
    assert client._is_host_allowed("https://github.com/meshscout-project/meshscout/releases/latest/download/manifest.json") is True

    with pytest.raises(ValueError):
        RegionPackInfo(pack_id="../escape", region_code="VT", pack_version="1.0.0", row_count=1, sha256="a", size_bytes=1)
    with pytest.raises(ValueError):
        RegionPackInfo(pack_id="towers-vt", region_code="VT", pack_version="../1.0", row_count=1, sha256="a", size_bytes=1)

    bad_info = RegionPackInfo.model_construct(pack_id="../escape", region_code="VT", pack_version="1.0.0", row_count=1, sha256="a", size_bytes=1, url="https://github.com/meshscout-project/meshscout/x.gz")
    with pytest.raises(ValueError):
        _resolve_pack_dest(bad_info, tmp_path)

    with pytest.raises(ValueError, match="exceeds maximum"):
        _read_bounded_stream(io.BytesIO(b"A" * 32), max_bytes=16, label="Test")

    manifest_bytes = build_pack_manifest([]).to_json().encode("utf-8")

    class _Resp:
        def __init__(self, data: bytes) -> None:
            self._buf = io.BytesIO(data)
        def read(self, n: int = -1) -> bytes:
            return self._buf.read(n)
        def __enter__(self) -> _Resp:
            return self
        def __exit__(self, *_a: object) -> None:
            self._buf.close()

    client.expected_manifest_sha256 = "0" * 64
    monkeypatch.setattr(client, "_open", lambda _r: _Resp(manifest_bytes))
    res = client.fetch_manifest()
    assert res.ok is False and res.error is not None and res.error.code == "MANIFEST_HASH_MISMATCH"


def test_mcp_output_dir_and_db_path_pinning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MCP field-kit staging rejects out-of-root dirs and dispatchers pin self.db_path."""
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", staticmethod(lambda: fake_home))

    res_out = mcp_server.stage_offline_field_kit(state="VT", output_dir=str(tmp_path / "outside"), dry_run=False)
    assert res_out["ok"] is False
    res_zoom = mcp_server.stage_offline_field_kit(state="VT", min_zoom=12, max_zoom=7, dry_run=True)
    assert res_zoom["ok"] is False

    pinned_db = tmp_path / "pinned.db"
    override_db = tmp_path / "override.db"
    srv = mcp_server.MeshScoutMCPServer(db_path=str(pinned_db))
    res_state = srv._dispatch_manage_living_mesh_state(action="list", db_path=str(override_db))
    assert res_state["ok"] is True and pinned_db.exists() and not override_db.exists()


def test_pack_builder_zip_and_mqtt_overflow_guards(tmp_path: Path) -> None:
    """pack_builder rejects Zip Slip/symlinks/traversal inputs and mqtt rejects malformed metrics."""
    sym_zip = tmp_path / "sym.zip"
    info = zipfile.ZipInfo("link.txt")
    info.external_attr = 0o120777 << 16
    with zipfile.ZipFile(sym_zip, "w") as zf:
        zf.writestr(info, "/etc/passwd")
    with zipfile.ZipFile(sym_zip, "r") as zf:
        with pytest.raises(ValueError, match="symlink"):
            _safe_extract_zip(zf, tmp_path / "out")

    slip_zip = tmp_path / "slip.zip"
    with zipfile.ZipFile(slip_zip, "w") as zf:
        zf.writestr("../../evil.txt", "x")
    with zipfile.ZipFile(slip_zip, "r") as zf:
        with pytest.raises(ValueError, match="Zip Slip"):
            _safe_extract_zip(zf, tmp_path / "out")

    with pytest.raises(ValueError, match="Invalid region code"):
        build_region_packs(regions=["../bad"], out_dir=tmp_path / "p", offline_fixtures=True)
    with pytest.raises(ValueError, match="Invalid pack_version"):
        build_region_packs(regions=["VT"], out_dir=tmp_path / "p", offline_fixtures=True, pack_version="../1.0")

    res_huge = ingest_mqtt_packets("x" * (MAX_MQTT_STREAM_BYTES + 1))
    assert res_huge.ok is False and res_huge.error is not None and res_huge.error.code == "STREAM_TOO_LARGE"
    res_ts = ingest_mqtt_packets(json.dumps([{"lat": 44.4, "lon": -73.2, "timestamp": 1e30}]))
    assert isinstance(res_ts, Result) and res_ts.ok is False
    res_nan = ingest_mqtt_packets(json.dumps([{"lat": 44.4, "lon": -73.2, "rssi_dbm": float("nan")}]))
    assert res_nan.ok is False
