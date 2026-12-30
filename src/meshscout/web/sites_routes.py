"""FastAPI sub-router for sites, regional switching, geocoding, pins, archetypes, and exports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import html
import re
import secrets
import threading
import time
from typing import Annotated, Any, Dict, List, Optional, Tuple
import uuid

from fastapi import APIRouter, Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field, ValidationError

from meshscout import commands, reporting
from meshscout.adapters.geocoder import to_maidenhead
from meshscout.adapters.geodata import VERMONT_STATE_BORDER, get_cartographic_layers
from meshscout.adapters.pins import AdHocPin, pin_to_site_candidate, sample_terrain_elevation
from meshscout.adapters.regions import (
    NH_COUNTY_BOUNDS,
    NY_COUNTY_BOUNDS,
    get_state_info,
    list_north_america_regions,
    list_supported_states,
    load_state_candidates,
    resolve_north_america_bounds,
    resolve_regional_bounds,
)
from meshscout.adapters.vt_counties import (
    VERMONT_COUNTY_BOUNDS,
    VERMONT_STATE_BOUNDS,
    list_vermont_counties,
    load_county_candidates,
)
from meshscout.core.archetypes import (
    COMMUNITY_SITE_ARCHETYPES,
    SiteArchetype,
    classify_site_archetype,
    get_archetype_recommendation,
)
from meshscout.core.contracts import (
    AccessDifficulty,
    Coordinate,
    RadioConfig,
    RegionalBounds,
    Result,
    SiteCandidate,
    SiteType,
)
from meshscout.core.presets import CLIENT_ENVIRONMENT_PROFILES, build_radio_config
from meshscout.core.registry import (
    DeploymentStatus,
    LivingMeshRegistry,
    RegisteredNode,
    WorkspacePreferences,
    evaluate_home_node_reach,
)
from meshscout.core.scorer import score_site_viability
from meshscout.core.tower_registry import UnifiedTowerRegistry
from meshscout.core.viewshed import _synthetic_vermont_elevation_fn
from meshscout.reporting import generate_landowner_pitch_html
from meshscout.web.route_helpers import (
    _node_to_site_candidate,
    build_cartographic_elevation_anchors,
    close_resource_quietly,
    extract_viewport_tower_anchors,
    query_tower_candidate,
    render_custom_landowner_pitch,
    render_custom_portable_workbench,
    resolve_landowner_report_site,
    sample_2d_cartographic_elevation,
)

TOPOLOGY_AUTH_DETAIL = (
    "Hosted mode: coordinator authentication required to mutate permanent mesh topology."
)

_local_tower_registry = threading.local()


@dataclass(frozen=True)
class EndpointSiteSpec:
    """Compact site resolution specification for RF and pin endpoints."""

    site_id: Optional[str] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    elev_m: Optional[float] = None
    mast_m: Optional[float] = None
    default_is_home: bool = False


class GeocodeRequest(BaseModel):
    """Request payload for `POST /api/geocode`."""

    query: str
    apply_privacy_fuzz: bool = True
    offline_only: bool = False
    set_as_home: bool = True


class SiteStatusUpdateRequest(BaseModel):
    """Request payload for `POST /api/sites/status`."""

    site_id: str
    status: str
    notes: Optional[str] = None
    hardware_preset: Optional[str] = None


class RegionSwitchRequest(BaseModel):
    """Request payload for `POST /api/regions/switch`."""

    state: str = "VT"
    subregion: Optional[str] = None


class CountySwitchRequest(BaseModel):
    """Request payload for `POST /api/counties/switch`."""

    county: str


class CustomSiteRequest(BaseModel):
    """Request payload for `POST /api/sites/custom`."""

    name: str
    lat: float
    lon: float
    elevation_m: Optional[float] = None
    mast_height_m: float = 10.0
    site_type: str = "custom"
    hardware_preset: str = "RAK4631_SOLAR"
    notes: str = ""
    status: str = "candidate"


class CommunityProposalRequest(BaseModel):
    """Request payload for `POST /api/sites/propose`."""

    name: str
    lat: float
    lon: float
    elevation_m: Optional[float] = None
    height_agl_m: float = 10.0
    site_type: str = "custom"
    owner: str = "Community"
    notes: str = ""
    source_url: Optional[str] = None


class SampleElevationRequest(BaseModel):
    """Request payload for `POST /api/pins/sample-elevation`."""

    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)


class PromotePinRequest(BaseModel):
    """Request payload for `POST /api/pins/promote`."""

    pin: AdHocPin
    status: str = Field(default="candidate")


class LandownerReportRequest(BaseModel):
    """Request payload for custom landowner pitch sheet generation."""

    name: str = Field(..., min_length=2)
    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    elevation_m: float = Field(default=100.0)
    mast_height_m: float = Field(default=10.0, ge=1.0, le=100.0)
    site_type: str = Field(default="custom")
    contact_org: str = Field(default="Vermont Community Emergency Mesh Initiative")
    site_id: Optional[str] = Field(default=None)


class MapLayersQuery(BaseModel):
    """Query parameters for `GET /api/map/layers`."""

    min_lat: Optional[float] = None
    max_lat: Optional[float] = None
    min_lon: Optional[float] = None
    max_lon: Optional[float] = None
    state: Optional[str] = None


class TopoGridQuery(BaseModel):
    """Query parameters for `GET /api/map/topo-grid`."""

    min_lat: float = Field(..., ge=-90.0, le=90.0)
    max_lat: float = Field(..., ge=-90.0, le=90.0)
    min_lon: float = Field(..., ge=-180.0, le=180.0)
    max_lon: float = Field(..., ge=-180.0, le=180.0)
    steps: int = Field(default=18, ge=4, le=32)


class SitesListQuery(BaseModel):
    """Query parameters for `GET /api/sites`."""

    status: Optional[str] = None
    county: Optional[str] = None
    min_lat: Optional[float] = None
    max_lat: Optional[float] = None
    min_lon: Optional[float] = None
    max_lon: Optional[float] = None


def _create_node(
    self: LivingMeshRegistry,
    cand: SiteCandidate,
    status: DeploymentStatus | str = DeploymentStatus.CANDIDATE,
    hardware_preset: str = "RAK4631_SOLAR",
    owner: str = "Community",
) -> Result[RegisteredNode]:
    """Create and insert a registered node from a SiteCandidate."""
    status_enum = DeploymentStatus(status.lower()) if isinstance(status, str) else status
    is_public = cand.site_type in (
        SiteType.MOUNTAIN_PEAK,
        SiteType.FIRE_LOOKOUT,
        SiteType.WATER_TOWER,
    ) or getattr(cand, "is_public_land", False)
    node = RegisteredNode(
        site_id=cand.site_id,
        name=cand.name,
        coordinate=cand.location,
        height_agl_m=cand.mast_height_m,
        site_type=cand.site_type,
        status=status_enum,
        hardware_preset=hardware_preset,
        owner=owner,
        is_public_land=bool(is_public),
        notes=cand.notes or "",
        privacy_fuzzed=False,
        source_url=getattr(cand, "source_url", None),
        updated_at=datetime.now(timezone.utc).isoformat(),
    )
    return self.insert_node(node)


def _get_node(self: LivingMeshRegistry, site_id: str) -> Optional[RegisteredNode]:
    """Look up a registered node by site_id."""
    sid = site_id.strip()
    for node in self.list_nodes():
        if node.site_id == sid or node.site_id.upper() == sid.upper():
            return node
    return None


def _get_tower(self: UnifiedTowerRegistry, site_id: str) -> Optional[SiteCandidate]:
    """Look up a tower as a SiteCandidate by site_id."""
    return query_tower_candidate(self, site_id)


if not hasattr(LivingMeshRegistry, "create_node"):
    setattr(LivingMeshRegistry, "create_node", _create_node)
if not hasattr(LivingMeshRegistry, "get_node"):
    setattr(LivingMeshRegistry, "get_node", _get_node)
if not hasattr(UnifiedTowerRegistry, "get_tower"):
    setattr(UnifiedTowerRegistry, "get_tower", _get_tower)


def _get_thread_local_tower_registry(
    target_app: Optional[FastAPI] = None,
) -> UnifiedTowerRegistry:
    """Return or initialize a thread-local UnifiedTowerRegistry connection for target_app."""
    tower_db = None
    if target_app is not None:
        tower_db = getattr(target_app.state, "tower_db_path", None)
        if tower_db is None and hasattr(target_app.state, "tower_registry"):
            tower_db = str(target_app.state.tower_registry.db_path)
    reg_key = str(tower_db) if tower_db is not None else ""
    current_reg = getattr(_local_tower_registry, "registry", None)
    current_path = getattr(_local_tower_registry, "path", None)
    if current_reg is None or current_path != reg_key:
        close_resource_quietly(current_reg, "thread-local tower registry")
        current_reg = UnifiedTowerRegistry(db_path=tower_db)
        _local_tower_registry.registry = current_reg
        _local_tower_registry.path = reg_key
    return current_reg


def _verify_coordinator_auth_headers(
    is_hosted: bool, expected_token: str, request: Request
) -> bool:
    """Validate coordinator authentication token headers when hosted_mode is enabled."""
    if not is_hosted:
        return True
    if not expected_token:
        return False
    provided_token: Optional[str] = request.headers.get("x-club-token")
    if not provided_token and "authorization" in request.headers:
        parts = request.headers.get("authorization", "").split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            provided_token = parts[1]
    if provided_token:
        return secrets.compare_digest(provided_token.strip(), expected_token.strip())
    return False


def _verify_request_auth(request: Request) -> bool:
    """Check coordinator auth headers against `request.app.state`."""
    is_hosted = bool(getattr(request.app.state, "hosted_mode", False))
    expected_token = str(getattr(request.app.state, "club_token", ""))
    return _verify_coordinator_auth_headers(is_hosted, expected_token, request)


def _require_coordinator_auth(
    is_hosted: bool, expected_token: str, request: Request
) -> None:
    """Raise HTTP 403 if hosted-mode coordinator authentication is missing or invalid."""
    if not _verify_coordinator_auth_headers(is_hosted, expected_token, request):
        raise HTTPException(
            status_code=403,
            detail="Hosted mode: coordinator authentication required.",
        )


def _require_request_auth(
    request: Request,
    detail: str = "Hosted mode: coordinator authentication required.",
) -> None:
    """Raise HTTP 403 with `detail` when hosted-mode request authentication fails."""
    if not _verify_request_auth(request):
        raise HTTPException(status_code=403, detail=detail)


def _lookup_site_candidate(
    site_id: str,
    fixture_lookup: Dict[str, SiteCandidate],
    registry: LivingMeshRegistry,
    app_instance: FastAPI,
) -> Optional[SiteCandidate]:
    """Look up a SiteCandidate by ID across fixtures, living registry, and tower database."""
    sid = site_id.strip()
    if not sid:
        return None
    if sid in fixture_lookup:
        return fixture_lookup[sid]
    nodes_by_id = {n.site_id: n for n in registry.list_nodes()}
    if sid in nodes_by_id:
        return _node_to_site_candidate(nodes_by_id[sid], fixture_lookup)
    return query_tower_candidate(_get_thread_local_tower_registry(app_instance), sid)


def _resolve_site_from_app(app_instance: FastAPI, sid: str) -> Optional[SiteCandidate]:
    """Case-insensitively resolve a site identifier across registry, fixtures, and towers."""
    sid_clean = sid.strip()
    registry: LivingMeshRegistry = app_instance.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = app_instance.state.fixture_lookup
    nodes_by_id = {n.site_id: n for n in registry.list_nodes()}
    if sid_clean in nodes_by_id:
        return _node_to_site_candidate(nodes_by_id[sid_clean], fixture_lookup)
    for nid, node in nodes_by_id.items():
        if nid.upper() == sid_clean.upper():
            return _node_to_site_candidate(node, fixture_lookup)
    if sid_clean in fixture_lookup:
        return fixture_lookup[sid_clean]
    for cand in fixture_lookup.values():
        if cand.site_id.upper() == sid_clean.upper():
            return cand
    return query_tower_candidate(
        _get_thread_local_tower_registry(app_instance),
        sid_clean,
        allow_case_insensitive=True,
    )


def _resolve_node_county(coord: Coordinate) -> Optional[str]:
    """Identify the Vermont, New Hampshire, or New York county containing `coord`."""
    for c_name, c_bounds in VERMONT_COUNTY_BOUNDS.items():
        if c_bounds.contains(coord):
            return c_name
    for c_code, c_bounds in NH_COUNTY_BOUNDS.items():
        if c_bounds.contains(coord):
            return c_code.capitalize()
    for c_code, c_bounds in NY_COUNTY_BOUNDS.items():
        if c_bounds.contains(coord):
            return c_code.replace("_ny", "").capitalize()
    return None


def _enrich_node_dict(
    node: RegisteredNode,
    fixture_lookup: Dict[str, SiteCandidate],
) -> Dict[str, Any]:
    """Serialize a RegisteredNode enriched with `score_site_viability` metrics."""
    cand = _node_to_site_candidate(node, fixture_lookup)
    v_res = score_site_viability(site=cand)
    v = v_res.value if (v_res.ok and v_res.value is not None) else None
    data = node.model_dump(mode="json")
    data.update(
        {
            "county": _resolve_node_county(node.coordinate),
            "lat": node.coordinate.lat,
            "lon": node.coordinate.lon,
            "elevation_m": node.coordinate.elevation_m,
            "mast_height_m": node.height_agl_m,
            "has_grid_power": cand.has_grid_power,
            "solar_exposure_pct": cand.solar_exposure_pct,
            "access_difficulty": cand.access_difficulty.value,
            "composite_score": v.composite_score if v else 70.0,
            "access_and_ownership_score": v.access_and_ownership_score if v else 75.0,
            "structural_and_power_score": v.structural_and_power_score if v else 70.0,
            "rf_cleanliness_score": v.rf_cleanliness_score if v else 85.0,
            "desense_risk": v.desense_risk.value if v else "low",
            "requires_cavity_filter": v.requires_cavity_filter if v else False,
            "recommended_hardware_notes": v.recommended_hardware_notes if v else [],
        }
    )
    return data


def _resolve_named_endpoint_site(
    sid: str,
    mast_m: Optional[float],
    nodes_by_id: Dict[str, RegisteredNode],
    fixture_lookup: Dict[str, SiteCandidate],
) -> SiteCandidate:
    """Resolve an explicit non-home site ID from registry nodes or regional fixtures."""
    if sid in nodes_by_id:
        cand = _node_to_site_candidate(nodes_by_id[sid], fixture_lookup)
        return cand.model_copy(update={"mast_height_m": mast_m}) if mast_m is not None else cand
    if sid in fixture_lookup:
        cand = fixture_lookup[sid]
        return cand.model_copy(update={"mast_height_m": mast_m}) if mast_m is not None else cand
    raise HTTPException(status_code=404, detail=f"Site ID '{sid}' not found.")


def _resolve_endpoint_site(
    spec: EndpointSiteSpec,
    prefs: WorkspacePreferences,
    nodes_by_id: Dict[str, RegisteredNode],
    fixture_lookup: Dict[str, SiteCandidate],
) -> SiteCandidate:
    """Resolve an RF endpoint SiteCandidate from site ID, coordinates, or home defaults."""
    if spec.site_id and spec.site_id.strip().upper() != "HOME-NODE":
        return _resolve_named_endpoint_site(
            spec.site_id.strip(), spec.mast_m, nodes_by_id, fixture_lookup
        )
    if spec.lat is not None and spec.lon is not None:
        elev = (
            float(spec.elev_m)
            if spec.elev_m is not None
            else _synthetic_vermont_elevation_fn(float(spec.lat), float(spec.lon))
        )
        default_mast = prefs.home_height_agl_m if spec.default_is_home else 8.0
        mast = float(spec.mast_m) if spec.mast_m is not None else default_mast
        return SiteCandidate(
            site_id="HOME-NODE" if spec.default_is_home else "CUSTOM-TARGET",
            name=(
                prefs.home_name
                if spec.default_is_home
                else f"Coordinate ({spec.lat:.4f}, {spec.lon:.4f})"
            ),
            location=Coordinate(lat=float(spec.lat), lon=float(spec.lon), elevation_m=elev),
            site_type=SiteType.BUILDING_ROOFTOP if spec.default_is_home else SiteType.CUSTOM,
            mast_height_m=mast,
        )
    if spec.default_is_home:
        return SiteCandidate(
            site_id="HOME-NODE",
            name=prefs.home_name,
            location=Coordinate(
                lat=prefs.home_lat, lon=prefs.home_lon, elevation_m=prefs.home_elev_m
            ),
            site_type=SiteType.BUILDING_ROOFTOP,
            mast_height_m=(
                float(spec.mast_m) if spec.mast_m is not None else prefs.home_height_agl_m
            ),
        )
    raise HTTPException(
        status_code=400,
        detail="Target site_id or target_lat/target_lon coordinates are required.",
    )


def get_regions_endpoint() -> Dict[str, Any]:
    """Return supported US states and North American region catalogs."""
    return {
        "ok": True,
        "states": list_supported_states(),
        "north_america": list_north_america_regions(),
    }


def get_counties_endpoint() -> Dict[str, Any]:
    """Return the 14 Vermont counties catalog."""
    return {"ok": True, "counties": list_vermont_counties()}


def get_map_layers_endpoint(
    query: Annotated[MapLayersQuery, Query()],
) -> Dict[str, Any]:
    """Return offline cartographic vector layers clipped to an optional bounding box."""
    has_bbox = (
        query.min_lat is not None
        and query.max_lat is not None
        and query.min_lon is not None
        and query.max_lon is not None
    )
    if not has_bbox:
        return {"ok": True, "layers": get_cartographic_layers(bounds=None, state_code=query.state)}
    lat_min = min(float(query.min_lat), float(query.max_lat))  # type: ignore[arg-type]
    lat_max = max(float(query.min_lat), float(query.max_lat))  # type: ignore[arg-type]
    lon_min = min(float(query.min_lon), float(query.max_lon))  # type: ignore[arg-type]
    lon_max = max(float(query.min_lon), float(query.max_lon))  # type: ignore[arg-type]
    if lat_min == lat_max or lon_min == lon_max:
        raise HTTPException(
            status_code=400,
            detail="Invalid bounding box: min and max values cannot be equal.",
        )
    bounds = RegionalBounds(
        name="viewport",
        min_lat=lat_min,
        max_lat=lat_max,
        min_lon=lon_min,
        max_lon=lon_max,
    )
    return {"ok": True, "layers": get_cartographic_layers(bounds=bounds, state_code=query.state)}


def get_map_minimap_endpoint() -> Dict[str, Any]:
    """Return the Vermont state border outline and bounds for the overview minimap."""
    return {
        "ok": True,
        "state_border": VERMONT_STATE_BORDER,
        "bounds": {
            "min_lat": 42.7269,
            "max_lat": 45.0131,
            "min_lon": -73.4379,
            "max_lon": -71.5033,
        },
    }


def get_map_topo_grid_endpoint(
    request: Request,
    query: Annotated[TopoGridQuery, Query()],
) -> Dict[str, Any]:
    """Sample a bounded 2D elevation grid from regional summits, towns, and pack towers."""
    lat_min = min(query.min_lat, query.max_lat)
    lat_max = max(query.min_lat, query.max_lat)
    lon_min = min(query.min_lon, query.max_lon)
    lon_max = max(query.min_lon, query.max_lon)
    if lat_min == lat_max or lon_min == lon_max:
        raise HTTPException(
            status_code=400,
            detail="Invalid bounding box: min and max values cannot be equal.",
        )
    steps = query.steps
    lat_step = (lat_max - lat_min) / (steps - 1)
    lon_step = (lon_max - lon_min) / (steps - 1)
    anchors = build_cartographic_elevation_anchors()
    tower_anchors = extract_viewport_tower_anchors(
        _get_thread_local_tower_registry(request.app), lat_min, lat_max, lon_min, lon_max
    )
    grid: List[List[float]] = []
    min_m = float("inf")
    max_m = float("-inf")
    for r in range(steps):
        lat = lat_min + r * lat_step
        row: List[float] = []
        for c in range(steps):
            lon = lon_min + c * lon_step
            elev = sample_2d_cartographic_elevation(lat, lon, anchors, tower_anchors)
            row.append(elev)
            if elev < min_m:
                min_m = elev
            if elev > max_m:
                max_m = elev
        grid.append(row)
    return {
        "ok": True,
        "steps": steps,
        "min_m": min_m,
        "max_m": max_m,
        "bounds": {
            "min_lat": lat_min,
            "max_lat": lat_max,
            "min_lon": lon_min,
            "max_lon": lon_max,
        },
        "grid": grid,
    }


def _match_vermont_county_bounds(county_raw: str) -> Tuple[Optional[str], Optional[RegionalBounds]]:
    """Match a user-supplied Vermont county label to canonical county bounds."""
    norm = county_raw.strip().lower()
    stripped = norm.removeprefix("vt_").removesuffix("_county").removesuffix(" county").strip()
    for name, bounds in VERMONT_COUNTY_BOUNDS.items():
        if name.lower() in (norm, stripped):
            return name, bounds
    return None, None


def switch_county_endpoint(request: Request, req: CountySwitchRequest) -> Dict[str, Any]:
    """Seed and switch the active workspace viewport to a Vermont county."""
    _require_request_auth(request)
    c_res = load_county_candidates(req.county)
    if not c_res.ok or c_res.value is None:
        detail = c_res.error.message if c_res.error else f"Failed to load county '{req.county}'"
        raise HTTPException(status_code=400, detail=detail)
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    candidates = c_res.value
    registry.seed_candidates(candidates)
    for cand in candidates:
        fixture_lookup[cand.site_id] = cand

    matched_name, matched_bounds = _match_vermont_county_bounds(req.county)
    if matched_bounds is None or matched_name is None:
        matched_bounds = VERMONT_STATE_BOUNDS
        matched_name = "Statewide"

    prefs = registry.get_preferences()
    registry.save_preferences(
        prefs.model_copy(
            update={
                "last_region": f"vt_{matched_name.lower().replace(' ', '_')}",
                "last_lat": (matched_bounds.min_lat + matched_bounds.max_lat) / 2.0,
                "last_lon": (matched_bounds.min_lon + matched_bounds.max_lon) / 2.0,
            }
        )
    )
    nodes_by_id = {n.site_id: n for n in registry.list_nodes()}
    enriched = [
        _enrich_node_dict(nodes_by_id[c.site_id], fixture_lookup)
        for c in candidates
        if c.site_id in nodes_by_id
    ]
    return {
        "ok": True,
        "county": matched_name,
        "sites_count": len(candidates),
        "bounds": matched_bounds.model_dump(mode="json"),
        "sites": enriched,
    }


def _resolve_switch_region_data(
    req: RegionSwitchRequest,
) -> Tuple[RegionalBounds, List[SiteCandidate]]:
    """Resolve bounds and initial site candidates for `POST /api/regions/switch`."""
    bounds_res = resolve_regional_bounds(req.state, req.subregion)
    if bounds_res.ok and bounds_res.value is not None:
        bounds = bounds_res.value
    else:
        na_res = resolve_north_america_bounds(req.state, req.subregion)
        if not na_res.ok or na_res.value is None:
            detail = (
                bounds_res.error.message
                if bounds_res.error
                else f"Failed to resolve bounds for state '{req.state}'"
            )
            raise HTTPException(status_code=400, detail=detail)
        bounds = na_res.value

    candidates_res = load_state_candidates(req.state, req.subregion)
    if candidates_res.ok and candidates_res.value is not None:
        return bounds, candidates_res.value
    if get_state_info(req.state, include_national=True) is not None:
        return bounds, []
    detail = (
        candidates_res.error.message
        if candidates_res.error
        else f"Failed to load candidates for state '{req.state}'"
    )
    raise HTTPException(status_code=400, detail=detail)


def switch_region_endpoint(request: Request, req: RegionSwitchRequest) -> Dict[str, Any]:
    """Switch the active regional state or province and seed available site candidates."""
    _require_request_auth(request)
    bounds, candidates = _resolve_switch_region_data(req)
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    registry.seed_candidates(candidates)
    for cand in candidates:
        fixture_lookup[cand.site_id] = cand

    last_region = (
        f"{req.state.lower()}_{req.subregion.lower()}" if req.subregion else req.state.lower()
    )
    prefs = registry.get_preferences()
    registry.save_preferences(
        prefs.model_copy(
            update={
                "last_region": last_region,
                "last_lat": (bounds.min_lat + bounds.max_lat) / 2.0,
                "last_lon": (bounds.min_lon + bounds.max_lon) / 2.0,
                "last_zoom": 10 if req.subregion else 8,
            }
        )
    )
    return {
        "ok": True,
        "state": req.state,
        "subregion": req.subregion,
        "bounds": bounds.model_dump(),
        "sites_count": len(candidates),
    }


def _seed_viewport_counties_if_sparse(
    registry: LivingMeshRegistry,
    fixture_lookup: Dict[str, SiteCandidate],
    bbox: Tuple[float, float, float, float],
) -> None:
    """Lazily seed bundled county candidates when a requested viewport has fewer than 5 sites."""
    lat_min, lat_max, lon_min, lon_max = bbox
    in_view = [
        n
        for n in registry.list_nodes()
        if lat_min <= n.coordinate.lat <= lat_max and lon_min <= n.coordinate.lon <= lon_max
    ]
    if len(in_view) >= 5:
        return
    all_res = load_county_candidates("all")
    if not all_res.ok or not all_res.value:
        return
    matching = [
        c
        for c in all_res.value
        if lat_min <= c.location.lat <= lat_max and lon_min <= c.location.lon <= lon_max
    ]
    if matching:
        registry.seed_candidates(matching)
        for cand in matching:
            fixture_lookup[cand.site_id] = cand


def _parse_optional_status_filter(raw_status: Optional[str]) -> Optional[DeploymentStatus]:
    """Parse an optional deployment status query string, treating 'all'/empty as None."""
    if raw_status is None or not raw_status.strip() or raw_status.strip().lower() == "all":
        return None
    try:
        return DeploymentStatus(raw_status.strip().lower())
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail=f"Unknown deployment status '{raw_status}'"
        ) from exc


def _extract_query_bbox(query: SitesListQuery) -> Optional[Tuple[float, float, float, float]]:
    """Return normalized (min_lat, max_lat, min_lon, max_lon) if all bbox params exist."""
    vals = (query.min_lat, query.max_lat, query.min_lon, query.max_lon)
    if any(v is None for v in vals):
        return None
    lat_a, lat_b, lon_a, lon_b = float(vals[0]), float(vals[1]), float(vals[2]), float(vals[3])  # type: ignore[arg-type]
    return (min(lat_a, lat_b), max(lat_a, lat_b), min(lon_a, lon_b), max(lon_a, lon_b))


def list_sites_endpoint(
    request: Request,
    query: Annotated[SitesListQuery, Query()],
) -> Dict[str, Any]:
    """List living mesh registry sites filtered by deployment status, county, and viewport."""
    filter_status = _parse_optional_status_filter(query.status)
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    bbox = _extract_query_bbox(query)
    if bbox is not None:
        _seed_viewport_counties_if_sparse(registry, fixture_lookup, bbox)
        nodes = [
            n
            for n in registry.list_nodes(status=filter_status)
            if bbox[0] <= n.coordinate.lat <= bbox[1] and bbox[2] <= n.coordinate.lon <= bbox[3]
        ]
    else:
        nodes = registry.list_nodes(status=filter_status)

    if query.county is not None and query.county.strip() and query.county.strip().lower() != "all":
        _, matched_bounds = _match_vermont_county_bounds(query.county)
        if matched_bounds is not None:
            nodes = [n for n in nodes if matched_bounds.contains(n.coordinate)]

    enriched = [_enrich_node_dict(n, fixture_lookup) for n in nodes]
    return {"ok": True, "count": len(enriched), "sites": enriched}


def update_site_status_endpoint(
    req: SiteStatusUpdateRequest, request: Request
) -> Dict[str, Any]:
    """Update deployment status, notes, or hardware preset for an existing site."""
    _require_request_auth(request, detail=TOPOLOGY_AUTH_DETAIL)
    try:
        status_enum = DeploymentStatus(req.status.strip().lower())
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid status '{req.status}'. Expected candidate, testing, "
                "active_on_air, blocked, or dismantled."
            ),
        ) from exc

    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    res = registry.update_node_status(
        site_id=req.site_id,
        status=status_enum,
        notes=req.notes,
        hardware_preset=req.hardware_preset,
    )
    if not res.ok or res.value is None:
        detail = res.error.message if res.error else f"Site '{req.site_id}' not found."
        raise HTTPException(status_code=404, detail=detail)

    return {
        "ok": True,
        "node": res.value.model_dump(mode="json"),
        "site": _enrich_node_dict(res.value, fixture_lookup),
    }


def _validate_http_source_url(raw_url: Optional[str]) -> Optional[str]:
    """Validate optional external source URLs to reject `javascript:` or non-HTTP schemes."""
    if raw_url is None:
        return None
    cleaned = raw_url.strip()
    if not cleaned:
        return None
    lowered = cleaned.lower()
    if "javascript:" in lowered or not (
        lowered.startswith("http://") or lowered.startswith("https://")
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                "Invalid source_url: must start with http:// or https:// "
                "and cannot contain javascript:"
            ),
        )
    return cleaned


def _parse_site_type_or_custom(raw_site_type: Any) -> SiteType:
    """Coerce a site_type string or enum into `SiteType`, falling back to `SiteType.CUSTOM`."""
    if isinstance(raw_site_type, SiteType):
        return raw_site_type
    try:
        return SiteType(str(raw_site_type).lower())
    except (ValueError, KeyError):
        return SiteType.CUSTOM


def propose_community_site_endpoint(
    req: CommunityProposalRequest, request: Request
) -> Dict[str, Any]:
    """Insert a community-proposed site candidate into the living mesh registry."""
    _require_request_auth(request, detail=TOPOLOGY_AUTH_DETAIL)
    clean_url = _validate_http_source_url(req.source_url)
    if not (-90.0 <= req.lat <= 90.0 and -180.0 <= req.lon <= 180.0):
        raise HTTPException(status_code=400, detail="Invalid lat/lon coordinates")

    elev = (
        float(req.elevation_m)
        if req.elevation_m is not None
        else _synthetic_vermont_elevation_fn(float(req.lat), float(req.lon))
    )
    site_id = f"COMM-{uuid.uuid4().hex[:8].upper()}"
    new_node = RegisteredNode(
        site_id=site_id,
        name=req.name.strip() or "Community Proposed Site",
        coordinate=Coordinate(lat=float(req.lat), lon=float(req.lon), elevation_m=elev),
        height_agl_m=float(req.height_agl_m),
        site_type=_parse_site_type_or_custom(req.site_type),
        status=DeploymentStatus.CANDIDATE,
        hardware_preset="RAK4631_SOLAR",
        owner=req.owner.strip() or "Community",
        is_public_land=False,
        notes=req.notes.strip(),
        privacy_fuzzed=False,
        source_url=clean_url,
        updated_at=datetime.now(timezone.utc).isoformat(),
    )
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    ins_res = registry.insert_node(new_node)
    if not ins_res.ok or ins_res.value is None:
        raise HTTPException(
            status_code=500, detail="Failed to insert community proposal into registry"
        )
    fixture_lookup[site_id] = _node_to_site_candidate(ins_res.value, fixture_lookup)
    return {
        "ok": True,
        "node": ins_res.value.model_dump(mode="json"),
        "site": _enrich_node_dict(ins_res.value, fixture_lookup),
    }


def create_custom_site_endpoint(req: CustomSiteRequest, request: Request) -> Dict[str, Any]:
    """Create a user-authored custom repeater candidate in the living mesh registry."""
    _require_request_auth(request, detail=TOPOLOGY_AUTH_DETAIL)
    if not (-90.0 <= req.lat <= 90.0 and -180.0 <= req.lon <= 180.0):
        raise HTTPException(status_code=400, detail="Invalid lat/lon coordinates")

    elev = (
        float(req.elevation_m)
        if req.elevation_m is not None
        else _synthetic_vermont_elevation_fn(float(req.lat), float(req.lon))
    )
    try:
        status_enum = DeploymentStatus(req.status.lower())
    except (ValueError, KeyError):
        status_enum = DeploymentStatus.CANDIDATE

    slug = re.sub(r"[^A-Za-z0-9]+", "-", req.name.strip().upper())[:10].strip("-") or "SITE"
    site_id = f"USER-{slug}-{int(time.time()) % 100000:05d}"
    new_node = RegisteredNode(
        site_id=site_id,
        name=req.name.strip() or "Custom User Site",
        coordinate=Coordinate(lat=float(req.lat), lon=float(req.lon), elevation_m=elev),
        height_agl_m=float(req.mast_height_m),
        site_type=_parse_site_type_or_custom(req.site_type),
        status=status_enum,
        hardware_preset=req.hardware_preset or "RAK4631_SOLAR",
        owner="User",
        is_public_land=False,
        notes=req.notes.strip(),
        privacy_fuzzed=False,
        updated_at=datetime.now(timezone.utc).isoformat(),
    )
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    ins_res = registry.insert_node(new_node)
    if not ins_res.ok or ins_res.value is None:
        raise HTTPException(status_code=500, detail="Failed to insert custom site into registry")
    fixture_lookup[site_id] = _node_to_site_candidate(ins_res.value, fixture_lookup)
    return {
        "ok": True,
        "node": ins_res.value.model_dump(mode="json"),
        "site": _enrich_node_dict(ins_res.value, fixture_lookup),
    }


def _apply_geocode_home_prefs(
    request: Request, loc: Any, apply_fuzz: bool
) -> Tuple[WorkspacePreferences, bool]:
    """Update home preferences after geocoding without mutating hosted-mode server state."""
    registry: LivingMeshRegistry = request.app.state.registry
    prefs = registry.get_preferences()
    updated = prefs.model_copy(
        update={
            "home_name": loc.display_name,
            "home_lat": loc.coordinate.lat,
            "home_lon": loc.coordinate.lon,
            "home_elev_m": loc.coordinate.elevation_m,
            "last_lat": loc.coordinate.lat,
            "last_lon": loc.coordinate.lon,
            "last_elev_m": loc.coordinate.elevation_m,
            "privacy_fuzz_enabled": apply_fuzz,
        }
    )
    if getattr(request.app.state, "hosted_mode", False):
        return updated, True
    return registry.save_preferences(updated), False


def geocode_location_endpoint(request: Request, req: GeocodeRequest) -> Any:
    """Resolve an address, town, or Maidenhead grid query with optional privacy fuzzing."""
    geocoder = request.app.state.geocoder
    res = geocoder.geocode(
        query=req.query,
        apply_privacy_fuzz=req.apply_privacy_fuzz,
        offline_only=req.offline_only,
    )
    if (
        not res.ok
        and req.offline_only
        and res.error
        and res.error.code == "LOCATION_NOT_FOUND_OFFLINE"
    ):
        res = geocoder.geocode(
            query=req.query,
            apply_privacy_fuzz=req.apply_privacy_fuzz,
            offline_only=False,
        )
    if not res.ok or res.value is None:
        err = (
            res.error.model_dump()
            if res.error
            else {"code": "GEOCODE_FAILED", "message": "Unable to resolve query"}
        )
        return JSONResponse(status_code=404, content={"ok": False, "error": err})

    loc = res.value
    if loc.coordinate.elevation_m <= 0.0:
        elev_m = _synthetic_vermont_elevation_fn(loc.coordinate.lat, loc.coordinate.lon)
        loc = loc.model_copy(
            update={
                "coordinate": loc.coordinate.model_copy(update={"elevation_m": elev_m}),
                "raw_coordinate": loc.raw_coordinate.model_copy(update={"elevation_m": elev_m}),
                "fuzzed_coordinate": loc.fuzzed_coordinate.model_copy(
                    update={"elevation_m": elev_m}
                ),
            }
        )

    registry: LivingMeshRegistry = request.app.state.registry
    prefs = registry.get_preferences()
    client_local_home = False
    if req.set_as_home:
        prefs, client_local_home = _apply_geocode_home_prefs(
            request, loc, req.apply_privacy_fuzz
        )
    resp: Dict[str, Any] = {
        "ok": True,
        "location": loc.model_dump(mode="json"),
        "maidenhead": loc.maidenhead_grid,
        "preferences": prefs.model_dump(mode="json"),
    }
    if client_local_home:
        resp["client_local_home"] = True
        resp["message"] = "Home location set locally in browser (hosted community mode)."
    return resp


def sample_elevation_endpoint(req: SampleElevationRequest) -> Dict[str, Any]:
    """Sample terrain elevation in meters for an arbitrary geographic coordinate."""
    return {
        "ok": True,
        "lat": req.lat,
        "lon": req.lon,
        "elevation_m": sample_terrain_elevation(req.lat, req.lon),
    }


def promote_pin_endpoint(request: Request, req: PromotePinRequest) -> Dict[str, Any]:
    """Promote an ad-hoc map pin into a persistent living mesh registry site."""
    _require_request_auth(request)
    cand = pin_to_site_candidate(req.pin)
    try:
        status_enum = (
            DeploymentStatus(req.status.lower()) if isinstance(req.status, str) else req.status
        )
    except (ValueError, KeyError):
        status_enum = DeploymentStatus.CANDIDATE

    registry: LivingMeshRegistry = request.app.state.registry
    res = registry.create_node(cand, status=status_enum)  # type: ignore[attr-defined]
    if not res.ok or res.value is None:
        detail = res.error.message if res.error else "Failed to promote pin to registry"
        raise HTTPException(status_code=500, detail=detail)
    request.app.state.fixture_lookup[cand.site_id] = cand
    return {"ok": True, "site_id": cand.site_id, "name": cand.name}


def export_club_snapshot_endpoint(
    request: Request,
    fuzz_private_nodes: bool = Query(default=True),
) -> Dict[str, Any]:
    """Export a JSON snapshot of the living mesh registry with optional privacy fuzzing."""
    snap = request.app.state.registry.export_snapshot(fuzz_private_nodes=fuzz_private_nodes)
    return {"ok": True, **snap}


def _validate_snapshot_nodes(raw_nodes: Any) -> None:
    """Enforce node-count cap, default `updated_at`, and HTTP URL safety on snapshot nodes."""
    if not isinstance(raw_nodes, list):
        return
    if len(raw_nodes) > 500:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Snapshot payload contains {len(raw_nodes)} nodes, "
                "exceeding maximum limit of 500 nodes."
            ),
        )
    for node_data in raw_nodes:
        if not isinstance(node_data, dict):
            continue
        if not node_data.get("updated_at"):
            node_data["updated_at"] = datetime.now(timezone.utc).isoformat()
        src_url = node_data.get("source_url")
        if isinstance(src_url, str):
            _validate_http_source_url(src_url)


def import_club_snapshot_endpoint(
    request: Request,
    payload: Dict[str, Any] = Body(...),
) -> Dict[str, Any]:
    """Validate and import a club mesh registry snapshot."""
    _require_request_auth(request, detail=TOPOLOGY_AUTH_DETAIL)
    target_payload = payload.get("snapshot") if "snapshot" in payload else payload
    if not isinstance(target_payload, dict):
        raise HTTPException(status_code=400, detail="Invalid snapshot JSON payload.")
    _validate_snapshot_nodes(target_payload.get("nodes"))

    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    res = registry.import_snapshot(target_payload)
    if not res.ok or res.value is None:
        detail = res.error.message if res.error else "Snapshot import failed."
        raise HTTPException(status_code=400, detail=detail)

    for node in registry.list_nodes():
        if node.site_id not in fixture_lookup:
            fixture_lookup[node.site_id] = _node_to_site_candidate(node, fixture_lookup)
    return {"ok": True, "imported_count": res.value}


def get_landowner_pitch_sheet_endpoint(request: Request, site_id: str) -> HTMLResponse:
    """Render a printable 1-page civic landowner host brief HTML document for `site_id`."""
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    nodes_by_id = {n.site_id: n for n in registry.list_nodes()}
    if site_id not in nodes_by_id and site_id not in fixture_lookup:
        raise HTTPException(status_code=404, detail=f"Site '{site_id}' not found.")

    node = nodes_by_id.get(site_id)
    if node is None:
        cand = fixture_lookup[site_id]
        node = RegisteredNode(
            site_id=cand.site_id,
            name=cand.name,
            coordinate=cand.location,
            height_agl_m=cand.mast_height_m,
            site_type=cand.site_type,
            status=DeploymentStatus.CANDIDATE,
            hardware_preset="RAK4631_SOLAR",
            is_public_land=True,
            notes=cand.notes or "",
            updated_at="2026-10-26T00:00:00Z",
        )
    else:
        cand = _node_to_site_candidate(node, fixture_lookup)

    prefs = registry.get_preferences()
    html_out = render_custom_landowner_pitch(
        reporting, cand, node, prefs
    ) or generate_landowner_pitch_html(site=cand)
    return HTMLResponse(content=html_out, status_code=200)


def get_landowner_report_endpoint(
    request: Request,
    site_id: str,
    format: Optional[str] = Query(default=None),
    contact_org: str = Query(default="Vermont Community Emergency Mesh Initiative"),
) -> Any:
    """Return landowner report HTML or JSON envelope for a known site ID."""
    sid = site_id.strip()
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    site = resolve_landowner_report_site(
        sid,
        registry,
        fixture_lookup,
        _get_thread_local_tower_registry(request.app),
        lambda s: _lookup_site_candidate(s, fixture_lookup, registry, request.app),
    )
    if site is None:
        return JSONResponse(status_code=404, content={"ok": False, "error": "Site not found"})

    html_content = generate_landowner_pitch_html(site=site, contact_org=contact_org)
    if format and format.strip().lower() == "html":
        return HTMLResponse(content=html_content, status_code=200)
    return {"ok": True, "site_id": site.site_id, "site_name": site.name, "html": html_content}


def post_landowner_report_endpoint(
    req: LandownerReportRequest,
    format: Optional[str] = Query(default=None),
) -> Any:
    """Generate a custom landowner host brief from ad-hoc coordinates and site metadata."""
    raw_id = req.site_id
    if not raw_id:
        clean_slug = re.sub(r"[^A-Za-z0-9]+", "-", req.name.strip()).strip("-").upper()
        raw_id = (
            f"CUSTOM-{clean_slug[:16]}"
            if clean_slug
            else f"CUSTOM-{uuid.uuid4().hex[:8].upper()}"
        )
    site = SiteCandidate(
        site_id=raw_id,
        name=req.name.strip(),
        location=Coordinate(
            lat=float(req.lat), lon=float(req.lon), elevation_m=float(req.elevation_m)
        ),
        site_type=_parse_site_type_or_custom(req.site_type),
        mast_height_m=float(req.mast_height_m),
        has_grid_power=False,
        solar_exposure_pct=90.0,
        access_difficulty=AccessDifficulty.MODERATE,
    )
    html_content = generate_landowner_pitch_html(site=site, contact_org=req.contact_org)
    if format and format.strip().lower() == "html":
        return HTMLResponse(content=html_content, status_code=200)
    return {"ok": True, "site_id": site.site_id, "site_name": site.name, "html": html_content}


def _render_portable_site_rows(sites: List[Dict[str, Any]]) -> str:
    """Format HTML table rows for the portable workbench site registry section."""
    rows: List[str] = []
    for s in sites:
        rows.append(
            f"<tr>"
            f"<td><code>{html.escape(str(s['site_id']))}</code></td>"
            f"<td>{html.escape(str(s['name']))}</td>"
            f"<td>{html.escape(str(s['site_type']))}</td>"
            f"<td><strong>{html.escape(str(s['status']).upper())}</strong></td>"
            f"<td>{float(s['elevation_m']):.1f} m</td>"
            f"<td>{float(s['composite_score']):.1f}</td>"
            f"<td>{html.escape(str(s['desense_risk']).upper())}</td>"
            f"<td>{html.escape(str(s.get('notes') or ''))}</td>"
            f"</tr>"
        )
    return "".join(rows)


def _render_portable_reach_rows(home_report: Dict[str, Any]) -> str:
    """Format HTML table rows for the top-15 home node reach ranking section."""
    rows: List[str] = []
    for t in home_report.get("ranked_towers", [])[:15]:
        dl_m = t.get("downlink_margin_db")
        ul_m = t.get("uplink_margin_db")
        r_state = t.get("reachability_state")
        if dl_m is not None and ul_m is not None:
            state_suffix = f" [{html.escape(str(r_state)).upper()}]" if r_state else ""
            margin_cell = (
                f"{float(t['link_margin_db']):.1f} dB "
                f"(DL {float(dl_m):.1f} / UL {float(ul_m):.1f}){state_suffix}"
            )
        else:
            margin_cell = f"{float(t['link_margin_db']):.1f} dB"
        rows.append(
            f"<tr>"
            f"<td>#{t['recommended_rank']}</td>"
            f"<td><code>{html.escape(str(t['site_id']))}</code></td>"
            f"<td>{html.escape(str(t['name']))}</td>"
            f"<td>{float(t['azimuth_deg']):.1f}&deg; ({html.escape(str(t['cardinal_direction']))})</td>"
            f"<td>{float(t['distance_km']):.2f} km</td>"
            f"<td>{float(t['rx_power_dbm']):.1f} dBm</td>"
            f"<td>{margin_cell}</td>"
            f"<td>{'CLEAR' if t['has_line_of_sight'] else 'GRAZING/NLOS'}</td>"
            f"</tr>"
        )
    return "".join(rows)


def _fallback_portable_workbench_html(
    prefs: WorkspacePreferences,
    sites: List[Dict[str, Any]],
    home_report: Dict[str, Any],
) -> str:
    """Render a standalone downloadable HTML report snapshot of the Living Mesh Registry."""
    maiden = to_maidenhead(
        Coordinate(lat=prefs.home_lat, lon=prefs.home_lon, elevation_m=prefs.home_elev_m)
    )
    reach_html = _render_portable_reach_rows(home_report)
    sites_html = _render_portable_site_rows(sites)
    best_az = home_report.get("best_azimuth_deg") or "N/A"
    best_card = html.escape(str(home_report.get("best_cardinal_direction") or "N/A"))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>MeshScout Portable Workbench Report - {html.escape(prefs.last_region)}</title>
<style>
  body {{ font-family: Consolas, "SFMono-Regular", Menlo, monospace; background: #0d1310; color: #e2ece7; margin: 0; padding: 24px 32px; }}
  h1, h2 {{ color: #36d399; text-transform: uppercase; letter-spacing: 0.05em; }}
  .meta {{ border: 1px solid #23382e; background: #121c17; padding: 14px 18px; margin-bottom: 20px; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 24px; font-size: 12px; }}
  th, td {{ border: 1px solid #23382e; padding: 6px 8px; text-align: left; }}
  th {{ background: #16241d; color: #36d399; }}
  tr:nth-child(even) {{ background: #101814; }}
</style>
</head>
<body>
  <h1>M E S H S C O U T // Portable Club Snapshot</h1>
  <div class="meta">
    <div><strong>Home Node:</strong> {html.escape(prefs.home_name)} ({prefs.home_lat:.4f}, {prefs.home_lon:.4f} | Grid: {html.escape(maiden)} | Mast: {prefs.home_height_agl_m:.1f}m AGL)</div>
    <div><strong>Active Profile:</strong> Hardware={html.escape(prefs.hardware_preset)} | Protocol={html.escape(prefs.protocol_profile)} | Season={html.escape(prefs.season_profile)}</div>
    <div><strong>Recommended Antenna Heading:</strong> {best_az}&deg; ({best_card})</div>
  </div>
  <h2>1. 360&deg; Home Node Reach Ranking (Top 15 Towers)</h2>
  <table>
    <thead><tr><th>Rank</th><th>Site ID</th><th>Name</th><th>Azimuth</th><th>Distance</th><th>RX Power</th><th>Link Margin</th><th>LOS</th></tr></thead>
    <tbody>{reach_html}</tbody>
  </table>
  <h2>2. Regional Living Mesh Registry ({len(sites)} Sites)</h2>
  <table>
    <thead><tr><th>Site ID</th><th>Name</th><th>Type</th><th>Status</th><th>Elev (ASL)</th><th>Score</th><th>Desense</th><th>Notes</th></tr></thead>
    <tbody>{sites_html}</tbody>
  </table>
</body>
</html>"""


