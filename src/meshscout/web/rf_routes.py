"""FastAPI sub-router for RF link budget, viewsheds, home-check, routing, solar, and provisioning."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import time
from typing import Annotated, Any, Dict, List, Optional, Sequence, Tuple

from fastapi import APIRouter, Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from meshscout import reporting
from meshscout.adapters.pins import AdHocPin, pin_to_site_candidate
from meshscout.commands import _build_offline_elevation_adapter, load_regional_fixtures
from meshscout.core.composite_viewshed import compute_composite_viewshed
from meshscout.core.contracts import (
    Coordinate,
    ElevationPoint,
    ElevationProfile,
    RadioConfig,
    RegionalBounds,
    Result,
    SiteCandidate,
    SiteRadioProfile,
    SiteType,
)
from meshscout.core.corridor import evaluate_multihop_corridor
from meshscout.core.fresnel import analyze_fresnel_clearance, haversine_distance_km
from meshscout.core.itm import evaluate_point_to_point_link
from meshscout.core.optimizer import (
    estimate_site_deployment_cost,
    find_optimal_mesh_route,
    solve_minimum_set_cover,
)
from meshscout.core.presets import (
    CLIENT_ENVIRONMENT_PROFILES,
    HARDWARE_PRESETS,
    build_radio_config,
    get_site_noise_penalty_db,
    list_all_presets,
    resolve_site_radio_profile,
)
from meshscout.core.provisioning import ProvisioningTarget, generate_site_provisioning
from meshscout.core.registry import (
    DeploymentStatus,
    LivingMeshRegistry,
    RegisteredNode,
    WorkspacePreferences,
    evaluate_home_node_reach,
)
from meshscout.core.scorer import rank_candidate_sites
import meshscout.core.solar as _solar_module
from meshscout.core.solar import BatteryChemistry, SolarSetup
from meshscout.core.traffic import (
    advise_node_role,
    compute_antenna_isolation_db,
    compute_lora_airtime_ms,
    forecast_channel_utilization,
    recommend_summit_backhaul,
)
from meshscout.core.viewshed import (
    VALID_DIRECTIONS,
    ViewshedResult,
    _synthetic_vermont_elevation_fn,
    compute_radial_viewshed_polygon,
    compute_viewshed,
    generate_target_grid,
)
from meshscout.web.route_helpers import (
    _node_to_site_candidate,
    build_stage_timing_payload,
    query_tower_candidate,
)
from meshscout.web.sites_routes import (
    EndpointSiteSpec,
    _get_thread_local_tower_registry,
    _lookup_site_candidate,
    _resolve_endpoint_site,
    _resolve_site_from_app,
    _verify_request_auth,
)

try:
    from meshscout.core.solar import simulate_winter_solar_survival
except ImportError:
    from meshscout.core.solar import (
        simulate_winter_battery_survival as simulate_winter_solar_survival,
    )

if not hasattr(_solar_module, "simulate_winter_solar_survival"):
    setattr(_solar_module, "simulate_winter_solar_survival", simulate_winter_solar_survival)

_VIEWSHED_SEMAPHORE: Optional[asyncio.Semaphore] = None


def _get_viewshed_semaphore() -> asyncio.Semaphore:
    """Return the shared concurrency-limiting semaphore for radial and composite viewsheds."""
    global _VIEWSHED_SEMAPHORE
    if _VIEWSHED_SEMAPHORE is None:
        _VIEWSHED_SEMAPHORE = asyncio.Semaphore(2)
    return _VIEWSHED_SEMAPHORE


@dataclass(frozen=True)
class LinkItmOutcome:
    """Evaluated ITM link result with resolved asymmetric radio metadata."""

    itm_res: Result[Any]
    source_preset: Optional[str]
    target_preset: Optional[str]
    client_preset: Optional[str]
    client_env: Optional[str]
    active_radio: RadioConfig


class LinkEvaluationRequest(BaseModel):
    """Request payload for `POST /api/link`."""

    source_site_id: Optional[str] = None
    target_site_id: Optional[str] = None
    site_id: Optional[str] = None
    source_lat: Optional[float] = None
    source_lon: Optional[float] = None
    source_elev_m: Optional[float] = None
    source_mast_m: Optional[float] = None
    target_lat: Optional[float] = None
    target_lon: Optional[float] = None
    target_elev_m: Optional[float] = None
    target_mast_m: Optional[float] = None
    hardware_preset: Optional[str] = None
    protocol_profile: Optional[str] = None
    season_profile: Optional[str] = None
    home_lat: Optional[float] = None
    home_lon: Optional[float] = None
    home_elev_m: Optional[float] = None
    evaluation_mode: Optional[str] = None
    source_preset: Optional[str] = None
    target_preset: Optional[str] = None
    client_preset: Optional[str] = None
    client_env: Optional[str] = None


EvaluateLinkRequest = LinkEvaluationRequest


class HomeCheckRequest(BaseModel):
    """Request payload for `POST /api/home-check`."""

    home_lat: Optional[float] = None
    home_lon: Optional[float] = None
    home_elev_m: Optional[float] = None
    home_height_agl_m: Optional[float] = None
    hardware_preset: Optional[str] = None
    protocol_profile: Optional[str] = None
    season_profile: Optional[str] = None
    persist_height: bool = True
    client_preset: Optional[str] = None
    client_env: Optional[str] = None
    direction: Optional[str] = None


class OptimizeBackboneRequest(BaseModel):
    """Request payload for `POST /api/optimize`."""

    region: Optional[str] = None
    min_coverage: float = 0.90
    max_repeaters: int = 5
    hardware_preset: Optional[str] = None
    protocol_profile: Optional[str] = None
    season_profile: Optional[str] = None


class SolarAutonomyRequest(BaseModel):
    """Request payload for `POST /api/solar/simulate`."""

    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    elevation_m: float = Field(default=100.0)
    battery_chemistry: str = Field(default="lifepo4")
    panel_watts: float = Field(default=10.0, ge=1.0, le=500.0)
    battery_capacity_wh: float = Field(default=50.0, ge=5.0, le=5000.0)
    daily_consumption_wh: float = Field(default=19.2, ge=0.5, le=500.0)
    panel_tilt_deg: float = Field(default=60.0, ge=0.0, le=90.0)
    consecutive_cloudy_days: int = Field(default=5, ge=1, le=30)
    simulation_days: int = Field(default=30, ge=7, le=90)
    site_id: Optional[str] = None
    radio_power_mw: Optional[float] = None


SolarSimulateRequest = SolarAutonomyRequest


class SolarSiteQuery(BaseModel):
    """Query parameters for `GET /api/solar/site/{site_id}`."""

    panel_watts: float = Field(default=10.0, ge=1.0, le=500.0)
    battery_capacity_wh: float = Field(default=50.0, ge=5.0, le=5000.0)
    daily_consumption_wh: float = Field(default=19.2, ge=0.5, le=500.0)
    panel_tilt_deg: float = Field(default=60.0, ge=0.0, le=90.0)
    consecutive_cloudy_days: int = Field(default=5, ge=1, le=30)
    simulation_days: int = Field(default=30, ge=7, le=90)


class ViewshedRequest(BaseModel):
    """Request payload for `POST /api/viewshed`."""

    site_id: Optional[str] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    elev_m: Optional[float] = None
    mast_m: Optional[float] = 15.0
    hardware_preset: Optional[str] = None
    protocol_profile: Optional[str] = None
    season_profile: Optional[str] = None
    num_radials: int = Field(default=72, ge=8, le=720)
    max_range_km: float = Field(default=60.0, ge=1.0, le=150.0)
    client_preset: Optional[str] = None
    client_env: Optional[str] = None
    direction: str = "downlink"


class CompositeViewshedRequest(BaseModel):
    """Request payload for `POST /api/viewshed/composite`."""

    site_ids: List[str] = Field(default_factory=list, max_length=50)
    ad_hoc_pins: List[AdHocPin] = Field(default_factory=list, max_length=50)
    include_active_nodes: bool = Field(default=False)
    max_range_km: float = Field(default=60.0, ge=5.0, le=150.0)
    num_radials: int = Field(default=72, ge=16, le=360)
    client_preset: Optional[str] = None
    client_env: Optional[str] = None
    direction: str = "downlink"
    site_presets: Optional[Dict[str, str]] = None
    protocol_profile: Optional[str] = None
    season_profile: Optional[str] = None


class MeshRouteRequest(BaseModel):
    """Request payload for `POST /api/mesh/route`."""

    origin_site_id: str
    destination_site_id: str
    max_hops: int = Field(default=3, ge=1, le=7)
    min_link_margin_db: float = 3.0
    hardware_preset: Optional[str] = None
    protocol_profile: Optional[str] = None
    season_profile: Optional[str] = None
    origin_client_preset: Optional[str] = None
    destination_client_preset: Optional[str] = None
    client_env: Optional[str] = None
    site_presets: Optional[Dict[str, str]] = None


class AdvisorRoleAirtimeRequest(BaseModel):
    """Request payload for `POST /api/advisor/role-airtime`."""

    site_id: Optional[str] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    elevation_m: Optional[float] = None
    mast_height_m: Optional[float] = None
    exposed_population: Optional[int] = None
    overlapping_router_count: int = 0
    protocol_family: str = "Meshtastic"


class AdvisorBackhaulRequest(BaseModel):
    """Request payload for `POST /api/advisor/backhaul`."""

    source_site_id: str
    target_site_id: str
    channel_utilization_pct: float = 10.0


class CorridorEvaluationRequest(BaseModel):
    """Request payload for `POST /api/backhaul/corridor`."""

    site_ids: List[str] = Field(default_factory=list)
    custom_sites: List[SiteCandidate] = Field(default_factory=list)
    frequency_mhz: float = Field(default=915.0, ge=100.0, le=6000.0)
    tx_power_dbm: float = Field(default=20.0, ge=0.0, le=35.0)
    site_presets: Optional[Dict[str, str]] = None
    protocol_profile: Optional[str] = None
    season_profile: Optional[str] = None
    asymmetric: bool = False


class ProvisionSiteRequest(BaseModel):
    """Request payload for `POST /api/provision/{site_id}`."""

    psk: Optional[str] = None
    channel_name: str = "MeshScout"
    target: str = "meshtastic"


def get_presets_endpoint() -> Dict[str, Any]:
    """Return all hardware, protocol, seasonal, and client environment RF presets."""
    return {"ok": True, **list_all_presets()}


def _parse_battery_chemistry(raw: str) -> BatteryChemistry:
    """Resolve user-supplied battery chemistry string into `BatteryChemistry`."""
    chem_raw = raw.strip().lower().replace("-", "_").replace(" ", "_")
    try:
        return BatteryChemistry(chem_raw)
    except ValueError as exc:
        if chem_raw in ("lead_acid", "lead_acid_agm"):
            return BatteryChemistry.LEAD_ACID_AGM
        if chem_raw == "sodium":
            return BatteryChemistry.SODIUM_ION
        raise HTTPException(
            status_code=400, detail=f"Unsupported battery chemistry '{raw}'"
        ) from exc


def simulate_solar_endpoint(req: SolarAutonomyRequest) -> Dict[str, Any]:
    """Simulate winter solar autonomy and battery charge-lockout survival."""
    chemistry = _parse_battery_chemistry(req.battery_chemistry)
    radio_mw = (
        req.radio_power_mw
        if req.radio_power_mw is not None
        else (req.daily_consumption_wh * 1000.0) / 24.0
    )
    setup = SolarSetup(
        panel_watts=req.panel_watts,
        battery_chemistry=chemistry,
        battery_capacity_wh=req.battery_capacity_wh,
        radio_power_mw=radio_mw,
        panel_tilt_deg=req.panel_tilt_deg,
    )
    res = simulate_winter_solar_survival(
        coord=Coordinate(lat=req.lat, lon=req.lon, elevation_m=req.elevation_m),
        setup=setup,
        consecutive_cloudy_days=req.consecutive_cloudy_days,
        simulation_days=req.simulation_days,
    )
    if not res.ok or res.value is None:
        detail = res.error.message if res.error else "Solar simulation failed"
        raise HTTPException(status_code=400, detail=detail)
    return {"ok": True, "report": res.value.model_dump(mode="json")}


def _run_site_chemistry_sim(
    coord: Coordinate,
    chemistry: BatteryChemistry,
    query: SolarSiteQuery,
    label: str,
) -> Dict[str, Any]:
    """Run winter solar autonomy simulation for a single chemistry on a target site."""
    setup = SolarSetup(
        panel_watts=query.panel_watts,
        battery_chemistry=chemistry,
        battery_capacity_wh=query.battery_capacity_wh,
        radio_power_mw=(query.daily_consumption_wh * 1000.0) / 24.0,
        panel_tilt_deg=query.panel_tilt_deg,
    )
    report = simulate_winter_solar_survival(
        coord=coord,
        setup=setup,
        consecutive_cloudy_days=query.consecutive_cloudy_days,
        simulation_days=query.simulation_days,
    )
    if not report.ok or report.value is None:
        detail = report.error.message if report.error else f"{label} simulation failed"
        raise HTTPException(status_code=400, detail=detail)
    return report.value.model_dump(mode="json")


def get_solar_site_endpoint(
    request: Request,
    site_id: str,
    query: Annotated[SolarSiteQuery, Query()],
) -> Dict[str, Any]:
    """Compare LiFePO4 and LTO winter solar autonomy side-by-side for `site_id`."""
    site = _resolve_site_from_app(request.app, site_id)
    if site is None:
        raise HTTPException(status_code=404, detail=f"Site '{site_id}' not found.")
    return {
        "ok": True,
        "site_id": site.site_id,
        "site_name": site.name,
        "lifepo4": _run_site_chemistry_sim(
            site.location, BatteryChemistry.LIFEPO4, query, "LiFePO4"
        ),
        "lto": _run_site_chemistry_sim(site.location, BatteryChemistry.LTO, query, "LTO"),
    }


def _build_validated_radio(
    hw_id: str,
    proto_id: str,
    season_id: str,
    fallback_msg: str = "Invalid radio preset",
) -> RadioConfig:
    """Build a validated `RadioConfig` or raise HTTP 400."""
    res = build_radio_config(hardware_id=hw_id, protocol_id=proto_id, season_id=season_id)
    if not res.ok or res.value is None:
        raise HTTPException(
            status_code=400, detail=res.error.message if res.error else fallback_msg
        )
    return res.value


def _resolve_client_env_params(
    raw_env: Optional[str],
    default_when_none: Optional[str] = None,
    fallback_agl: float = 2.0,
) -> Tuple[Optional[str], float, float]:
    """Resolve `(env_key, clutter_loss_db, default_agl_m)` from an optional client_env name."""
    effective = raw_env if raw_env is not None else default_when_none
    if effective is None:
        return None, 0.0, fallback_agl
    env_key = effective.strip().upper()
    if env_key not in CLIENT_ENVIRONMENT_PROFILES:
        avail = sorted(CLIENT_ENVIRONMENT_PROFILES.keys())
        raise HTTPException(
            status_code=400,
            detail=f"Unknown client_env '{raw_env}'. Available: {avail}",
        )
    prof = CLIENT_ENVIRONMENT_PROFILES[env_key]
    return env_key, prof.clutter_loss_db, prof.default_agl_m


def _build_site_profile_map(
    candidates: Sequence[SiteCandidate],
    site_presets: Optional[Dict[str, str]],
    nodes_by_id: Dict[str, RegisteredNode],
    defaults: Tuple[str, str, str],
) -> Dict[str, SiteRadioProfile]:
    """Validate optional per-site hardware overrides and build `SiteRadioProfile` mappings."""
    default_hw, proto_id, season_id = defaults
    presets_exact: Dict[str, str] = {}
    presets_upper: Dict[str, str] = {}
    for raw_sid, raw_hw in (site_presets or {}).items():
        sid_k = raw_sid.strip()
        hw_v = (raw_hw or "").strip().upper()
        _build_validated_radio(
            hw_v, proto_id, season_id, f"Invalid site preset '{raw_hw}' for '{raw_sid}'"
        )
        presets_exact[sid_k] = hw_v
        presets_upper[sid_k.upper()] = hw_v

    nodes_upper = {nid.upper(): n for nid, n in nodes_by_id.items()}
    profiles: Dict[str, SiteRadioProfile] = {}
    for cand in candidates:
        reg_node = nodes_by_id.get(cand.site_id) or nodes_upper.get(cand.site_id.upper())
        cand_hw = (
            presets_exact.get(cand.site_id)
            or presets_upper.get(cand.site_id.upper())
            or (reg_node.hardware_preset if reg_node and reg_node.hardware_preset else None)
            or default_hw
        )
        prof_res = resolve_site_radio_profile(
            site_type=cand.site_type,
            hardware_id=cand_hw.strip().upper(),
            protocol_id=proto_id,
            season_id=season_id,
        )
        if not prof_res.ok or prof_res.value is None:
            detail = (
                prof_res.error.message
                if prof_res.error
                else f"Invalid site radio profile for '{cand.site_id}'"
            )
            raise HTTPException(status_code=400, detail=detail)
        profiles[cand.site_id] = prof_res.value
    return profiles


def _sample_pair_elevation_profile(
    source: SiteCandidate,
    target: SiteCandidate,
    bounds_name: str,
    fail_status: int = 400,
) -> ElevationProfile:
    """Sample a 25-point offline elevation profile between two `SiteCandidate` endpoints."""
    bounds = RegionalBounds(
        name=bounds_name,
        min_lat=max(-90.0, min(source.location.lat, target.location.lat) - 0.05),
        max_lat=min(90.0, max(source.location.lat, target.location.lat) + 0.05),
        min_lon=max(-180.0, min(source.location.lon, target.location.lon) - 0.05),
        max_lon=min(180.0, max(source.location.lon, target.location.lon) + 0.05),
    )
    adapter = _build_offline_elevation_adapter(bounds=bounds)
    prof_res = adapter.get_elevation_profile(source=source, target=target, num_samples=25)
    if not prof_res.ok or prof_res.value is None:
        detail = prof_res.error.message if prof_res.error else "Elevation profile failed"
        raise HTTPException(status_code=fail_status, detail=detail)
    return prof_res.value


def _resolve_link_eval_mode(req: LinkEvaluationRequest) -> Optional[str]:
    """Determine symmetric (`None`), `'client'`, or `'backhaul'` mode for `POST /api/link`."""
    raw_mode: Optional[str] = None
    if req.evaluation_mode is not None:
        mode_clean = req.evaluation_mode.strip().lower()
        if mode_clean not in ("client", "backhaul"):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Invalid evaluation_mode '{req.evaluation_mode}'. "
                    "Expected 'client' or 'backhaul'."
                ),
            )
        raw_mode = mode_clean
    if raw_mode == "client" or (
        raw_mode is None and (req.client_preset is not None or req.client_env is not None)
    ):
        return "client"
    if raw_mode == "backhaul" or (
        raw_mode is None and (req.source_preset is not None or req.target_preset is not None)
    ):
        return "backhaul"
    return None


def _resolve_link_endpoints(
    req: LinkEvaluationRequest,
    prefs: WorkspacePreferences,
    nodes_by_id: Dict[str, RegisteredNode],
    fixture_lookup: Dict[str, SiteCandidate],
) -> Tuple[SiteCandidate, SiteCandidate]:
    """Resolve source and target `SiteCandidate` objects for `POST /api/link`."""
    src_lat, src_lon, src_elev = req.source_lat, req.source_lon, req.source_elev_m
    eff_prefs = prefs
    if req.home_lat is not None and req.home_lon is not None:
        home_elev = (
            float(req.home_elev_m)
            if req.home_elev_m is not None
            else _synthetic_vermont_elevation_fn(float(req.home_lat), float(req.home_lon))
        )
        eff_prefs = prefs.model_copy(
            update={
                "home_lat": float(req.home_lat),
                "home_lon": float(req.home_lon),
                "home_elev_m": home_elev,
            }
        )
        if src_lat is None and (
            req.source_site_id is None or req.source_site_id.strip().upper() == "HOME-NODE"
        ):
            src_lat, src_lon, src_elev = float(req.home_lat), float(req.home_lon), home_elev

    source = _resolve_endpoint_site(
        EndpointSiteSpec(req.source_site_id, src_lat, src_lon, src_elev, req.source_mast_m, True),
        eff_prefs,
        nodes_by_id,
        fixture_lookup,
    )
    target = _resolve_endpoint_site(
        EndpointSiteSpec(
            req.target_site_id or req.site_id,
            req.target_lat,
            req.target_lon,
            req.target_elev_m,
            req.target_mast_m,
            False,
        ),
        eff_prefs,
        nodes_by_id,
        fixture_lookup,
    )
    return source, target


def _resolve_site_hw_id(
    explicit_preset: Optional[str],
    site: SiteCandidate,
    nodes_by_id: Dict[str, RegisteredNode],
    fallback_hw: str,
) -> str:
    """Resolve explicit, node-persisted, or workspace default hardware preset ID."""
    if explicit_preset is not None:
        return explicit_preset.strip().upper()
    reg_node = nodes_by_id.get(site.site_id)
    if reg_node is not None and reg_node.hardware_preset:
        cand_hw = reg_node.hardware_preset.strip().upper()
        if cand_hw in HARDWARE_PRESETS:
            return cand_hw
    return fallback_hw


def _build_reversed_profile(profile: ElevationProfile) -> ElevationProfile:
    """Reverse an elevation profile so client-mode ITM evaluates tower -> client."""
    total_dist_m = profile.distance_km * 1000.0
    rev_pts = [
        ElevationPoint(
            distance_m=max(0.0, total_dist_m - pt.distance_m),
            elevation_m=pt.elevation_m,
            coordinate=pt.coordinate,
        )
        for pt in reversed(profile.points)
    ]
    return ElevationProfile(
        source_site=profile.target_site,
        target_site=profile.source_site,
        distance_km=profile.distance_km,
        points=rev_pts,
    )


def _evaluate_client_mode_itm(
    req: LinkEvaluationRequest,
    profile: ElevationProfile,
    nodes_by_id: Dict[str, RegisteredNode],
    defaults: Tuple[str, str, str],
) -> LinkItmOutcome:
    """Evaluate asymmetric tower-to-client ITM link budget."""
    hw_id, proto_id, season_id = defaults
    client_hw_id = (
        req.client_preset or req.source_preset or req.hardware_preset or hw_id
    ).strip().upper()
    client_radio = _build_validated_radio(
        client_hw_id, proto_id, season_id, "Invalid client radio preset"
    )
    env_key, env_loss_db, _ = _resolve_client_env_params(req.client_env, "OUTDOOR_CLEAR")
    tower_hw_id = _resolve_site_hw_id(req.target_preset, profile.target_site, nodes_by_id, hw_id)
    tower_res = resolve_site_radio_profile(
        site_type=profile.target_site.site_type,
        hardware_id=tower_hw_id,
        protocol_id=proto_id,
        season_id=season_id,
    )
    if not tower_res.ok or tower_res.value is None:
        detail = tower_res.error.message if tower_res.error else "Invalid target radio preset"
        raise HTTPException(status_code=400, detail=detail)
    tower_prof = tower_res.value
    itm_res = evaluate_point_to_point_link(
        profile=_build_reversed_profile(profile),
        radio=tower_prof.radio,
        target_radio=client_radio,
        source_noise_penalty_db=tower_prof.noise_penalty_db,
        target_noise_penalty_db=0.0,
        client_env_loss_db=env_loss_db,
    )
    if itm_res.ok and itm_res.value is not None:
        itm_res = Result.success(
            itm_res.value.model_copy(
                update={
                    "source_id": profile.source_site.site_id,
                    "target_id": profile.target_site.site_id,
                }
            )
        )
    return LinkItmOutcome(
        itm_res, client_hw_id, tower_prof.hardware_preset, client_hw_id, env_key, client_radio
    )


def _evaluate_backhaul_mode_itm(
    req: LinkEvaluationRequest,
    profile: ElevationProfile,
    nodes_by_id: Dict[str, RegisteredNode],
    defaults: Tuple[str, str, str],
) -> LinkItmOutcome:
    """Evaluate site-to-site backhaul ITM link budget with per-site noise penalties."""
    hw_id, proto_id, season_id = defaults
    src_hw = _resolve_site_hw_id(req.source_preset, profile.source_site, nodes_by_id, hw_id)
    src_res = resolve_site_radio_profile(
        site_type=profile.source_site.site_type,
        hardware_id=src_hw,
        protocol_id=proto_id,
        season_id=season_id,
    )
    if not src_res.ok or src_res.value is None:
        detail = src_res.error.message if src_res.error else "Invalid source radio preset"
        raise HTTPException(status_code=400, detail=detail)
    tgt_hw = _resolve_site_hw_id(req.target_preset, profile.target_site, nodes_by_id, hw_id)
    tgt_res = resolve_site_radio_profile(
        site_type=profile.target_site.site_type,
        hardware_id=tgt_hw,
        protocol_id=proto_id,
        season_id=season_id,
    )
    if not tgt_res.ok or tgt_res.value is None:
        detail = tgt_res.error.message if tgt_res.error else "Invalid target radio preset"
        raise HTTPException(status_code=400, detail=detail)

    src_prof, tgt_prof = src_res.value, tgt_res.value
    itm_res = evaluate_point_to_point_link(
        profile=profile,
        radio=src_prof.radio,
        target_radio=tgt_prof.radio,
        source_noise_penalty_db=src_prof.noise_penalty_db,
        target_noise_penalty_db=tgt_prof.noise_penalty_db,
        client_env_loss_db=0.0,
    )
    return LinkItmOutcome(
        itm_res, src_prof.hardware_preset, tgt_prof.hardware_preset, None, None, src_prof.radio
    )


def _format_fresnel_points(fresnel: Any) -> List[Dict[str, Any]]:
    """Serialize point-by-point Fresnel clearance metrics for elevation profile charts."""
    points: List[Dict[str, Any]] = []
    for pt in fresnel.point_analyses:
        f60_offset = 0.60 * pt.first_fresnel_radius_m
        points.append(
            {
                "distance_km": round(pt.distance_m / 1000.0, 4),
                "distance_m": round(pt.distance_m, 2),
                "terrain_elev_m": round(pt.terrain_elevation_m, 2),
                "earth_bulge_m": round(pt.earth_bulge_m, 2),
                "effective_terrain_m": round(pt.effective_terrain_height_m, 2),
                "los_height_m": round(pt.los_height_m, 2),
                "fresnel_radius_m": round(pt.first_fresnel_radius_m, 2),
                "fresnel_60pct_lower_m": round(pt.los_height_m - f60_offset, 2),
                "fresnel_60pct_upper_m": round(pt.los_height_m + f60_offset, 2),
                "clearance_m": round(pt.clearance_m, 2),
                "clearance_ratio": round(pt.clearance_ratio, 4),
                "knife_edge_nu": round(pt.knife_edge_nu, 4),
            }
        )
    return points


def _format_fresnel_summary(fresnel: Any) -> Dict[str, Any]:
    """Serialize summary Fresnel clearance metrics for `POST /api/link`."""
    return {
        "source_id": fresnel.source_id,
        "target_id": fresnel.target_id,
        "total_distance_m": round(fresnel.total_distance_m, 2),
        "frequency_mhz": fresnel.frequency_mhz,
        "k_factor": round(fresnel.k_factor, 4),
        "has_line_of_sight": fresnel.has_line_of_sight,
        "fresnel_60pct_clear": fresnel.fresnel_60pct_clear,
        "min_clearance_m": round(fresnel.min_clearance_m, 3),
        "min_clearance_ratio": round(fresnel.min_clearance_ratio, 4),
        "max_knife_edge_nu": round(fresnel.max_knife_edge_nu, 4),
    }


def evaluate_link_endpoint(request: Request, req: LinkEvaluationRequest) -> Dict[str, Any]:
    """Evaluate point-to-point Fresnel clearance and ITM link budget."""
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    prefs = registry.get_preferences()
    nodes_by_id = {n.site_id: n for n in registry.list_nodes()}

    effective_mode = _resolve_link_eval_mode(req)
    hw_id = (req.hardware_preset or prefs.hardware_preset).strip().upper()
    proto_id = (req.protocol_profile or prefs.protocol_profile).strip().upper()
    season_id = (req.season_profile or prefs.season_profile).strip().upper()
    radio = _build_validated_radio(hw_id, proto_id, season_id)

    source_site, target_site = _resolve_link_endpoints(req, prefs, nodes_by_id, fixture_lookup)
    profile = _sample_pair_elevation_profile(source_site, target_site, "Link_Transect_Bounds")
    fresnel_res = analyze_fresnel_clearance(profile=profile, frequency_mhz=radio.frequency_mhz)
    if not fresnel_res.ok or fresnel_res.value is None:
        detail = fresnel_res.error.message if fresnel_res.error else "Fresnel analysis failed"
        raise HTTPException(status_code=400, detail=detail)

    defaults = (hw_id, proto_id, season_id)
    if effective_mode is None:
        itm_res = evaluate_point_to_point_link(profile=profile, radio=radio)
        outcome = LinkItmOutcome(itm_res, None, None, None, None, radio)
    elif effective_mode == "client":
        outcome = _evaluate_client_mode_itm(req, profile, nodes_by_id, defaults)
    else:
        outcome = _evaluate_backhaul_mode_itm(req, profile, nodes_by_id, defaults)

    if not outcome.itm_res.ok or outcome.itm_res.value is None:
        detail = outcome.itm_res.error.message if outcome.itm_res.error else "ITM evaluation failed"
        raise HTTPException(status_code=400, detail=detail)

    fresnel = fresnel_res.value
    return {
        "ok": True,
        "source": source_site.model_dump(mode="json"),
        "target": target_site.model_dump(mode="json"),
        "hardware_preset": hw_id,
        "protocol_profile": proto_id,
        "season_profile": season_id,
        "evaluation_mode": effective_mode,
        "source_preset": outcome.source_preset,
        "target_preset": outcome.target_preset,
        "client_preset": outcome.client_preset,
        "client_env": outcome.client_env,
        "radio_config": outcome.active_radio.model_dump(mode="json"),
        "link_budget": outcome.itm_res.value.model_dump(mode="json"),
        "fresnel_analysis": _format_fresnel_summary(fresnel),
        "profile_points": _format_fresnel_points(fresnel),
    }


async def _run_radial_viewshed(
    req_obj: ViewshedRequest,
    origin_site: SiteCandidate,
    radio: RadioConfig,
    defaults: Tuple[str, str, str],
) -> Result[Any]:
    """Execute single-site radial viewshed computation in a worker thread."""
    hw_id, proto_id, season_id = defaults
    direction = req_obj.direction.strip().lower()
    radials = min(max(req_obj.num_radials, 8), 720)
    max_range = min(max(req_obj.max_range_km, 1.0), 150.0)
    is_asymmetric = (
        req_obj.client_preset is not None
        or req_obj.client_env is not None
        or direction != "downlink"
    )
    if not is_asymmetric:
        return await asyncio.to_thread(
            compute_radial_viewshed_polygon,
            origin=origin_site,
            num_radials=radials,
            max_range_km=max_range,
            radio=radio,
            elevation_fn=_synthetic_vermont_elevation_fn,
        )
    client_hw = (req_obj.client_preset or hw_id).strip().upper()
    client_radio = _build_validated_radio(
        client_hw, proto_id, season_id, "Invalid client radio preset"
    )
    _, env_loss_db, rx_height_m = _resolve_client_env_params(req_obj.client_env)
    return await asyncio.to_thread(
        compute_radial_viewshed_polygon,
        origin=origin_site,
        num_radials=radials,
        max_range_km=max_range,
        radio=radio,
        elevation_fn=_synthetic_vermont_elevation_fn,
        client_radio=client_radio,
        client_rx_height_m=rx_height_m,
        client_env_loss_db=env_loss_db,
        site_noise_penalty_db=get_site_noise_penalty_db(origin_site.site_type),
        direction=direction,
    )


async def post_viewshed_radial_polygon_endpoint(
    request: Request,
    req: Optional[ViewshedRequest] = Body(default=None),
) -> Dict[str, Any]:
    """Compute a radial RF viewshed coverage polygon for a single repeater or coordinate."""
    async with _get_viewshed_semaphore():
        registry: LivingMeshRegistry = request.app.state.registry
        fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
        prefs = registry.get_preferences()
        nodes_by_id = {n.site_id: n for n in registry.list_nodes()}
        req_obj = req or ViewshedRequest()

        direction = req_obj.direction.strip().lower()
        if direction not in VALID_DIRECTIONS:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Invalid viewshed direction '{req_obj.direction}'. "
                    f"Expected one of {VALID_DIRECTIONS}."
                ),
            )

        hw_id = (req_obj.hardware_preset or prefs.hardware_preset).strip().upper()
        proto_id = (req_obj.protocol_profile or prefs.protocol_profile).strip().upper()
        season_id = (req_obj.season_profile or prefs.season_profile).strip().upper()
        radio = _build_validated_radio(hw_id, proto_id, season_id)

        origin_site = _resolve_endpoint_site(
            EndpointSiteSpec(
                req_obj.site_id, req_obj.lat, req_obj.lon, req_obj.elev_m, req_obj.mast_m, True
            ),
            prefs,
            nodes_by_id,
            fixture_lookup,
        )
        res = await _run_radial_viewshed(req_obj, origin_site, radio, (hw_id, proto_id, season_id))
        if not res.ok or res.value is None:
            status_code = 400 if (res.error and res.error.code == "INVALID_DIRECTION") else 500
            detail = res.error.message if res.error else "Radial viewshed calculation failed"
            raise HTTPException(status_code=status_code, detail=detail)
        return {"ok": True, "viewshed": res.value.model_dump(mode="json")}


def _collect_composite_candidates(
    request: Request,
    req_obj: CompositeViewshedRequest,
    all_nodes: Sequence[RegisteredNode],
) -> List[SiteCandidate]:
    """Assemble deduplicated active nodes, requested site IDs, and ad-hoc pins."""
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    combined: List[SiteCandidate] = []
    seen_ids: set[str] = set()

    if req_obj.include_active_nodes:
        for node in all_nodes:
            if node.status == DeploymentStatus.ACTIVE_ON_AIR and node.site_id not in seen_ids:
                seen_ids.add(node.site_id)
                combined.append(_node_to_site_candidate(node, fixture_lookup))

    for sid in req_obj.site_ids:
        cand = _lookup_site_candidate(sid, fixture_lookup, registry, request.app)
        if cand is not None and cand.site_id not in seen_ids:
            seen_ids.add(cand.site_id)
            combined.append(cand)

    for pin in req_obj.ad_hoc_pins:
        cand = pin_to_site_candidate(pin)
        if cand.site_id not in seen_ids:
            seen_ids.add(cand.site_id)
            combined.append(cand)
    return combined


async def _execute_composite_viewshed(
    req_obj: CompositeViewshedRequest,
    origins: List[SiteCandidate],
    prefs: WorkspacePreferences,
    nodes_by_id: Dict[str, RegisteredNode],
) -> Result[Any]:
    """Dispatch symmetric or asymmetric multi-site composite viewshed evaluation."""
    direction = (req_obj.direction or "downlink").strip().lower()
    radials = min(max(req_obj.num_radials, 8), 720)
    max_range = min(max(req_obj.max_range_km, 1.0), 150.0)
    use_asym = (
        direction != "downlink"
        or bool(req_obj.client_preset)
        or bool(req_obj.client_env)
        or req_obj.site_presets is not None
    )
    has_overrides = req_obj.protocol_profile is not None or req_obj.season_profile is not None
    if not use_asym and not has_overrides:
        return await asyncio.to_thread(
            compute_composite_viewshed,
            origins=origins,
            max_range_km=max_range,
            num_radials=radials,
        )

    hw_id = prefs.hardware_preset.strip().upper()
    proto_id = (req_obj.protocol_profile or prefs.protocol_profile).strip().upper()
    season_id = (req_obj.season_profile or prefs.season_profile).strip().upper()
    base_radio = _build_validated_radio(
        hw_id, proto_id, season_id, "Invalid radio preset or profile"
    )
    if not use_asym:
        return await asyncio.to_thread(
            compute_composite_viewshed,
            origins=origins,
            max_range_km=max_range,
            num_radials=radials,
            radio_config=base_radio,
        )

    client_hw = (req_obj.client_preset or hw_id).strip().upper()
    client_radio = _build_validated_radio(
        client_hw, proto_id, season_id, "Invalid client radio preset"
    )
    _, env_loss_db, rx_height_m = _resolve_client_env_params(req_obj.client_env)
    site_profiles = _build_site_profile_map(
        origins, req_obj.site_presets, nodes_by_id, (hw_id, proto_id, season_id)
    )
    return await asyncio.to_thread(
        compute_composite_viewshed,
        origins=origins,
        max_range_km=max_range,
        num_radials=radials,
        radio_config=base_radio,
        client_radio=client_radio,
        client_rx_height_m=rx_height_m,
        client_env_loss_db=env_loss_db,
        direction=direction,
        site_profiles=site_profiles,
    )


async def post_composite_viewshed_endpoint(
    request: Request,
    req: Optional[CompositeViewshedRequest] = Body(default=None),
) -> Dict[str, Any]:
    """Compute a multi-origin composite RF viewshed and inter-site backhaul matrix."""
    async with _get_viewshed_semaphore():
        req_obj = req or CompositeViewshedRequest()
        direction = (req_obj.direction or "downlink").strip().lower()
        if direction not in VALID_DIRECTIONS:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Invalid direction '{req_obj.direction}'. "
                    f"Expected one of {VALID_DIRECTIONS}."
                ),
            )
        registry: LivingMeshRegistry = request.app.state.registry
        all_nodes = registry.list_nodes()
        nodes_by_id = {n.site_id: n for n in all_nodes}
        t_terrain = time.perf_counter()
        origins = _collect_composite_candidates(request, req_obj, all_nodes)
        terrain_ms = (time.perf_counter() - t_terrain) * 1000.0
        t_eval = time.perf_counter()
        res = await _execute_composite_viewshed(
            req_obj, origins, registry.get_preferences(), nodes_by_id
        )
        link_eval_ms = (time.perf_counter() - t_eval) * 1000.0
        if not res.ok or res.value is None:
            status_code = 400 if (res.error and res.error.code == "INVALID_DIRECTION") else 500
            detail = res.error.message if res.error else "Composite viewshed calculation failed"
            raise HTTPException(status_code=status_code, detail=detail)

        comp_data = res.value.model_dump(mode="json")
        return {
            "ok": True,
            "count": len(origins),
            "composite": comp_data,
            "composite_viewshed": comp_data,
            "stage_timing_ms": build_stage_timing_payload(terrain_ms, link_eval_ms, 0.0),
        }


def _resolve_home_check_coords(
    request: Request,
    req_obj: HomeCheckRequest,
    prefs: WorkspacePreferences,
    env_default_agl: Optional[float],
) -> Tuple[Coordinate, float, bool]:
    """Resolve home QTH coordinate, antenna AGL, and hosted-mode persistence state."""
    home_lat = req_obj.home_lat if req_obj.home_lat is not None else prefs.home_lat
    home_lon = req_obj.home_lon if req_obj.home_lon is not None else prefs.home_lon
    if req_obj.home_elev_m is not None:
        home_elev = req_obj.home_elev_m
    elif req_obj.home_lat is None and req_obj.home_lon is None:
        home_elev = prefs.home_elev_m
    else:
        home_elev = _synthetic_vermont_elevation_fn(home_lat, home_lon)

    if req_obj.home_height_agl_m is not None:
        home_agl = req_obj.home_height_agl_m
    elif env_default_agl is not None:
        home_agl = env_default_agl
    else:
        home_agl = prefs.home_height_agl_m

    client_local_home = False
    is_hosted = bool(getattr(request.app.state, "hosted_mode", False))
    if req_obj.persist_height:
        if is_hosted and not _verify_request_auth(request):
            client_local_home = True
        elif req_obj.home_height_agl_m is not None:
            request.app.state.registry.save_preferences(
                prefs.model_copy(update={"home_height_agl_m": home_agl})
            )
    return Coordinate(lat=home_lat, lon=home_lon, elevation_m=home_elev), home_agl, client_local_home


def _resolve_home_check_client_params(
    req_obj: HomeCheckRequest,
    defaults: Tuple[str, str, str],
) -> Tuple[Optional[RadioConfig], float, Optional[float]]:
    """Resolve optional client radio, clutter loss, and default AGL for home-check."""
    if req_obj.client_preset is None and req_obj.client_env is None:
        return None, 0.0, None
    hw_id, proto_id, season_id = defaults
    client_hw = (req_obj.client_preset or hw_id).strip().upper()
    client_radio = _build_validated_radio(
        client_hw, proto_id, season_id, "Invalid client radio preset"
    )
    if req_obj.client_env is None:
        return client_radio, 0.0, None
    _, env_loss_db, env_agl = _resolve_client_env_params(req_obj.client_env)
    return client_radio, env_loss_db, env_agl


def evaluate_home_check_endpoint(
    request: Request,
    req: Optional[HomeCheckRequest] = Body(default=None),
) -> Dict[str, Any]:
    """Rank 360-degree home node reachability across all living mesh registry sites."""
    registry: LivingMeshRegistry = request.app.state.registry
    prefs = registry.get_preferences()
    req_obj = req or HomeCheckRequest()

    if req_obj.direction is not None and req_obj.direction.strip().lower() not in VALID_DIRECTIONS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid direction '{req_obj.direction}'. Expected one of {VALID_DIRECTIONS}."
            ),
        )

    hw_id = (req_obj.hardware_preset or prefs.hardware_preset).strip().upper()
    proto_id = (req_obj.protocol_profile or prefs.protocol_profile).strip().upper()
    season_id = (req_obj.season_profile or prefs.season_profile).strip().upper()
    base_radio = _build_validated_radio(hw_id, proto_id, season_id)

    client_radio, env_loss_db, env_agl = _resolve_home_check_client_params(
        req_obj, (hw_id, proto_id, season_id)
    )
    home_coord, home_agl, client_local_home = _resolve_home_check_coords(
        request, req_obj, prefs, env_agl
    )
    nodes = registry.list_nodes()
    if client_radio is None:
        reach_res = evaluate_home_node_reach(
            home_coord=home_coord,
            home_height_agl_m=home_agl,
            nodes=nodes,
            radio=base_radio,
            elevation_fn=_synthetic_vermont_elevation_fn,
        )
    else:
        reach_res = evaluate_home_node_reach(
            home_coord=home_coord,
            home_height_agl_m=home_agl,
            nodes=nodes,
            radio=base_radio,
            elevation_fn=_synthetic_vermont_elevation_fn,
            client_radio=client_radio,
            client_env_loss_db=env_loss_db,
            protocol_id=proto_id,
            season_id=season_id,
        )
    if not reach_res.ok or reach_res.value is None:
        detail = reach_res.error.message if reach_res.error else "Home reach check failed"
        raise HTTPException(status_code=400, detail=detail)

    report_dict = reach_res.value.model_dump(mode="json")
    resp: Dict[str, Any] = {"ok": True, **report_dict, "report": report_dict}
    if client_local_home:
        resp["client_local_home"] = True
    return resp


def _evaluate_candidate_viewsheds(
    candidates: Sequence[SiteCandidate],
    node_by_id: Dict[str, RegisteredNode],
    targets: Any,
    radio: RadioConfig,
) -> Tuple[List[ViewshedResult], Dict[str, float], Dict[str, float]]:
    """Compute candidate grid viewsheds and sunk-cost deployment weights for set-cover."""
    viewsheds: List[ViewshedResult] = []
    coverage_by_site: Dict[str, float] = {}
    custom_costs: Dict[str, float] = {}
    for cand in candidates:
        vs_res = compute_viewshed(
            repeater=cand,
            targets=targets,
            radio=radio,
            min_margin_db=6.0,
            require_los=False,
            num_samples=12,
        )
        if vs_res.ok and vs_res.value is not None:
            viewsheds.append(vs_res.value)
            coverage_by_site[cand.site_id] = vs_res.value.weighted_coverage_fraction
        node_status = node_by_id[cand.site_id].status
        if node_status == DeploymentStatus.ACTIVE_ON_AIR:
            custom_costs[cand.site_id] = 0.01
        elif node_status == DeploymentStatus.TESTING:
            custom_costs[cand.site_id] = round(
                max(0.05, estimate_site_deployment_cost(cand) * 0.5), 4
            )
    return viewsheds, coverage_by_site, custom_costs


def _format_selected_repeaters(
    opt: Any,
    node_by_id: Dict[str, RegisteredNode],
    score_lookup: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Serialize greedy set-cover selection steps with viability metadata."""
    selected_summary: List[Dict[str, Any]] = []
    for step in opt.selection_steps:
        viability = score_lookup.get(step.site.site_id)
        reg_node = node_by_id.get(step.site.site_id)
        selected_summary.append(
            {
                "step": step.step,
                "site_id": step.site.site_id,
                "name": step.site.name,
                "site_type": step.site.site_type.value,
                "status": reg_node.status.value if reg_node else "candidate",
                "lat": step.site.location.lat,
                "lon": step.site.location.lon,
                "elevation_m": step.site.location.elevation_m,
                "mast_height_m": step.site.mast_height_m,
                "deployment_cost": step.cost,
                "newly_covered_targets": len(step.newly_covered_target_ids),
                "cumulative_coverage_fraction": step.cumulative_coverage_fraction,
                "cumulative_weighted_coverage_fraction": step.cumulative_weighted_coverage_fraction,
                "viability_score": viability.composite_score if viability else 75.0,
                "desense_risk": viability.desense_risk.value if viability else "low",
                "requires_cavity_filter": (
                    viability.requires_cavity_filter if viability else False
                ),
            }
        )
    return selected_summary


