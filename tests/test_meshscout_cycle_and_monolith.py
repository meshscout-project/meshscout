"""Regression tests for MeshScout cycle elimination, _pack_types zip guards, and web route_helpers."""

from __future__ import annotations

import ast
import io
import logging
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest.mock import MagicMock
import zipfile

import pytest

from meshscout.adapters import _pack_types, pack_builder, tower_ingest
from meshscout.core.contracts import Coordinate, SiteCandidate, SiteType
from meshscout.web import route_helpers


def test_pack_builder_and_tower_ingest_have_no_cycle() -> None:
    """Ensure tower_ingest no longer imports pack_builder, breaking the L2 cycle."""
    repo_root = Path(__file__).resolve().parent.parent
    tower_src = (repo_root / "src" / "meshscout" / "adapters" / "tower_ingest.py").read_text(encoding="utf-8")
    tree = ast.parse(tower_src)
    imported_mods = [
        node.module or ""
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    ]
    assert "meshscout.adapters.pack_builder" not in imported_mods
    assert "meshscout.adapters._pack_types" in imported_mods
    assert pack_builder._safe_extract_zip is _pack_types._safe_extract_zip
    assert getattr(tower_ingest, "__name__") == "meshscout.adapters.tower_ingest"


def test_pack_types_zip_guards_reject_traversal(tmp_path: Path) -> None:
    """Verify _safe_extract_zip enforces Zip Slip path traversal bounds."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../escape.txt", "bad")
    buf.seek(0)
    with zipfile.ZipFile(buf, "r") as zf:
        with pytest.raises(ValueError, match="Zip Slip"):
            _pack_types._safe_extract_zip(zf, tmp_path / "extract")


def test_route_helpers_narrow_exception_logging_and_cleanup(tmp_path: Path, caplog) -> None:
    """Verify route_helpers logs expected resource close and SQLite errors instead of silent pass."""
    bad_res = MagicMock()
    bad_res.close.side_effect = sqlite3.OperationalError("closed err")
    state = SimpleNamespace(tile_readers={"k": bad_res}, tower_registry=bad_res, telemetry_cache=bad_res)
    with caplog.at_level(logging.DEBUG, logger="meshscout.web.route_helpers"):
        route_helpers.close_app_state_resources(state)
        tile_bytes = route_helpers.read_offline_mbtiles_tile(state, tmp_path / "missing.mbtiles", 8, 1, 2)
    assert "Error closing mbtiles reader" in caplog.text
    assert state.tile_readers == {}
    assert tile_bytes is None
    assert "Unable to open MBTiles archive" in caplog.text


def test_route_helpers_tower_lookup_and_custom_renderers() -> None:
    """Verify query_tower_candidate and custom reporting renderer fallback handling."""
    bad_reg = MagicMock()
    bad_reg.conn.cursor.side_effect = sqlite3.OperationalError("db locked")
    assert route_helpers.query_tower_candidate(bad_reg, "VT-1") is None

    cand = SiteCandidate(
        site_id="VT-1",
        name="Test Peak",
        location=Coordinate(lat=44.5, lon=-73.1, elevation_m=300.0),
        site_type=SiteType.WATER_TOWER,
        mast_height_m=15.0,
    )
    bad_mod = SimpleNamespace(generate_landowner_pitch_html=lambda site: (_ for _ in ()).throw(ValueError("bad")))
    assert route_helpers.render_custom_landowner_pitch(bad_mod, cand, SimpleNamespace(hardware_preset="X"), {}) is None
    good_mod = SimpleNamespace(generate_portable_workbench_html=lambda prefs: "<html><body>OK</body></html>")
    assert "<html>" in (route_helpers.render_custom_portable_workbench(good_mod, {}, [], [], SimpleNamespace(ok=False)) or "")