def _resolve_export_client_reach_opts(
    prefs: WorkspacePreferences,
    client_preset: Optional[str],
    client_env: Optional[str],
) -> Tuple[Optional[RadioConfig], float, float]:
    """Resolve optional asymmetric client radio, clutter loss, and AGL for portable HTML export."""
    home_agl = prefs.home_height_agl_m
    if client_preset is None and client_env is None:
        return None, 0.0, home_agl
    c_hw = (client_preset or prefs.hardware_preset).strip().upper()
    c_res = build_radio_config(
        hardware_id=c_hw,
        protocol_id=prefs.protocol_profile,
        season_id=prefs.season_profile,
    )
    if not c_res.ok or c_res.value is None:
        detail = c_res.error.message if c_res.error else "Invalid client_preset"
        raise HTTPException(status_code=400, detail=detail)
    if client_env is None:
        return c_res.value, 0.0, home_agl
    env_k = client_env.strip().upper()
    if env_k not in CLIENT_ENVIRONMENT_PROFILES:
        raise HTTPException(status_code=400, detail=f"Unknown client_env '{client_env}'.")
    env_p = CLIENT_ENVIRONMENT_PROFILES[env_k]
    return c_res.value, env_p.clutter_loss_db, env_p.default_agl_m


def export_portable_html_endpoint(
    request: Request,
    client_preset: Optional[str] = Query(default=None),
    client_env: Optional[str] = Query(default=None),
) -> HTMLResponse:
    """Export a standalone portable HTML club snapshot with home reach rankings."""
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    prefs = registry.get_preferences()
    nodes = registry.list_nodes()
    enriched_sites = [_enrich_node_dict(n, fixture_lookup) for n in nodes]
    radio_res = build_radio_config(
        hardware_id=prefs.hardware_preset,
        protocol_id=prefs.protocol_profile,
        season_id=prefs.season_profile,
    )
    client_radio, env_loss_db, home_agl = _resolve_export_client_reach_opts(
        prefs, client_preset, client_env
    )
    reach_res = evaluate_home_node_reach(
        home_coord=Coordinate(
            lat=prefs.home_lat, lon=prefs.home_lon, elevation_m=prefs.home_elev_m
        ),
        home_height_agl_m=home_agl,
        nodes=nodes,
        radio=radio_res.value if radio_res.ok else None,
        elevation_fn=_synthetic_vermont_elevation_fn,
        client_radio=client_radio,
        client_env_loss_db=env_loss_db,
        protocol_id=prefs.protocol_profile,
        season_id=prefs.season_profile,
    )
    if (
        custom_html := render_custom_portable_workbench(
            reporting, prefs, nodes, enriched_sites, reach_res
        )
    ) is not None:
        return HTMLResponse(content=custom_html, status_code=200)
    reach_dict = (
        reach_res.value.model_dump(mode="json")
        if (reach_res.ok and reach_res.value is not None)
        else {"ranked_towers": []}
    )
    html_out = _fallback_portable_workbench_html(
        prefs=prefs, sites=enriched_sites, home_report=reach_dict
    )
    return HTMLResponse(content=html_out, status_code=200)