def _format_optimization_response(
    bounds_name: str,
    active_nodes: Sequence[RegisteredNode],
    opt: Any,
    ranked_scores: Sequence[Any],
    coverage_by_site: Dict[str, float],
) -> Dict[str, Any]:
    """Serialize greedy minimum set-cover steps and top ranked viability scores."""
    node_by_id = {n.site_id: n for n in active_nodes}
    score_lookup = {s.site.site_id: s for s in ranked_scores}
    selected_summary = _format_selected_repeaters(opt, node_by_id, score_lookup)
    top_ranked = [
        {
            "site_id": s.site.site_id,
            "name": s.site.name,
            "site_type": s.site.site_type.value,
            "status": (
                node_by_id[s.site.site_id].status.value
                if s.site.site_id in node_by_id
                else "candidate"
            ),
            "composite_score": s.composite_score,
            "access_and_ownership_score": s.access_and_ownership_score,
            "rf_cleanliness_score": s.rf_cleanliness_score,
            "desense_risk": s.desense_risk.value,
            "requires_cavity_filter": s.requires_cavity_filter,
            "coverage_fraction": coverage_by_site.get(s.site.site_id, 0.0),
        }
        for s in ranked_scores[:10]
    ]
    return {
        "ok": True,
        "region": bounds_name,
        "total_candidates_evaluated": len(active_nodes),
        "total_target_points": opt.total_targets,
        "target_coverage_threshold": opt.target_coverage_threshold,
        "achieved_coverage_fraction": opt.achieved_coverage_fraction,
        "achieved_weighted_coverage_fraction": opt.achieved_weighted_coverage_fraction,
        "threshold_met": opt.threshold_met,
        "total_deployment_cost": opt.total_cost,
        "active_on_air_count": sum(
            1 for n in active_nodes if n.status == DeploymentStatus.ACTIVE_ON_AIR
        ),
        "selected_repeaters": selected_summary,
        "top_ranked_sites": top_ranked,
    }


