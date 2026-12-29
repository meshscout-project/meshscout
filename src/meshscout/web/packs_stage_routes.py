"""FastAPI sub-router for regional data packs, tower search/ingest, offline tiles, and staging."""

from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Annotated, Any, Dict, List, Optional, Sequence, Tuple
import urllib.parse

from fastapi import APIRouter, Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from meshscout.adapters.drives import list_removable_drives
from meshscout.adapters.mbtiles import generate_boundary_tile_svg
from meshscout.adapters.pack_client import DEFAULT_ALLOWED_HOSTS, PackClient
from meshscout.adapters.regions import get_state_info, resolve_regional_bounds
from meshscout.adapters.tower_ingest import ingest_tower_source
from meshscout.core.contracts import RegionalBounds, SiteType
from meshscout.core.packs import (
    install_region_pack,
    list_installed_packs,
    uninstall_region_pack,
)
from meshscout.web.route_helpers import read_offline_mbtiles_tile
from meshscout.web.sites_routes import (
    _get_thread_local_tower_registry,
    _require_request_auth,
)

START_BAT_CONTENT = """@echo off
title MeshScout Tactical Field Kit
echo ===================================================
echo   M E S H S C O U T // OFFLINE TACTICAL FIELD KIT
echo ===================================================
echo Starting local server on http://localhost:8080...
start "" "http://localhost:8080"
python -m meshscout.cli serve --host 127.0.0.1 --port 8080 --db-path data\\mesh_state.db
pause
"""

START_SH_CONTENT = """#!/usr/bin/env bash
echo "Starting MeshScout Offline Field Kit..."
python3 -m meshscout.cli serve --host 127.0.0.1 --port 8080 --db-path data/mesh_state.db
"""

README_FIELD_OPS_CONTENT = """===================================================
  M E S H S C O U T // OFFLINE TACTICAL FIELD KIT
===================================================

This offline field kit provides self-contained cartography and RF planning
for tactical mesh operations without active internet access.

Quick Start:
1. Windows: Double-click 'Start_MeshScout.bat'
2. Linux / macOS: Run './Start_MeshScout.sh' (chmod +x Start_MeshScout.sh)
3. Browser: Navigate to http://localhost:8080

Included Assets:
- Offline regional cartographic base map & tiles
- Digital Elevation Model (DEM) data
- Pre-seeded community mesh node registry (data/mesh_state.db)
"""


class StageFieldKitRequest(BaseModel):
    """Request payload for `POST /api/stage/field-kit`."""

    state: str = "VT"
    target_directory: Optional[str] = None
    buffer_km: float = Field(default=20.0, ge=0.0, le=200.0)
    min_zoom: int = Field(default=7, ge=0, le=18)
    max_zoom: int = Field(default=12, ge=0, le=18)
    include_dem: bool = True
    dry_run: bool = False


class TowerIngestRequest(BaseModel):
    """Request payload for `POST /api/towers/ingest`."""

    source: str = "all"
    region: Optional[str] = None
    path: Optional[str] = None
    pack_id: Optional[str] = None


class InstallPacksRequest(BaseModel):
    """Request payload for `POST /api/v1/packs/install`."""

    region_codes: List[str] = Field(default_factory=list)
    region_code: Optional[str] = None
    manifest_url: Optional[str] = None
    allowed_hosts: Optional[List[str]] = None
    cache_dir: Optional[str] = None


class TowerSearchQuery(BaseModel):
    """Query parameters for `GET /api/towers/search`."""

    min_lat: Optional[float] = None
    max_lat: Optional[float] = None
    min_lon: Optional[float] = None
    max_lon: Optional[float] = None
    types: Optional[str] = None
    max_friction: Optional[int] = None
    limit: int = Field(default=300, ge=1, le=2000)
    zoom: Optional[int] = None
    region: Optional[str] = None


