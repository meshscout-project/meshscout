"""Shared web route helper functions for site resolution, fixture seeding, and resource cleanup."""

from __future__ import annotations

from functools import lru_cache
import inspect
import logging
import math
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meshscout.adapters.fcc_asr_bulk import classify_tower_ownership, parse_fcc_asr_bulk
from meshscout.adapters.mbtiles import MBTilesReader
from meshscout.core.contracts import (
    AccessDifficulty,
    Coordinate,
    SiteCandidate,
    SiteType,
)
from meshscout.core.registry import RegisteredNode
from meshscout.core.scorer import score_site_viability
from meshscout.core.tower_registry import resolve_friction_tier

logger = logging.getLogger(__name__)

_TOWER_SELECT_SQL = """
    SELECT site_id, name, lat, lon, elevation_m, mast_height_m,
           site_type, access_difficulty, has_grid_power, solar_exposure_pct,
           notes, source_url
    FROM towers WHERE site_id = ?
"""


def _node_to_site_candidate(
    node: RegisteredNode,
    fixture_lookup: Dict[str, SiteCandidate],
) -> SiteCandidate:
    """Convert a RegisteredNode to a SiteCandidate while preserving fixture power/access attributes."""
    base = fixture_lookup.get(node.site_id)
    return SiteCandidate(
        site_id=node.site_id,
        name=node.name,
        location=node.coordinate,
        site_type=node.site_type,
        mast_height_m=node.height_agl_m,
        has_grid_power=base.has_grid_power if base is not None else False,
        solar_exposure_pct=base.solar_exposure_pct if base is not None else 90.0,
        access_difficulty=(
            base.access_difficulty if base is not None else AccessDifficulty.MODERATE
        ),
        notes=node.notes or (base.notes if base is not None else None),
    )


def close_resource_quietly(resource: Any, label: str) -> None:
    """Close a SQLite connection, tile reader, or cache object, logging expected errors."""
    if resource is None:
        return
    try:
        resource.close()
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
        logger.debug("Error closing %s: %s", label, exc)


def build_stage_timing_payload(
    terrain_ms: float,
    link_eval_ms: float,
    solver_ms: float,
    total_ms: Optional[float] = None,
) -> Dict[str, float]:
    """Build rounded non-negative stage timing telemetry in milliseconds."""
    t_ms = round(max(0.0, float(terrain_ms)), 2)
    l_ms = round(max(0.0, float(link_eval_ms)), 2)
    s_ms = round(max(0.0, float(solver_ms)), 2)
    tot = (
        round(max(0.0, float(total_ms)), 2)
        if total_ms is not None
        else round(t_ms + l_ms + s_ms, 2)
    )
    return {
        "terrain_ms": t_ms,
        "link_eval_ms": l_ms,
        "solver_ms": s_ms,
        "total_ms": tot,
    }


def row_to_site_candidate(row: Any) -> SiteCandidate:
    """Convert a SQLite tower row mapping into a validated SiteCandidate."""
    try:
        st = SiteType(row["site_type"])
    except ValueError:
        st = SiteType.CUSTOM
    try:
        ad = AccessDifficulty(row["access_difficulty"])
    except ValueError:
        ad = AccessDifficulty.MODERATE
    return SiteCandidate(
        site_id=row["site_id"],
        name=row["name"],
        location=Coordinate(
            lat=float(row["lat"]),
            lon=float(row["lon"]),
            elevation_m=float(row["elevation_m"]),
        ),
        site_type=st,
        mast_height_m=float(row["mast_height_m"]),
        has_grid_power=bool(row["has_grid_power"]),
        solar_exposure_pct=float(row["solar_exposure_pct"]),
        access_difficulty=ad,
        notes=row["notes"] or "",
        source_url=row["source_url"],
    )


def query_tower_candidate(
    tower_reg: Any,
    site_id: str,
    *,
    allow_case_insensitive: bool = False,
    fallback_scan_limit: int = 0,
) -> Optional[SiteCandidate]:
    """Query a tower row from UnifiedTowerRegistry with optional case-insensitive fallbacks."""
    sid_clean = site_id.strip()
    if not sid_clean:
        return None
    try:
        cursor = tower_reg.conn.cursor()
        cursor.execute(_TOWER_SELECT_SQL, (sid_clean,))
        if (row := cursor.fetchone()) is not None:
            return row_to_site_candidate(row)
        if allow_case_insensitive:
            cursor.execute("SELECT site_id FROM towers WHERE UPPER(site_id) = UPPER(?) LIMIT 1", (sid_clean,))
            if (ci_row := cursor.fetchone()) is not None:
                tid = ci_row[0] if isinstance(ci_row, tuple) else ci_row["site_id"]
                return tower_reg.get_tower(tid)
        if fallback_scan_limit > 0:
            for cand in tower_reg.query_towers(limit=fallback_scan_limit):
                if cand.site_id.upper() == sid_clean.upper():
                    return cand
    except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError) as exc:
        logger.debug("Tower candidate lookup skipped for %s: %s", sid_clean, exc)
    return None