def _prepare_optimization_context(
    request: Request,
    registry: LivingMeshRegistry,
    req_obj: OptimizeBackboneRequest,
) -> Tuple[RegionalBounds, RadioConfig, List[RegisteredNode]]:
    """Resolve regional bounds, radio config, and eligible active nodes for optimization."""
    prefs = registry.get_preferences()
    region = req_obj.region or prefs.last_region or "vt_chittenden"
    loader = getattr(request.app.state, "load_regional_fixtures", load_regional_fixtures)
    bounds, _ = loader(region=region)
    if bounds is None:
        bounds, _ = load_regional_fixtures(region=region)

    hw_id = (req_obj.hardware_preset or prefs.hardware_preset).strip().upper()
    proto_id = (req_obj.protocol_profile or prefs.protocol_profile).strip().upper()
    season_id = (req_obj.season_profile or prefs.season_profile).strip().upper()
    radio_res = build_radio_config(hardware_id=hw_id, protocol_id=proto_id, season_id=season_id)
    radio = (
        radio_res.value
        if (radio_res.ok and radio_res.value is not None)
        else RadioConfig(frequency_mhz=915.0, tx_power_dbm=20.0)
    )

    eligible = [
        n
        for n in registry.list_nodes()
        if n.status not in (DeploymentStatus.BLOCKED, DeploymentStatus.DISMANTLED)
    ]
    in_bounds = [n for n in eligible if bounds.contains(n.coordinate)]
    return bounds, radio, in_bounds or eligible