def _find_mbtiles_path(
    region: str, custom_tiles_dir: Optional[Path] = None
) -> Optional[Path]:
    """Locate an MBTiles archive for the requested region across standard search paths."""
    clean_region = re.sub(r"[^a-zA-Z0-9_-]", "", region).lower()
    candidate_filenames = [
        f"{clean_region}_offline.mbtiles",
        f"{clean_region}.mbtiles",
        "default.mbtiles",
    ]
    search_dirs: List[Path] = []
    if custom_tiles_dir is not None:
        search_dirs.append(custom_tiles_dir)
    env_tiles = os.getenv("MESHSCOUT_TILES_DIR")
    if env_tiles:
        search_dirs.append(Path(env_tiles))
    search_dirs.extend(
        [
            Path("tiles"),
            Path.home() / ".meshscout" / "tiles",
            Path(__file__).resolve().parent.parent.parent.parent / "tiles",
        ]
    )
    for directory in search_dirs:
        for fname in candidate_filenames:
            candidate = directory / fname
            if candidate.is_file():
                return candidate
    return None


def _fallback_stage_offline_region(
    req: StageFieldKitRequest, output_dir: Optional[Path] = None
) -> Dict[str, Any]:
    """Fallback staging estimator and generator when core staging module is absent."""
    base_tiles = sum(4 ** max(0, z - 6) for z in range(req.min_zoom, req.max_zoom + 1))
    estimated_tiles = int(base_tiles * (1.0 + req.buffer_km / 50.0))
    est_tiles_mb = round(estimated_tiles * 0.015, 1)
    est_dem_mb = 25.0 if req.include_dem else 0.0
    total_mb = round(est_tiles_mb + est_dem_mb, 1)

    if not req.dry_run and output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "data").mkdir(parents=True, exist_ok=True)
        (output_dir / "tiles").mkdir(parents=True, exist_ok=True)

    return {
        "state_code": req.state,
        "buffer_km": req.buffer_km,
        "min_zoom": req.min_zoom,
        "max_zoom": req.max_zoom,
        "include_dem": req.include_dem,
        "dry_run": req.dry_run,
        "total_tiles": estimated_tiles,
        "estimated_tiles": estimated_tiles,
        "est_bytes": int(est_tiles_mb * 1024 * 1024),
        "estimated_size_mb": est_tiles_mb,
        "estimated_dem_mb": est_dem_mb,
        "total_estimated_mb": total_mb,
        "status": "ready" if req.dry_run else "staged",
    }


def _resolve_contained_path(
    raw_path: str | Path, allowed_roots: Sequence[Path], label: str
) -> Path:
    """Resolve `raw_path` and ensure it resides within one of `allowed_roots`."""
    resolved = Path(raw_path).resolve()
    roots_resolved = [r.resolve() for r in allowed_roots]
    if not any(resolved.is_relative_to(r) for r in roots_resolved):
        raise HTTPException(
            status_code=400, detail=f"{label} escapes approved directory roots."
        )
    return resolved


def _local_meshscout_roots(target_app: FastAPI) -> List[Path]:
    """Return approved local filesystem roots for staging, ingest, and pack cache operations."""
    roots: List[Path] = [Path.home() / ".meshscout"]
    for drv in list_removable_drives():
        mount_val = getattr(drv, "mount_point", None) or (
            drv.get("path") if isinstance(drv, dict) else None
        )
        if mount_val:
            roots.append(Path(str(mount_val)))
    roots.extend(getattr(target_app.state, "allowed_stage_roots", []))
    return roots