def seed_fcc_asr_fixtures(tower_registry: Any, base_file: Path) -> None:
    """Seed bundled FCC ASR commercial tower fixtures into the tower registry when available."""
    try:
        resolved = base_file.resolve()
        fcc_fixture = resolved.parent.parent.parent.parent / "fixtures" / "fcc_asr_vt_sample.dat"
        if not fcc_fixture.exists():
            fcc_fixture = resolved.parent.parent.parent / "fixtures" / "fcc_asr_vt_sample.dat"
        if not fcc_fixture.exists():
            return
        for cand in parse_fcc_asr_bulk(fcc_fixture):
            cat = classify_tower_ownership(cand.name, cand.notes or "")
            tier = resolve_friction_tier(cand.site_type, cat)
            tower_registry.upsert_tower(
                cand,
                owner=cand.name.split(" - ")[0] if " - " in cand.name else "Commercial",
                owner_category=cat,
                source_dataset="fcc_asr",
                friction_tier=tier,
            )
    except (OSError, ValueError, sqlite3.Error) as exc:
        logger.debug("Skipped bundled FCC ASR fixture seeding: %s", exc)


def close_app_state_resources(state: Any) -> None:
    """Close tile readers, tower registry, and telemetry cache stored on FastAPI app state."""
    if hasattr(state, "tile_readers"):
        for reader in list(state.tile_readers.values()):
            close_resource_quietly(reader, "mbtiles reader")
        state.tile_readers.clear()
    if hasattr(state, "tower_registry"):
        close_resource_quietly(state.tower_registry, "app tower registry")
    if hasattr(state, "telemetry_cache"):
        close_resource_quietly(state.telemetry_cache, "app telemetry cache")


def render_custom_landowner_pitch(
    reporting_mod: Any,
    cand: SiteCandidate,
    node: Any,
    prefs: Any,
) -> Optional[str]:
    """Invoke reporting.generate_landowner_pitch_html dynamically when available."""
    pitch_fn = getattr(reporting_mod, "generate_landowner_pitch_html", None)
    if not callable(pitch_fn):
        return None
    try:
        param_map: Dict[str, Any] = {
            "site": cand,
            "candidate": cand,
            "site_candidate": cand,
            "viability": score_site_viability(cand).value,
            "viability_score": score_site_viability(cand).value,
            "score": score_site_viability(cand).value,
            "node": node,
            "registered_node": node,
            "hardware_preset": node.hardware_preset,
            "preset_id": node.hardware_preset,
            "preferences": prefs,
            "prefs": prefs,
        }
        sig = inspect.signature(pitch_fn)
        kwargs = {p: param_map[p] for p in sig.parameters if p in param_map}
        html_out = pitch_fn(**kwargs)
        if isinstance(html_out, str) and "<html" in html_out.lower():
            return html_out
    except (TypeError, ValueError, RuntimeError, AttributeError) as exc:
        logger.debug("Custom landowner pitch renderer fell back: %s", exc)
    return None


def resolve_landowner_report_site(
    sid: str,
    registry: Any,
    fixture_lookup: Dict[str, SiteCandidate],
    tower_reg: Any,
    fallback_lookup_fn: Any,
) -> Optional[SiteCandidate]:
    """Resolve a site identifier for landowner report rendering across registry, fixtures, and towers."""
    if hasattr(registry, "get_node") and callable(getattr(registry, "get_node")):
        try:
            node = registry.get_node(sid)
            if node is not None:
                return _node_to_site_candidate(node, fixture_lookup) if isinstance(node, RegisteredNode) else node
        except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError) as exc:
            logger.debug("Living registry node lookup skipped for %s: %s", sid, exc)
    if sid in fixture_lookup:
        return fixture_lookup[sid]
    for k, v in fixture_lookup.items():
        if k.upper() == sid.upper():
            return v
    if hasattr(tower_reg, "get_tower") and callable(getattr(tower_reg, "get_tower")):
        try:
            if (tower := tower_reg.get_tower(sid)) is not None:
                return tower
        except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError) as exc:
            logger.debug("Tower lookup skipped for %s: %s", sid, exc)
    return fallback_lookup_fn(sid)


def render_custom_portable_workbench(
    reporting_mod: Any,
    prefs: Any,
    nodes: Any,
    enriched_sites: Any,
    reach_res: Any,
) -> Optional[str]:
    """Invoke reporting.generate_portable_workbench_html dynamically when available."""
    export_fn = getattr(reporting_mod, "generate_portable_workbench_html", None)
    if not callable(export_fn):
        return None
    try:
        param_map: Dict[str, Any] = {
            "preferences": prefs,
            "prefs": prefs,
            "nodes": nodes,
            "registered_nodes": nodes,
            "sites": enriched_sites,
            "enriched_sites": enriched_sites,
            "home_reach": reach_res.value if reach_res.ok else None,
            "reach_report": reach_res.value if reach_res.ok else None,
            "report": reach_res.value if reach_res.ok else None,
        }
        sig = inspect.signature(export_fn)
        kwargs = {p: param_map[p] for p in sig.parameters if p in param_map}
        html_out = export_fn(**kwargs)
        if isinstance(html_out, str) and "<html" in html_out.lower():
            return html_out
    except (TypeError, ValueError, RuntimeError, AttributeError) as exc:
        logger.debug("Custom portable workbench exporter fell back: %s", exc)
    return None