def optimize_backbone_endpoint(
    request: Request,
    req: Optional[OptimizeBackboneRequest] = Body(default=None),
) -> Dict[str, Any]:
    """Solve greedy weighted set-cover repeater selection for the active region."""
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    req_obj = req or OptimizeBackboneRequest()
    t_terrain = time.perf_counter()
    bounds, radio, active_nodes = _prepare_optimization_context(request, registry, req_obj)
    node_by_id = {n.site_id: n for n in active_nodes}
    candidates = [_node_to_site_candidate(n, fixture_lookup) for n in active_nodes]

    grid_res = generate_target_grid(
        bounds=bounds,
        lat_steps=4,
        lon_steps=4,
        elevation_fn=lambda _lat, _lon: 95.0,
        rx_height_m=2.0,
    )
    terrain_ms = (time.perf_counter() - t_terrain) * 1000.0
    if not grid_res.ok or not grid_res.value:
        raise HTTPException(status_code=500, detail="Target grid generation failed.")

    t_eval = time.perf_counter()
    viewsheds, coverage_by_site, custom_costs = _evaluate_candidate_viewsheds(
        candidates, node_by_id, grid_res.value, radio
    )
    link_eval_ms = (time.perf_counter() - t_eval) * 1000.0
    t_solver = time.perf_counter()
    opt_res = solve_minimum_set_cover(
        viewsheds=viewsheds,
        target_coverage_fraction=req_obj.min_coverage,
        max_repeaters=req_obj.max_repeaters,
        site_costs=custom_costs,
    )
    if not opt_res.ok or opt_res.value is None:
        detail = opt_res.error.message if opt_res.error else "Set-cover optimization failed"
        raise HTTPException(status_code=400, detail=detail)

    rank_res = rank_candidate_sites(sites=candidates, coverage_by_site=coverage_by_site)
    solver_ms = (time.perf_counter() - t_solver) * 1000.0
    ranked_scores = rank_res.value if (rank_res.ok and rank_res.value) else []
    payload = _format_optimization_response(
        bounds.name, active_nodes, opt_res.value, ranked_scores, coverage_by_site
    )
    payload["stage_timing_ms"] = build_stage_timing_payload(terrain_ms, link_eval_ms, solver_ms)
    return payload