def _stage_field_kit_impl(target_app: FastAPI, req: StageFieldKitRequest) -> Dict[str, Any]:
    """Execute validated offline field-kit staging inside contained output directories."""
    if req.min_zoom > req.max_zoom:
        raise HTTPException(status_code=400, detail="min_zoom cannot exceed max_zoom.")
    if getattr(target_app.state, "hosted_mode", False) and req.target_directory:
        raise HTTPException(
            status_code=403, detail="Custom target_directory is disabled in hosted mode."
        )

    if req.target_directory:
        allowed = [
            Path.home() / ".meshscout" / "field-kit",
            *_local_meshscout_roots(target_app)[1:],
        ]
        out_dir = _resolve_contained_path(req.target_directory, allowed, "target_directory")
    else:
        out_dir = Path.home() / ".meshscout" / "field-kit"

    try:
        from meshscout.core.staging import stage_offline_region

        res: Any = stage_offline_region(
            state_code=req.state,
            output_dir=out_dir,
            buffer_km=req.buffer_km,
            min_zoom=req.min_zoom,
            max_zoom=req.max_zoom,
            include_dem=req.include_dem,
            dry_run=req.dry_run,
        )
    except ImportError:
        res = _fallback_stage_offline_region(req, out_dir)

    if not req.dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "Start_MeshScout.bat").write_text(START_BAT_CONTENT, encoding="utf-8")
        (out_dir / "Start_MeshScout.sh").write_text(START_SH_CONTENT, encoding="utf-8")
        (out_dir / "README_FIELD_OPS.txt").write_text(
            README_FIELD_OPS_CONTENT, encoding="utf-8"
        )

    summary = res.value if hasattr(res, "value") else res
    return {"ok": True, "dry_run": req.dry_run, "summary": summary, "output_dir": str(out_dir)}


def _resolve_ingest_sources(
    target_app: FastAPI, req: TowerIngestRequest
) -> Tuple[str, List[Tuple[str, Path]]]:
    """Resolve approved tower ingest source paths against bundled fixtures and roots."""
    source = (req.source or "all").lower().strip()
    fixtures_dir = Path(__file__).resolve().parent.parent.parent.parent / "fixtures"
    if not fixtures_dir.exists():
        fixtures_dir = Path(__file__).resolve().parent.parent.parent / "fixtures"
    allowed = [fixtures_dir, *_local_meshscout_roots(target_app)]

    if req.path and getattr(target_app.state, "hosted_mode", False):
        raise HTTPException(
            status_code=403, detail="Custom file path ingest is disabled in hosted mode."
        )
    custom_path = (
        _resolve_contained_path(req.path, allowed, "Tower ingest path") if req.path else None
    )
    source_map = {
        "civic": ("civic", fixtures_dir / "civic_highsites_catalog.json"),
        "civic_osm": ("civic", fixtures_dir / "civic_highsites_catalog.json"),
        "osm": ("civic", fixtures_dir / "civic_highsites_catalog.json"),
        "fcc": ("fcc_asr", fixtures_dir / "fcc_asr_vt_sample.dat"),
        "fcc_asr": ("fcc_asr", fixtures_dir / "fcc_asr_vt_sample.dat"),
        "ised": ("ised_sms", fixtures_dir / "ised_sms_sample.csv"),
        "ised_sms": ("ised_sms", fixtures_dir / "ised_sms_sample.csv"),
    }
    if source in source_map:
        canon, default_p = source_map[source]
        return source, [(canon, custom_path or default_p)]
    if source == "all":
        defaults = [
            ("civic", fixtures_dir / "civic_highsites_catalog.json"),
            ("fcc_asr", fixtures_dir / "fcc_asr_vt_sample.dat"),
            ("ised_sms", fixtures_dir / "ised_sms_sample.csv"),
        ]
        return source, [(name, p) for name, p in defaults if p.exists()]
    raise HTTPException(
        status_code=400,
        detail=f"Unsupported tower source '{req.source}'. Supported: civic, fcc, ised, all",
    )


