"""Regression tests for narrow exception handling and logging across MeshScout non-web modules."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

from meshscout.adapters import drives, mqtt_live, pack_client, source_fetch
from meshscout.adapters.mbtiles import MBTilesReader
from meshscout.adapters.telemetry_cache import UnifiedTelemetryCache
from meshscout.core.tower_registry import UnifiedTowerRegistry


def test_source_fetch_logs_and_falls_back_on_importlib_error(caplog) -> None:
    with caplog.at_level(logging.DEBUG, logger="meshscout.adapters.source_fetch"):
        with patch("meshscout.adapters.source_fetch.importlib.resources.files", side_effect=OSError("no pkg")):
            resolved = source_fetch.get_catalog_path()
    assert resolved.name == "sources.json"
    assert "Bundled sources.json lookup skipped" in caplog.text


def test_drives_list_removable_logs_oserror(caplog, monkeypatch) -> None:
    monkeypatch.setattr(drives.sys, "platform", "linux")
    with caplog.at_level(logging.DEBUG, logger="meshscout.adapters.drives"):
        with patch.object(drives, "_list_removable_drives_linux", side_effect=OSError("procfs error")):
            out = drives.list_removable_drives()
    assert out == []
    assert "Removable drive discovery failed" in caplog.text


def test_mbtiles_close_logs_sqlite_error(tmp_path: Path, caplog) -> None:
    db_file = tmp_path / "tiles.mbtiles"
    with sqlite3.connect(db_file) as conn:
        conn.execute("CREATE TABLE metadata (name text, value text)")
        conn.execute("CREATE TABLE tiles (zoom_level integer, tile_column integer, tile_row integer, tile_data blob)")
    reader = MBTilesReader(db_file)
    bad_conn = MagicMock()
    bad_conn.close.side_effect = sqlite3.OperationalError("locked")
    reader._connections.append(bad_conn)
    with caplog.at_level(logging.DEBUG, logger="meshscout.adapters.mbtiles"):
        reader.close()
    assert "Error closing MBTiles SQLite connection" in caplog.text


def test_telemetry_cache_and_tower_registry_close_log_errors(tmp_path: Path, caplog) -> None:
    cache = UnifiedTelemetryCache(tmp_path / "telemetry.db")
    bad_cache_conn = MagicMock()
    bad_cache_conn.close.side_effect = sqlite3.OperationalError("cache close err")
    cache._conn = bad_cache_conn

    registry = UnifiedTowerRegistry(tmp_path / "towers.db")
    bad_reg_conn = MagicMock()
    bad_reg_conn.close.side_effect = sqlite3.OperationalError("reg close err")
    registry._conn = bad_reg_conn

    with caplog.at_level(logging.DEBUG):
        cache.close()
        registry.close()
    assert "Error closing telemetry cache SQLite connection" in caplog.text
    assert "Error closing tower registry SQLite connection" in caplog.text


def test_pack_client_local_manifest_fallback_logs_decode_error(tmp_path: Path, caplog, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    fake_mod = tmp_path / "pkg" / "adapters" / "pack_client.py"
    fake_mod.parent.mkdir(parents=True)
    monkeypatch.setattr(pack_client, "__file__", str(fake_mod))
    packs_dir = tmp_path / "packs"
    packs_dir.mkdir(parents=True)
    (packs_dir / "manifest.json").write_text("{not-json", encoding="utf-8")
    with caplog.at_level(logging.DEBUG, logger="meshscout.adapters.pack_client"):
        res = pack_client._load_local_manifest_fallback()
    assert res is None
    assert "Failed loading local fallback manifest" in caplog.text


def test_mqtt_live_stream_logs_packet_parse_error(caplog) -> None:
    bad_pkt = b"\x30\x04\x00\x01t{}"
    fake_sock = MagicMock()
    fake_sock.recv.side_effect = [b"\x20\x02\x00\x00", bad_pkt, OSError("eof")]
    fake_cache = MagicMock()
    with caplog.at_level(logging.DEBUG, logger="meshscout.adapters.mqtt_live"):
        with patch("meshscout.adapters.mqtt_live.socket.create_connection", return_value=fake_sock):
            with patch("meshscout.adapters.mqtt_live.parse_live_mqtt_packet", side_effect=ValueError("bad json")):
                res = mqtt_live.sync_telemetry_from_broker(
                    broker_host="127.0.0.1",
                    cache=fake_cache,
                    timeout_seconds=1.0,
                )
    assert res["ok"] is True
    assert "Skipped malformed live MQTT packet" in caplog.text