def _run_asymmetric_mesh_route(
    req: MeshRouteRequest,
    route_sites: Tuple[SiteCandidate, SiteCandidate, List[SiteCandidate]],
    nodes_by_id: Dict[str, RegisteredNode],
    radio: RadioConfig,
    defaults: Tuple[str, str, str],
) -> Result[Any]:
    """Evaluate multi-hop mesh route with client radios, clutter loss, and site profiles."""
    origin_cand, dest_cand, all_cands = route_sites
    _, proto_id, season_id = defaults
    orig_radio = (
        _build_validated_radio(
            req.origin_client_preset.strip().upper(),
            proto_id,
            season_id,
            f"Invalid origin_client_preset '{req.origin_client_preset}'",
        )
        if req.origin_client_preset is not None
        else None
    )
    dest_radio = (
        _build_validated_radio(
            req.destination_client_preset.strip().upper(),
            proto_id,
            season_id,
            f"Invalid destination_client_preset '{req.destination_client_preset}'",
        )
        if req.destination_client_preset is not None
        else None
    )
    _, env_loss_db, _ = _resolve_client_env_params(req.client_env)
    if req.client_env is not None and orig_radio is None and dest_radio is None:
        orig_radio = radio

    pool_by_id: Dict[str, SiteCandidate] = {c.site_id: c for c in all_cands}
    pool_by_id[origin_cand.site_id] = origin_cand
    pool_by_id[dest_cand.site_id] = dest_cand
    site_profiles = _build_site_profile_map(
        list(pool_by_id.values()), req.site_presets, nodes_by_id, defaults
    )
    return find_optimal_mesh_route(
        origin=origin_cand,
        destination=dest_cand,
        candidate_repeaters=all_cands,
        radio=radio,
        elevation_fn=_synthetic_vermont_elevation_fn,
        max_hops=req.max_hops,
        min_link_margin_db=req.min_link_margin_db,
        origin_client_radio=orig_radio,
        destination_client_radio=dest_radio,
        client_env_loss_db=env_loss_db,
        site_profiles=site_profiles,
    )