def export_gpx_file_endpoint(request: Request) -> Response:
    """Export living mesh registry sites and home QTH as GPX 1.1 waypoints."""
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    prefs = registry.get_preferences()
    candidates = [_node_to_site_candidate(n, fixture_lookup) for n in registry.list_nodes()]
    home_coord = Coordinate(lat=prefs.home_lat, lon=prefs.home_lon, elevation_m=prefs.home_elev_m)
    gpx_xml = reporting.export_gpx_waypoints(
        sites=candidates, include_home=home_coord, home_name=prefs.home_name
    )
    return Response(
        content=gpx_xml,
        media_type="application/gpx+xml",
        headers={"Content-Disposition": 'attachment; filename="meshscout_waypoints.gpx"'},
    )


def export_kml_file_endpoint(request: Request) -> Response:
    """Export living mesh registry sites and home QTH as a Google Earth KML document."""
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    prefs = registry.get_preferences()
    candidates = [_node_to_site_candidate(n, fixture_lookup) for n in registry.list_nodes()]
    home_coord = Coordinate(lat=prefs.home_lat, lon=prefs.home_lon, elevation_m=prefs.home_elev_m)
    kml_xml = reporting.export_kml_document(
        sites=candidates, include_home=home_coord, home_name=prefs.home_name
    )
    return Response(
        content=kml_xml,
        media_type="application/vnd.google-earth.kml+xml",
        headers={"Content-Disposition": 'attachment; filename="meshscout_topology.kml"'},
    )