def _ingest_towers_impl(target_app: FastAPI, req: TowerIngestRequest) -> Dict[str, Any]:
    """Validate region and execute tower source ingestion."""
    t_reg = _get_thread_local_tower_registry(target_app)
    if req.region:
        reg_res = resolve_regional_bounds(req.region)
        if not reg_res.ok and "_" in req.region:
            parts = req.region.split("_", 1)
            reg_res = resolve_regional_bounds(parts[0], parts[1])
        if not reg_res.ok:
            msg = reg_res.error.message if reg_res.error else "Unknown"
            raise HTTPException(
                status_code=400, detail=f"Invalid region '{req.region}': {msg}"
            )

    source, sources_to_run = _resolve_ingest_sources(target_app, req)
    tier_counts = {1: 0, 2: 0, 3: 0}
    total_ingested = 0
    by_region: Dict[str, int] = {}
    for src_name, src_path in sources_to_run:
        if not src_path.exists():
            continue
        res = ingest_tower_source(
            t_reg, source=src_name, path=src_path, region_code=req.region, pack_id=req.pack_id
        )
        total_ingested += res.get("ingested_count", 0)
        f_counts = res.get("by_friction_tier", {})
        tier_counts[1] += f_counts.get("tier_1_civic", 0) or f_counts.get(1, 0)
        tier_counts[2] += f_counts.get("tier_2_agricultural", 0) or f_counts.get(2, 0)
        tier_counts[3] += f_counts.get("tier_3_commercial", 0) or f_counts.get(3, 0)
        for reg_k, cnt in res.get("by_region", {}).items():
            by_region[reg_k] = by_region.get(reg_k, 0) + cnt

    return {
        "ok": True,
        "source": source,
        "region": req.region,
        "ingested_count": total_ingested,
        "by_region": by_region,
        "by_friction_tier": {
            "tier_1_civic": tier_counts[1],
            "tier_2_agricultural": tier_counts[2],
            "tier_3_commercial": tier_counts[3],
        },
    }


def _validate_pack_hosts_and_url(
    req: InstallPacksRequest, default_hosts: Sequence[str]
) -> List[str]:
    """Validate optional custom pack hosts and manifest URL for local pack installs."""
    default_lower = {h.lower() for h in default_hosts}
    loopback = {"127.0.0.1", "localhost", "::1"}
    allowed = list(default_hosts)
    for host_entry in req.allowed_hosts or []:
        h_clean = host_entry.strip().lower()
        if h_clean not in default_lower and h_clean not in loopback:
            raise HTTPException(
                status_code=400, detail=f"Untrusted pack host '{host_entry}' rejected."
            )
        if h_clean not in allowed:
            allowed.append(h_clean)

    if req.manifest_url:
        parsed = urllib.parse.urlparse(req.manifest_url)
        host_l = (parsed.hostname or "").lower()
        scheme_l = (parsed.scheme or "").lower()
        ok_https = scheme_l == "https" and host_l in default_lower
        ok_loopback = scheme_l == "http" and host_l in loopback
        if not (ok_https or ok_loopback):
            raise HTTPException(
                status_code=400,
                detail="Custom manifest_url must use approved HTTPS or local loopback.",
            )
        if ok_loopback and host_l not in allowed:
            allowed.append(host_l)
    return allowed


def _build_pack_client_for_request(
    target_app: FastAPI, req: InstallPacksRequest
) -> Tuple[PackClient, List[Path]]:
    """Build a hardened PackClient after validating custom hosts, manifest URLs, and cache_dir."""
    is_hosted = bool(getattr(target_app.state, "hosted_mode", False))
    allowed_roots = _local_meshscout_roots(target_app)
    if is_hosted and (req.allowed_hosts or req.manifest_url or req.cache_dir):
        raise HTTPException(
            status_code=403, detail="Hosted mode restricts custom pack sources and paths."
        )

    allowed = _validate_pack_hosts_and_url(req, DEFAULT_ALLOWED_HOSTS)
    client_kwargs: Dict[str, Any] = {"allowed_hosts": allowed}
    if req.manifest_url:
        client_kwargs["manifest_url"] = req.manifest_url
    if req.cache_dir:
        client_kwargs["cache_dir"] = str(
            _resolve_contained_path(req.cache_dir, allowed_roots, "cache_dir")
        )
    return PackClient(**client_kwargs), allowed_roots