def _resolve_mesh_route_candidates(
    req: MeshRouteRequest,
    nodes: Sequence[RegisteredNode],
    nodes_by_id: Dict[str, RegisteredNode],
    fixture_lookup: Dict[str, SiteCandidate],
) -> Tuple[SiteCandidate, SiteCandidate, List[SiteCandidate]]:
    """Resolve origin, destination, and eligible repeater candidates for mesh routing."""
    def _get_cand(sid: str) -> SiteCandidate:
        if sid in nodes_by_id:
            return _node_to_site_candidate(nodes_by_id[sid], fixture_lookup)
        if sid in fixture_lookup:
            return fixture_lookup[sid]
        raise HTTPException(status_code=404, detail=f"Site '{sid}' not found")

    origin_cand = _get_cand(req.origin_site_id)
    dest_cand = _get_cand(req.destination_site_id)
    all_cands_dict: Dict[str, SiteCandidate] = {s.site_id: s for s in fixture_lookup.values()}
    for n in nodes:
        if n.status not in (DeploymentStatus.BLOCKED, DeploymentStatus.DISMANTLED):
            all_cands_dict[n.site_id] = _node_to_site_candidate(n, fixture_lookup)
    return origin_cand, dest_cand, list(all_cands_dict.values())


def _resolve_mesh_route_radio(
    req: MeshRouteRequest,
    prefs: WorkspacePreferences,
    use_asym: bool,
) -> Tuple[RadioConfig, Tuple[str, str, str]]:
    """Resolve and validate the base `RadioConfig` and preset tuple for mesh routing."""
    hw_id = (req.hardware_preset or prefs.hardware_preset).strip().upper()
    proto_id = (req.protocol_profile or prefs.protocol_profile).strip().upper()
    season_id = (req.season_profile or prefs.season_profile).strip().upper()
    radio_res = build_radio_config(hardware_id=hw_id, protocol_id=proto_id, season_id=season_id)
    has_explicit_profile = (
        req.hardware_preset is not None
        or req.protocol_profile is not None
        or req.season_profile is not None
    )
    if (has_explicit_profile or use_asym) and (not radio_res.ok or radio_res.value is None):
        detail = radio_res.error.message if radio_res.error else "Invalid radio preset or profile"
        raise HTTPException(status_code=400, detail=detail)
    radio = radio_res.value if (radio_res.ok and radio_res.value is not None) else RadioConfig()
    return radio, (hw_id, proto_id, season_id)