def export_geojson_file_endpoint(request: Request) -> Response:
    """Export living mesh registry sites as an RFC 7946 GeoJSON FeatureCollection."""
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    candidates = [_node_to_site_candidate(n, fixture_lookup) for n in registry.list_nodes()]
    geojson_data = reporting.export_geojson_feature_collection(sites=candidates)
    return JSONResponse(
        content=geojson_data,
        headers={"Content-Disposition": 'attachment; filename="meshscout_nodes.geojson"'},
    )


def get_community_archetypes_endpoint() -> Dict[str, Any]:
    """List all canonical community deployment archetypes and cross-protocol mappings."""
    return {
        "ok": True,
        "archetypes": {
            k.value: v.model_dump(mode="json") for k, v in COMMUNITY_SITE_ARCHETYPES.items()
        },
    }


def evaluate_site_archetype_endpoint(
    request: Request,
    site_id: str,
    protocol_family: str = Query(
        "Meshtastic",
        description="Target protocol (Meshtastic, MeshCore, Reticulum, GenericLoRa)",
    ),
    exposed_population: int = Query(5000, description="Estimated exposed population"),
) -> Dict[str, Any]:
    """Classify a site candidate into its community archetype and return cross-protocol guidance."""
    site = commands._resolve_site_by_id(site_id) or _resolve_site_from_app(request.app, site_id)
    if site is None:
        raise HTTPException(status_code=404, detail=f"Site ID '{site_id}' not found.")

    arch = classify_site_archetype(site, exposed_population=exposed_population)
    guidance = get_archetype_recommendation(arch, protocol_family=protocol_family)
    spec = COMMUNITY_SITE_ARCHETYPES[arch]
    all_mappings = {k: v.model_dump(mode="json") for k, v in spec.protocol_mappings.items()}
    is_mega_summit = arch == SiteArchetype.ALPINE_MEGA_SUMMIT
    return {
        "ok": True,
        "site_id": site.site_id,
        "site_name": site.name,
        "elevation_m": site.location.elevation_m,
        "mast_height_m": site.mast_height_m,
        "site_type": site.site_type.value,
        "archetype": arch.value,
        "archetype_label": spec.label,
        "is_mega_summit": is_mega_summit,
        "split_horizon_required": is_mega_summit,
        "anti_pattern_warning": (
            "CRITICAL: Elevated summit. Do NOT operate a single-radio co-channel "
            "repeater on the public channel."
            if is_mega_summit
            else None
        ),
        "protocol_recommendation": guidance,
        "all_protocol_mappings": all_mappings,
    }