def _install_packs_impl(target_app: FastAPI, req: InstallPacksRequest) -> Dict[str, Any]:
    """Install requested regional packs or validated local .sqlite.gz archives."""
    t_reg = _get_thread_local_tower_registry(target_app)
    client, allowed_roots = _build_pack_client_for_request(target_app, req)
    is_hosted = bool(getattr(target_app.state, "hosted_mode", False))

    target_codes = list(req.region_codes)
    if not target_codes and req.region_code:
        target_codes.append(req.region_code)
    if not target_codes:
        raise HTTPException(
            status_code=400, detail="No region_codes provided for pack installation."
        )

    installed_packs: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    total_rows = 0
    for code in target_codes:
        if code.endswith(".sqlite.gz") or code.endswith(".gz"):
            if is_hosted:
                raise HTTPException(
                    status_code=403,
                    detail="Local pack path installation is disabled in hosted mode.",
                )
            safe_p = _resolve_contained_path(code, allowed_roots, "Local pack path")
            res = install_region_pack(t_reg, safe_p)
        else:
            res = client.install_pack(t_reg, code)

        if res.ok and res.value is not None:
            installed_packs.append(res.value.model_dump(mode="json"))
            total_rows += res.value.row_count
        else:
            err_msg = (
                res.error.message if res.error else f"Failed to install pack for '{code}'"
            )
            errors.append({"region_code": code, "error": err_msg})

    return {
        "ok": len(installed_packs) > 0,
        "installed": installed_packs,
        "row_count": total_rows,
        "total_rows": total_rows,
        "errors": errors,
    }


def _enrich_available_pack_dict(pack_obj: Any) -> Dict[str, Any]:
    """Serialize an available remote pack entry with license tags and regional bounds."""
    pd: Dict[str, Any] = pack_obj.model_dump(mode="json")
    lics = [
        str(s["license"])
        for s in pd.get("sources", [])
        if isinstance(s, dict) and s.get("license")
    ]
    pd["licenses"] = list(dict.fromkeys(lics))
    pd["site_count"] = pd.get("row_count", 0)
    bounds = pd.get("bounds")
    if not bounds and pd.get("region_code"):
        st = get_state_info(pd["region_code"], include_national=True)
        if st and st.bounds:
            bounds = {
                "min_lat": float(st.bounds.min_lat),
                "max_lat": float(st.bounds.max_lat),
                "min_lon": float(st.bounds.min_lon),
                "max_lon": float(st.bounds.max_lon),
            }
    pd["bounds"] = bounds
    return pd


def get_removable_drives_endpoint() -> Dict[str, Any]:
    """List removable USB/SD drives available for offline field-kit staging."""
    drives = list_removable_drives()
    return {
        "ok": True,
        "drives": [d.model_dump() for d in drives],
        "count": len(drives),
    }


def get_offline_tile_endpoint(
    request: Request, region: str, z: int, x: int, y: int
) -> Response:
    """Serve an offline cartographic raster tile from regional MBTiles or boundary SVG."""
    mbtiles_path = _find_mbtiles_path(
        region, custom_tiles_dir=getattr(request.app.state, "tiles_dir", None)
    )
    tile_bytes = (
        read_offline_mbtiles_tile(request.app.state, mbtiles_path, z, x, y)
        if mbtiles_path is not None
        else None
    )
    if tile_bytes is not None:
        return Response(content=tile_bytes, media_type="image/png")
    return Response(
        content=generate_boundary_tile_svg(region.upper()),
        media_type="image/svg+xml",
    )


def stage_field_kit_endpoint(request: Request, req: StageFieldKitRequest) -> Dict[str, Any]:
    """Stage an offline tactical field kit to a removable USB drive or local path."""
    _require_request_auth(request)
    return _stage_field_kit_impl(request.app, req)


def _parse_tower_types_csv(raw_types: Optional[str]) -> Optional[List[SiteType]]:
    """Parse an optional comma-separated list of tower `SiteType` values."""
    if not raw_types:
        return None
    parsed: List[SiteType] = []
    for t_str in raw_types.split(","):
        t_clean = t_str.strip().lower()
        if not t_clean:
            continue
        try:
            parsed.append(SiteType(t_clean))
        except ValueError:
            continue
    return parsed