def find_mesh_route_endpoint(request: Request, req: MeshRouteRequest) -> Dict[str, Any]:
    """Find an optimal multi-hop RF repeater path between two mesh sites."""
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    prefs = registry.get_preferences()
    nodes = registry.list_nodes()
    nodes_by_id = {n.site_id: n for n in nodes}

    origin_cand, dest_cand, all_cands = _resolve_mesh_route_candidates(
        req, nodes, nodes_by_id, fixture_lookup
    )
    use_asym = (
        req.origin_client_preset is not None
        or req.destination_client_preset is not None
        or req.client_env is not None
        or req.site_presets is not None
    )
    radio, defaults = _resolve_mesh_route_radio(req, prefs, use_asym)

    if not use_asym:
        route_res = find_optimal_mesh_route(
            origin=origin_cand,
            destination=dest_cand,
            candidate_repeaters=all_cands,
            radio=radio,
            elevation_fn=_synthetic_vermont_elevation_fn,
            max_hops=req.max_hops,
            min_link_margin_db=req.min_link_margin_db,
        )
    else:
        route_res = _run_asymmetric_mesh_route(
            req, (origin_cand, dest_cand, all_cands), nodes_by_id, radio, defaults
        )
    if not route_res.ok or route_res.value is None:
        raise HTTPException(status_code=500, detail="Failed to calculate mesh route")
    return {"ok": True, "route": route_res.value.model_dump(mode="json")}


def _resolve_survey_site(
    sid: str,
    prefs: WorkspacePreferences,
    nodes_by_id: Dict[str, RegisteredNode],
    fixture_lookup: Dict[str, SiteCandidate],
) -> SiteCandidate:
    """Resolve `HOME-NODE` or a registered/fixture site ID for link survey HTML rendering."""
    sid_clean = sid.strip()
    if sid_clean.upper() in ("HOME-NODE", "HOME"):
        return SiteCandidate(
            site_id="HOME-NODE",
            name=prefs.home_name,
            location=Coordinate(
                lat=prefs.home_lat, lon=prefs.home_lon, elevation_m=prefs.home_elev_m
            ),
            site_type=SiteType.BUILDING_ROOFTOP,
            mast_height_m=prefs.home_height_agl_m,
        )
    if sid_clean in nodes_by_id:
        return _node_to_site_candidate(nodes_by_id[sid_clean], fixture_lookup)
    if sid_clean in fixture_lookup:
        return fixture_lookup[sid_clean]
    raise HTTPException(status_code=404, detail=f"Site '{sid}' not found.")


def get_link_survey_dossier_endpoint(
    request: Request, source_id: str, target_id: str
) -> HTMLResponse:
    """Render a printable HTML point-to-point RF link survey dossier."""
    registry: LivingMeshRegistry = request.app.state.registry
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    prefs = registry.get_preferences()
    nodes_by_id = {n.site_id: n for n in registry.list_nodes()}

    source_cand = _resolve_survey_site(source_id, prefs, nodes_by_id, fixture_lookup)
    target_cand = _resolve_survey_site(target_id, prefs, nodes_by_id, fixture_lookup)
    profile = _sample_pair_elevation_profile(
        source_cand, target_cand, "Survey_Link_Bounds", fail_status=500
    )
    radio_res = build_radio_config(
        hardware_id=prefs.hardware_preset,
        protocol_id=prefs.protocol_profile,
        season_id=prefs.season_profile,
    )
    radio = radio_res.value if (radio_res.ok and radio_res.value is not None) else RadioConfig()
    itm_res = evaluate_point_to_point_link(profile=profile, radio=radio)
    if not itm_res.ok or itm_res.value is None:
        raise HTTPException(status_code=500, detail="ITM link evaluation failed.")

    survey_fn = getattr(reporting, "generate_link_survey_html", None)
    if callable(survey_fn):
        html_out = survey_fn(
            source=source_cand, target=target_cand, link=itm_res.value, radio=radio
        )
        return HTMLResponse(content=html_out, status_code=200)
    raise HTTPException(status_code=500, detail="Survey generator unavailable.")


def _resolve_advisor_role_site(
    app_instance: FastAPI, req: AdvisorRoleAirtimeRequest
) -> SiteCandidate:
    """Resolve and apply optional coordinate/mast overrides for `POST /api/advisor/role-airtime`."""
    target_site = _resolve_site_from_app(app_instance, req.site_id) if req.site_id else None
    if target_site is None:
        if req.lat is not None and req.lon is not None:
            return SiteCandidate(
                site_id=req.site_id or "CUSTOM-NODE",
                name=req.site_id or "Custom Node",
                location=Coordinate(
                    lat=req.lat,
                    lon=req.lon,
                    elevation_m=req.elevation_m if req.elevation_m is not None else 100.0,
                ),
                site_type=SiteType.CUSTOM,
                mast_height_m=req.mast_height_m if req.mast_height_m is not None else 10.0,
            )
        if req.site_id:
            raise HTTPException(status_code=404, detail=f"Site '{req.site_id}' not found.")
        raise HTTPException(
            status_code=400, detail="Must provide either site_id or lat and lon."
        )

    has_override = any(
        val is not None for val in (req.lat, req.lon, req.elevation_m, req.mast_height_m)
    )
    if not has_override:
        return target_site
    return target_site.model_copy(
        update={
            "location": Coordinate(
                lat=req.lat if req.lat is not None else target_site.location.lat,
                lon=req.lon if req.lon is not None else target_site.location.lon,
                elevation_m=(
                    req.elevation_m
                    if req.elevation_m is not None
                    else target_site.location.elevation_m
                ),
            ),
            "mast_height_m": (
                req.mast_height_m
                if req.mast_height_m is not None
                else target_site.mast_height_m
            ),
        }
    )


def post_advisor_role_airtime_endpoint(
    request: Request, req: AdvisorRoleAirtimeRequest
) -> Dict[str, Any]:
    """Recommend node role, LoRa airtime budget, channel utilization, and isolation."""
    target_site = _resolve_advisor_role_site(request.app, req)
    pop = req.exposed_population if req.exposed_population is not None else 5000
    rec = advise_node_role(
        site=target_site,
        exposed_population=pop,
        overlapping_router_count=req.overlapping_router_count,
        protocol_family=req.protocol_family,
    )
    sf = 9 if rec.recommended_preset == "MediumFast" else 11
    airtime = compute_lora_airtime_ms(payload_bytes=32, sf=sf, bw_hz=250000.0)
    forecast = forecast_channel_utilization(
        exposed_population=pop,
        airtime_ms=airtime.total_airtime_ms,
        hop_limit=rec.recommended_hop_limit,
    )
    isolation_db = compute_antenna_isolation_db(vertical_sep_m=3.0, horizontal_sep_m=0.0)
    return {
        "ok": True,
        "recommendation": rec.model_dump(mode="json"),
        "forecast": forecast.model_dump(mode="json"),
        "isolation_db": isolation_db,
    }