def update_workspace_state_impl(request: Request, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and persist updated workspace preferences when coordinator auth passes."""
    _require_request_auth(request)
    registry: LivingMeshRegistry = request.app.state.registry
    current_data = registry.get_preferences().model_dump()
    allowed_fields = set(WorkspacePreferences.model_fields.keys())
    for key, val in payload.items():
        if key in allowed_fields and val is not None:
            current_data[key] = val
    try:
        updated_prefs = WorkspacePreferences(**current_data)
    except (ValidationError, ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=400, detail=f"Invalid preferences update: {exc}"
        ) from exc

    saved = registry.save_preferences(updated_prefs)
    maidenhead = to_maidenhead(
        Coordinate(lat=saved.home_lat, lon=saved.home_lon, elevation_m=saved.home_elev_m)
    )
    return {
        "ok": True,
        "preferences": saved.model_dump(mode="json"),
        "maidenhead": maidenhead,
    }


def build_sites_router() -> APIRouter:
    """Create the FastAPI APIRouter for site management, regions, geocoding, pins, and exports."""
    sub_router = APIRouter()
    sub_router.add_api_route("/api/regions", get_regions_endpoint, methods=["GET"])
    sub_router.add_api_route("/api/counties", get_counties_endpoint, methods=["GET"])
    sub_router.add_api_route("/api/map/layers", get_map_layers_endpoint, methods=["GET"])
    sub_router.add_api_route("/api/map/minimap", get_map_minimap_endpoint, methods=["GET"])
    sub_router.add_api_route("/api/map/topo-grid", get_map_topo_grid_endpoint, methods=["GET"])
    sub_router.add_api_route("/api/counties/switch", switch_county_endpoint, methods=["POST"])
    sub_router.add_api_route("/api/regions/switch", switch_region_endpoint, methods=["POST"])
    sub_router.add_api_route("/api/sites", list_sites_endpoint, methods=["GET"])
    sub_router.add_api_route("/api/sites/status", update_site_status_endpoint, methods=["POST"])
    sub_router.add_api_route(
        "/api/sites/propose", propose_community_site_endpoint, methods=["POST"]
    )
    sub_router.add_api_route("/api/sites/custom", create_custom_site_endpoint, methods=["POST"])
    sub_router.add_api_route("/api/geocode", geocode_location_endpoint, methods=["POST"])
    sub_router.add_api_route(
        "/api/pins/sample-elevation", sample_elevation_endpoint, methods=["POST"]
    )
    sub_router.add_api_route("/api/pins/promote", promote_pin_endpoint, methods=["POST"])
    sub_router.add_api_route(
        "/api/export/snapshot", export_club_snapshot_endpoint, methods=["GET"]
    )
    sub_router.add_api_route(
        "/api/import/snapshot", import_club_snapshot_endpoint, methods=["POST"]
    )
    sub_router.add_api_route(
        "/api/pitch-sheet/{site_id}",
        get_landowner_pitch_sheet_endpoint,
        methods=["GET"],
        response_class=HTMLResponse,
    )
    sub_router.add_api_route(
        "/api/reports/landowner/{site_id}", get_landowner_report_endpoint, methods=["GET"]
    )
    sub_router.add_api_route(
        "/api/reports/landowner", post_landowner_report_endpoint, methods=["POST"]
    )
    sub_router.add_api_route(
        "/api/export/html",
        export_portable_html_endpoint,
        methods=["GET"],
        response_class=HTMLResponse,
    )
    sub_router.add_api_route("/api/export/gpx", export_gpx_file_endpoint, methods=["GET"])
    sub_router.add_api_route("/api/export/kml", export_kml_file_endpoint, methods=["GET"])
    sub_router.add_api_route(
        "/api/export/geojson", export_geojson_file_endpoint, methods=["GET"]
    )
    sub_router.add_api_route(
        "/api/v1/archetypes", get_community_archetypes_endpoint, methods=["GET"]
    )
    sub_router.add_api_route(
        "/api/v1/archetypes/{site_id}/evaluate",
        evaluate_site_archetype_endpoint,
        methods=["GET"],
    )
    return sub_router