def search_towers_endpoint(
    request: Request,
    query: Annotated[TowerSearchQuery, Query()],
) -> Dict[str, Any]:
    """Search and filter tower infrastructure by spatial, categorical, and friction filters."""
    t_reg = _get_thread_local_tower_registry(request.app)
    bounds: Optional[RegionalBounds] = None
    if (
        query.min_lat is not None
        and query.max_lat is not None
        and query.min_lon is not None
        and query.max_lon is not None
    ):
        bounds = RegionalBounds(
            name="search_bbox",
            min_lat=query.min_lat,
            max_lat=query.max_lat,
            min_lon=query.min_lon,
            max_lon=query.max_lon,
        )
    results = t_reg.query_towers(
        bounds=bounds,
        site_types=_parse_tower_types_csv(query.types),
        max_friction_tier=query.max_friction,
        limit=query.limit,
        zoom=query.zoom,
        region_code=query.region,
    )
    return {
        "ok": True,
        "count": len(results),
        "towers": [t.model_dump(mode="json") for t in results],
    }


def ingest_towers_endpoint(
    request: Request,
    req: TowerIngestRequest = Body(default_factory=TowerIngestRequest),
) -> Dict[str, Any]:
    """Trigger tower ingestion from civic, FCC ASR, or Canadian ISED sources."""
    _require_request_auth(request)
    return _ingest_towers_impl(request.app, req)


def get_packs_endpoint(request: Request) -> Dict[str, Any]:
    """List installed and remotely available regional tower data packs."""
    t_reg = _get_thread_local_tower_registry(request.app)
    installed = list_installed_packs(t_reg)
    available: List[Dict[str, Any]] = []
    manifest_error: Optional[str] = None
    try:
        avail_res = PackClient().list_available_packs()
        if avail_res.ok and avail_res.value is not None:
            available = [_enrich_available_pack_dict(p) for p in avail_res.value]
        else:
            manifest_error = (
                avail_res.error.message
                if avail_res.error
                else "Failed to retrieve manifest"
            )
    except (OSError, ValueError, RuntimeError) as exc:
        manifest_error = str(exc)

    return {
        "ok": True,
        "installed": installed,
        "available": available,
        "manifest_error": manifest_error,
    }


def install_packs_endpoint(
    request: Request,
    req: InstallPacksRequest = Body(...),
) -> Dict[str, Any]:
    """Download and install regional data packs into the active tower registry."""
    _require_request_auth(request)
    return _install_packs_impl(request.app, req)


def delete_pack_endpoint(request: Request, pack_id: str) -> Dict[str, Any]:
    """Uninstall a regional data pack and remove orphaned tower records."""
    _require_request_auth(request)
    t_reg = _get_thread_local_tower_registry(request.app)
    removed = uninstall_region_pack(t_reg, pack_id)
    return {"ok": True, "pack_id": pack_id, "removed_rows": removed}


def build_packs_stage_router() -> APIRouter:
    """Create the FastAPI APIRouter for regional packs, tower search/ingest, tiles, and staging."""
    sub_router = APIRouter()
    sub_router.add_api_route(
        "/api/system/drives", get_removable_drives_endpoint, methods=["GET"]
    )
    sub_router.add_api_route(
        "/api/tiles/{region}/{z}/{x}/{y}.png", get_offline_tile_endpoint, methods=["GET"]
    )
    sub_router.add_api_route(
        "/api/stage/field-kit", stage_field_kit_endpoint, methods=["POST"]
    )
    sub_router.add_api_route(
        "/api/towers/search", search_towers_endpoint, methods=["GET"]
    )
    sub_router.add_api_route(
        "/api/towers/ingest", ingest_towers_endpoint, methods=["POST"]
    )
    sub_router.add_api_route("/api/v1/packs", get_packs_endpoint, methods=["GET"])
    sub_router.add_api_route(
        "/api/v1/packs/install", install_packs_endpoint, methods=["POST"]
    )
    sub_router.add_api_route(
        "/api/v1/packs/{pack_id}", delete_pack_endpoint, methods=["DELETE"]
    )
    return sub_router