def post_advisor_backhaul_endpoint(
    request: Request, req: AdvisorBackhaulRequest
) -> Dict[str, Any]:
    """Recommend split-horizon or dedicated summit backhaul architecture between two sites."""
    src = _resolve_site_from_app(request.app, req.source_site_id)
    if src is None:
        raise HTTPException(
            status_code=404, detail=f"Source site '{req.source_site_id}' not found."
        )
    tgt = _resolve_site_from_app(request.app, req.target_site_id)
    if tgt is None:
        raise HTTPException(
            status_code=404, detail=f"Target site '{req.target_site_id}' not found."
        )

    bounds = RegionalBounds(
        name="Backhaul_Bounds",
        min_lat=max(-90.0, min(src.location.lat, tgt.location.lat) - 0.05),
        max_lat=min(90.0, max(src.location.lat, tgt.location.lat) + 0.05),
        min_lon=max(-180.0, min(src.location.lon, tgt.location.lon) - 0.05),
        max_lon=min(180.0, max(src.location.lon, tgt.location.lon) + 0.05),
    )
    prof_res = _build_offline_elevation_adapter(bounds=bounds).get_elevation_profile(
        source=src, target=tgt, num_samples=25
    )
    if prof_res.ok and prof_res.value is not None:
        fresnel_res = analyze_fresnel_clearance(profile=prof_res.value, frequency_mhz=915.0)
        has_los = (
            fresnel_res.value.has_line_of_sight
            if (fresnel_res.ok and fresnel_res.value is not None)
            else True
        )
        dist_km = prof_res.value.distance_km
    else:
        dist_km = haversine_distance_km(src.location, tgt.location)
        has_los = True

    rec = recommend_summit_backhaul(
        site_a=src,
        site_b=tgt,
        distance_km=dist_km,
        line_of_sight=has_los,
        channel_utilization_pct=req.channel_utilization_pct,
    )
    return {"ok": True, "recommendation": rec.model_dump(mode="json")}


def _match_single_corridor_id(
    sid_clean: str,
    request: Request,
    nodes_by_id: Dict[str, RegisteredNode],
    custom_sites: Sequence[SiteCandidate],
) -> Optional[SiteCandidate]:
    """Resolve one corridor waypoint ID against registry, fixtures, custom sites, or towers."""
    fixture_lookup: Dict[str, SiteCandidate] = request.app.state.fixture_lookup
    if sid_clean in nodes_by_id:
        return _node_to_site_candidate(nodes_by_id[sid_clean], fixture_lookup)
    for n in nodes_by_id.values():
        if n.site_id.upper() == sid_clean.upper():
            return _node_to_site_candidate(n, fixture_lookup)
    if sid_clean in fixture_lookup:
        return fixture_lookup[sid_clean]
    for cand in fixture_lookup.values():
        if cand.site_id.upper() == sid_clean.upper():
            return cand
    for cs in custom_sites:
        if cs.site_id == sid_clean or cs.site_id.upper() == sid_clean.upper():
            return cs
    return query_tower_candidate(
        _get_thread_local_tower_registry(request.app),
        sid_clean,
        fallback_scan_limit=500,
    )


def _resolve_corridor_candidates(
    request: Request,
    req: CorridorEvaluationRequest,
    nodes_by_id: Dict[str, RegisteredNode],
) -> List[SiteCandidate]:
    """Build ordered `SiteCandidate` list for `POST /api/backhaul/corridor`."""
    resolved: List[SiteCandidate] = []
    for sid in req.site_ids:
        sid_clean = sid.strip()
        if not sid_clean:
            continue
        matched = _match_single_corridor_id(sid_clean, request, nodes_by_id, req.custom_sites)
        if matched is not None:
            resolved.append(matched)
    existing_ids = {n.site_id for n in resolved}
    for cs in req.custom_sites:
        if cs.site_id not in existing_ids:
            resolved.append(cs)
            existing_ids.add(cs.site_id)
    return resolved


def post_backhaul_corridor_endpoint(
    request: Request, req: CorridorEvaluationRequest
) -> Dict[str, Any]:
    """Evaluate a multi-hop corridor across ordered site IDs and custom sites."""
    registry: LivingMeshRegistry = request.app.state.registry
    nodes_by_id = {n.site_id: n for n in registry.list_nodes()}
    resolved_nodes = _resolve_corridor_candidates(request, req, nodes_by_id)
    radio_cfg = RadioConfig(frequency_mhz=req.frequency_mhz, tx_power_dbm=req.tx_power_dbm)

    use_asym = bool(req.asymmetric or req.site_presets is not None)
    if use_asym or req.protocol_profile is not None or req.season_profile is not None:
        prefs = registry.get_preferences()
        default_hw = prefs.hardware_preset.strip().upper()
        proto_id = (req.protocol_profile or prefs.protocol_profile).strip().upper()
        season_id = (req.season_profile or prefs.season_profile).strip().upper()
        _build_validated_radio(
            default_hw, proto_id, season_id, "Invalid corridor protocol or seasonal profile."
        )
        if not use_asym:
            eval_res = evaluate_multihop_corridor(resolved_nodes, radio_config=radio_cfg)
        else:
            site_profiles = _build_site_profile_map(
                resolved_nodes, req.site_presets, nodes_by_id, (default_hw, proto_id, season_id)
            )
            eval_res = evaluate_multihop_corridor(
                resolved_nodes, radio_config=radio_cfg, site_profiles=site_profiles
            )
    else:
        eval_res = evaluate_multihop_corridor(resolved_nodes, radio_config=radio_cfg)

    if not eval_res.ok or eval_res.value is None:
        detail = eval_res.error.message if eval_res.error else "Corridor evaluation failed."
        raise HTTPException(status_code=400, detail=detail)
    return {
        "ok": True,
        "count": len(resolved_nodes),
        "corridor": eval_res.value.model_dump(mode="json"),
    }


def _parse_provisioning_target(target: str) -> ProvisioningTarget:
    """Resolve user-supplied firmware target string into `ProvisioningTarget`."""
    target_lower = target.strip().lower()
    if target_lower in ("meshtastic", "mesh"):
        return ProvisioningTarget.MESHTASTIC
    if target_lower in ("meshcore", "mesh_core"):
        return ProvisioningTarget.MESHCORE
    if target_lower in ("reticulum", "rns"):
        return ProvisioningTarget.RETICULUM
    raise HTTPException(status_code=400, detail=f"Unsupported provisioning target: '{target}'")


def get_site_provisioning_endpoint(
    request: Request,
    site_id: str,
    target: str = Query(default="meshtastic"),
    channel_name: str = Query(default="MeshScout"),
) -> Dict[str, Any]:
    """Generate CLI/YAML/QR provisioning artifacts for `site_id`."""
    target_site = _resolve_site_from_app(request.app, site_id)
    if target_site is None:
        raise HTTPException(status_code=404, detail=f"Site '{site_id}' not found.")
    payload = generate_site_provisioning(
        site=target_site,
        target=_parse_provisioning_target(target),
        channel_name=channel_name,
    )
    return {"ok": True, "payload": payload.model_dump(mode="json")}


def post_site_provisioning_endpoint(
    request: Request,
    site_id: str,
    body: Optional[ProvisionSiteRequest] = Body(default=None),
) -> Dict[str, Any]:
    """Generate provisioning artifacts with an optional ephemeral PSK override."""
    req = body or ProvisionSiteRequest()
    target_site = _resolve_site_from_app(request.app, site_id)
    if target_site is None:
        raise HTTPException(status_code=404, detail=f"Site '{site_id}' not found.")
    payload = generate_site_provisioning(
        site=target_site,
        target=_parse_provisioning_target(req.target),
        channel_name=req.channel_name,
        psk_override=req.psk,
    )
    return {"ok": True, "payload": payload.model_dump(mode="json")}


def build_rf_router() -> APIRouter:
    """Create the FastAPI APIRouter for RF link, viewshed, solar, routing, and provisioning."""
    sub_router = APIRouter()
    sub_router.add_api_route("/api/presets", get_presets_endpoint, methods=["GET"])
    sub_router.add_api_route("/api/solar/simulate", simulate_solar_endpoint, methods=["POST"])
    sub_router.add_api_route(
        "/api/solar/site/{site_id}", get_solar_site_endpoint, methods=["GET"]
    )
    sub_router.add_api_route("/api/link", evaluate_link_endpoint, methods=["POST"])
    sub_router.add_api_route(
        "/api/viewshed", post_viewshed_radial_polygon_endpoint, methods=["POST"]
    )
    sub_router.add_api_route(
        "/api/viewshed/composite", post_composite_viewshed_endpoint, methods=["POST"]
    )
    sub_router.add_api_route("/api/home-check", evaluate_home_check_endpoint, methods=["POST"])
    sub_router.add_api_route("/api/optimize", optimize_backbone_endpoint, methods=["POST"])
    sub_router.add_api_route("/api/mesh/route", find_mesh_route_endpoint, methods=["POST"])
    sub_router.add_api_route(
        "/api/survey/{source_id}/{target_id}",
        get_link_survey_dossier_endpoint,
        methods=["GET"],
        response_class=HTMLResponse,
    )
    sub_router.add_api_route(
        "/api/advisor/role-airtime", post_advisor_role_airtime_endpoint, methods=["POST"]
    )
    sub_router.add_api_route(
        "/api/advisor/backhaul", post_advisor_backhaul_endpoint, methods=["POST"]
    )
    sub_router.add_api_route(
        "/api/backhaul/corridor", post_backhaul_corridor_endpoint, methods=["POST"]
    )
    sub_router.add_api_route(
        "/api/provision/{site_id}", get_site_provisioning_endpoint, methods=["GET"]
    )
    sub_router.add_api_route(
        "/api/provision/{site_id}", post_site_provisioning_endpoint, methods=["POST"]
    )
    return sub_router