@lru_cache(maxsize=1)
def build_cartographic_elevation_anchors() -> Tuple[Tuple[Tuple[float, float, float, float], ...], Tuple[Tuple[float, float, float], ...]]:
    """Cache cataloged regional summit peak anchors (VT/NH/NY/QC) and valley town anchors."""
    from meshscout.adapters.geodata import REGIONAL_SUMMITS_DATA, VERMONT_REFERENCE_TOWNS_DATA

    peaks: List[Tuple[float, float, float, float]] = []
    for feat in REGIONAL_SUMMITS_DATA.values():
        lat = feat.get("lat")
        lon = feat.get("lon")
        elev = feat.get("elevation_m")
        prom = feat.get("prominence_m") or 400.0
        if lat is not None and lon is not None and elev is not None:
            peaks.append((float(lat), float(lon), float(elev), float(prom)))
    towns: List[Tuple[float, float, float]] = []
    for feat in VERMONT_REFERENCE_TOWNS_DATA.values():
        lat = feat.get("lat")
        lon = feat.get("lon")
        elev = feat.get("elevation_m")
        if lat is not None and lon is not None and elev is not None:
            towns.append((float(lat), float(lon), float(elev)))
    return tuple(peaks), tuple(towns)


def extract_viewport_tower_anchors(
    tower_reg: Any,
    lat_min: float,
    lat_max: float,
    lon_min: float,
    lon_max: float,
    limit: int = 120,
) -> Tuple[Tuple[float, float, float], ...]:
    """Return (lat, lon, elevation_m) anchors from installed region-pack towers inside bbox."""
    from meshscout.core.contracts import RegionalBounds

    try:
        bounds = RegionalBounds(
            name="topo_grid_bbox",
            min_lat=lat_min,
            max_lat=lat_max,
            min_lon=lon_min,
            max_lon=lon_max,
        )
        towers = tower_reg.query_towers(bounds=bounds, limit=limit)
    except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError) as exc:
        logger.debug("Viewport tower anchor query skipped: %s", exc)
        return ()
    return tuple(
        (float(t.location.lat), float(t.location.lon), float(t.location.elevation_m))
        for t in towers
        if t.location.elevation_m > 0.0
    )


def sample_2d_cartographic_elevation(
    lat: float,
    lon: float,
    anchors: Tuple[Tuple[Tuple[float, float, float, float], ...], Tuple[Tuple[float, float, float], ...]],
    tower_anchors: Sequence[Tuple[float, float, float]] = (),
) -> float:
    """Estimate smooth 2D elevation from regional summits, towns, and downloaded pack towers."""
    peaks, towns = anchors
    base_points = (*towns, *tower_anchors) if tower_anchors else towns
    w_sum = 0.0
    v_sum = 0.0
    for t_lat, t_lon, t_elev in base_points:
        d2 = (lat - t_lat) ** 2 + ((lon - t_lon) * 0.72) ** 2
        w = 1.0 / (d2 + 0.015)
        w_sum += w
        v_sum += w * t_elev
    base = v_sum / w_sum if w_sum > 0 else 120.0
    peak_boost = 0.0
    for p_lat, p_lon, p_elev, p_prom in peaks:
        d2 = (lat - p_lat) ** 2 + ((lon - p_lon) * 0.72) ** 2
        sigma2 = 0.008 + min(0.014, p_prom / 85000.0)
        contrib = max(0.0, p_elev - base) * math.exp(-d2 / sigma2)
        if contrib > peak_boost:
            peak_boost = contrib
    return round(max(30.0, base + peak_boost), 1)


def read_offline_mbtiles_tile(state: Any, mbtiles_path: Path, z: int, x: int, y: int) -> Optional[bytes]:
    """Open or reuse a cached MBTilesReader and return tile bytes for z/x/y."""
    reader_key = str(mbtiles_path.resolve())
    readers = getattr(state, "tile_readers", None)
    if readers is None:
        state.tile_readers = {}
        readers = state.tile_readers
    reader = readers.get(reader_key)
    if reader is None:
        try:
            reader = MBTilesReader(mbtiles_path)
            readers[reader_key] = reader
        except (sqlite3.Error, OSError, ValueError) as exc:
            logger.debug("Unable to open MBTiles archive %s: %s", mbtiles_path, exc)
            return None
    try:
        return reader.get_tile_bytes(z, x, y)
    except (sqlite3.Error, OSError, ValueError) as exc:
        logger.debug("Error reading MBTiles tile %d/%d/%d from %s: %s", z, x, y, mbtiles_path, exc)
        return None
