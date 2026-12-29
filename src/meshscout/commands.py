"""Stateless L3 command orchestration seam for MeshScout.

Hosts shared regional fixture loaders, link/viewshed orchestration commands,
and regulatory EIRP helpers used by MCP tools, FastAPI routes, and CLI surfaces.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from pydantic import ValidationError

from meshscout.adapters.elevation import ElevationGrid, USGS3DEPElevationAdapter
from meshscout.adapters.fcc_asr import FCCASRAdapter
from meshscout.adapters.vt_vcgi import VCGIRegionalAdapter
from meshscout.core.archetypes import SiteArchetype, classify_site_archetype
from meshscout.core.composite_viewshed import compute_composite_viewshed
from meshscout.core.contracts import (
    Coordinate,
    ElevationProfile,
    FresnelAnalysisSummary,
    InterfaceTier,
    LinkBudgetResult,
    LinkEvaluationEnvelope,
    MeshScoutError,
    MultiInterfaceSiteProfile,
    RadioConfig,
    RadioInterfaceSpec,
    RankedSiteSummary,
    RegionalBounds,
    RepeaterScoutEnvelope,
    RepeaterSelectionSummary,
    SiteCandidate,
    SiteType,
)
from meshscout.core.fabric import evaluate_cosite_desense, solve_two_tier_fabric
from meshscout.core.fresnel import analyze_fresnel_clearance
from meshscout.core.itm import evaluate_point_to_point_link
from meshscout.core.optimizer import solve_minimum_set_cover
from meshscout.core.presets import CLIENT_ENVIRONMENT_PROFILES, build_radio_config
from meshscout.core.regulatory import (
    RegulatoryDomain,
    TransmissionMode,
    advise_eirp as core_advise_eirp,
    detect_regulatory_domain,
)
from meshscout.core.resilience import evaluate_topology_resilience
from meshscout.core.scorer import (
    EmitterSpec,
    rank_candidate_sites,
    score_site_viability,
)
from meshscout.core.traffic import compute_meshtastic_channel_slot
from meshscout.core.viewshed import (
    ViewshedResult,
    _synthetic_vermont_elevation_fn,
    compute_viewshed,
    find_local_highpoint,
    generate_target_grid,
)
from meshscout.reporting import export_atak_cot_xml, parse_bulk_sites_csv

logger = logging.getLogger(__name__)

FIXTURES_DIR = Path(__file__).resolve().parent.parent.parent / "fixtures"
VT_CHITTENDEN_FIXTURE = FIXTURES_DIR / "vt_chittenden_sample.json"
VT_VCGI_FIXTURE = FIXTURES_DIR / "vt_vcgi_sample.json"
FCC_ASR_FIXTURE = FIXTURES_DIR / "fcc_asr_vt_sample.dat"

VT_CHITTENDEN_BOUNDS = RegionalBounds(
    name="Vermont_Chittenden_County",
    min_lat=44.25,
    max_lat=44.60,
    min_lon=-73.35,
    max_lon=-72.75,
)

VERMONT_STATE_BOUNDS = RegionalBounds(
    name="Vermont_Statewide",
    min_lat=42.72,
    max_lat=45.02,
    min_lon=-73.44,
    max_lon=-71.46,
)


def build_offline_elevation_adapter(bounds: RegionalBounds) -> USGS3DEPElevationAdapter:
    """Create an offline USGS3DEPElevationAdapter backed by a deterministic ElevationGrid."""
    grid = ElevationGrid.from_fn(
        bounds=bounds,
        rows=25,
        cols=25,
        fn=_synthetic_vermont_elevation_fn,
    )
    return USGS3DEPElevationAdapter(
        bounds=bounds,
        offline_grid=grid,
        offline_mode=True,
    )


_build_offline_elevation_adapter = build_offline_elevation_adapter


def _make_offline_elev_fn(bounds: RegionalBounds) -> Callable[[float, float], float]:
    """Build a deterministic offline elevation lookup callable for regional bounds."""
    adapter = _build_offline_elevation_adapter(bounds)

    def _elev_fn(lat: float, lon: float) -> float:
        res = adapter.get_elevation_at(lat, lon)
        if res.ok and res.value is not None:
            return float(res.value)
        return float(_synthetic_vermont_elevation_fn(lat, lon))

    return _elev_fn


def _resolve_county_fixtures_if_matched(
    region: str,
) -> Optional[Tuple[RegionalBounds, List[SiteCandidate]]]:
    """Return county-specific fixtures when region matches a Vermont county name."""
    region_key = region.strip().lower()
    if region_key in ("vt_chittenden", "chittenden", "all", "vt_statewide", "vermont", "vt", "*"):
        return None
    clean = region_key.removeprefix("vt_").removesuffix("_county").removesuffix(" county").strip()
    from meshscout.adapters.vt_counties import (
        VERMONT_COUNTY_BOUNDS,
        load_regional_fixtures as load_county_fixtures,
    )

    if any(c.lower() == clean or c.lower() == region_key for c in VERMONT_COUNTY_BOUNDS):
        return load_county_fixtures(region)
    return None


def _merge_adapter_sites(
    by_id: Dict[str, SiteCandidate],
    adapter: Any,
    bounds: RegionalBounds,
) -> None:
    """Fetch sites from an offline adapter and insert missing site IDs."""
    res = adapter.fetch_sites(bounds=bounds)
    if res.ok and res.value:
        for site in res.value:
            by_id.setdefault(site.site_id, site)


def _merge_statewide_county_sites(by_id: Dict[str, SiteCandidate]) -> None:
    """Merge 14-county highpoint candidates into statewide site map."""
    try:
        from meshscout.adapters.vt_counties import load_county_candidates

        county_res = load_county_candidates("all")
        if county_res.ok and county_res.value:
            for site in county_res.value:
                by_id.setdefault(site.site_id, site)
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        logger.debug("Skipping 14-county fixture merge due to error: %s", exc)


def load_regional_fixtures(
    region: str = "vt_chittenden",
) -> Tuple[RegionalBounds, List[SiteCandidate]]:
    """Load and deduplicate offline regional SiteCandidates from bundled fixtures."""
    county_match = _resolve_county_fixtures_if_matched(region)
    if county_match is not None:
        return county_match

    region_key = region.strip().lower()
    is_statewide = region_key in ("vt_statewide", "vermont", "vt", "all", "*")
    bounds = VERMONT_STATE_BOUNDS if is_statewide else VT_CHITTENDEN_BOUNDS
    by_id: Dict[str, SiteCandidate] = {}

    if VT_CHITTENDEN_FIXTURE.exists():
        raw_chit = json.loads(VT_CHITTENDEN_FIXTURE.read_text(encoding="utf-8"))
        for item in raw_chit.get("sites", []):
            site = SiteCandidate.model_validate(item)
            if bounds.contains(site.location):
                by_id[site.site_id] = site

    _merge_adapter_sites(
        by_id,
        VCGIRegionalAdapter(bounds=bounds, fixture_path=VT_VCGI_FIXTURE, offline_mode=True),
        bounds,
    )
    _merge_adapter_sites(
        by_id,
        FCCASRAdapter(bounds=bounds, fixture_path=FCC_ASR_FIXTURE, offline_mode=True),
        bounds,
    )
    if bounds == VERMONT_STATE_BOUNDS:
        _merge_statewide_county_sites(by_id)

    return bounds, list(by_id.values())


def _resolve_site_by_id(site_id: str) -> Optional[SiteCandidate]:
    """Resolve a SiteCandidate by ID across statewide regional fixtures and county candidates."""
    clean_id = site_id.strip().upper()
    _, all_sites = load_regional_fixtures(region="vt_statewide")
    for s in all_sites:
        if s.site_id.strip().upper() == clean_id:
            return s
    try:
        from meshscout.adapters.vt_counties import load_county_candidates

        county_res = load_county_candidates("all")
        if county_res.ok and county_res.value:
            for s in county_res.value:
                if s.site_id.strip().upper() == clean_id:
                    return s
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        logger.debug("Failed loading county candidates for site '%s': %s", site_id, exc)

    # Well-known fallback for Mount Mansfield
    if clean_id in ("VT-MANS-01", "VT-MANSFIELD-01", "MANSFIELD"):
        return SiteCandidate(
            site_id="VT-MANS-01",
            name="Mount Mansfield Summit Ridge",
            location=Coordinate(lat=44.5437, lon=-72.8143, elevation_m=1339.0),
            site_type=SiteType.MOUNTAIN_PEAK,
            mast_height_m=10.0,
        )
    return None


def _scout_error(code: str, message: str) -> Dict[str, Any]:
    """Build a validated error payload for `scout_repeater_sites`."""
    return RepeaterScoutEnvelope(
        ok=False,
        error=MeshScoutError(code=code, message=message),
    ).model_dump(mode="json", exclude_unset=True)


def _compute_candidate_viewsheds(
    candidates: Sequence[SiteCandidate],
    targets: Sequence[Any],
    radio: RadioConfig,
) -> Tuple[List[ViewshedResult], Dict[str, float]]:
    """Compute viewshed results and weighted coverage fractions per candidate site."""
    viewsheds: List[ViewshedResult] = []
    coverage_by_site: Dict[str, float] = {}
    for site in candidates:
        vs_res = compute_viewshed(
            repeater=site,
            targets=targets,
            radio=radio,
            min_margin_db=6.0,
            require_los=False,
            num_samples=12,
        )
        if vs_res.ok and vs_res.value is not None:
            viewsheds.append(vs_res.value)
            coverage_by_site[site.site_id] = vs_res.value.weighted_coverage_fraction
    return viewsheds, coverage_by_site


def _build_repeater_selection_summaries(
    selection_steps: Sequence[Any],
    score_lookup: Dict[str, Any],
) -> List[RepeaterSelectionSummary]:
    """Map optimization selection steps into typed RepeaterSelectionSummary models."""
    summaries: List[RepeaterSelectionSummary] = []
    for step in selection_steps:
        viability = score_lookup.get(step.site.site_id)
        summaries.append(
            RepeaterSelectionSummary(
                step=step.step,
                site_id=step.site.site_id,
                name=step.site.name,
                site_type=step.site.site_type.value,
                elevation_m=step.site.location.elevation_m,
                mast_height_m=step.site.mast_height_m,
                deployment_cost=step.cost,
                newly_covered_targets=len(step.newly_covered_target_ids),
                cumulative_coverage_fraction=step.cumulative_coverage_fraction,
                viability_score=viability.composite_score if viability else None,
                desense_risk=viability.desense_risk.value if viability else None,
                requires_cavity_filter=viability.requires_cavity_filter if viability else None,
            )
        )
    return summaries


def _build_top_ranked_summaries(
    ranked_scores: Sequence[Any],
    coverage_by_site: Dict[str, float],
) -> List[RankedSiteSummary]:
    """Map top-10 viability scores into typed RankedSiteSummary models."""
    return [
        RankedSiteSummary(
            site_id=s.site.site_id,
            name=s.site.name,
            site_type=s.site.site_type.value,
            composite_score=s.composite_score,
            access_and_ownership_score=s.access_and_ownership_score,
            rf_cleanliness_score=s.rf_cleanliness_score,
            desense_risk=s.desense_risk.value,
            requires_cavity_filter=s.requires_cavity_filter,
            coverage_fraction=coverage_by_site.get(s.site.site_id, 0.0),
        )
        for s in ranked_scores[:10]
    ]


def scout_repeater_sites(
    region: str = "vt_chittenden",
    min_coverage: float = 0.90,
    max_repeaters: int = 5,
    no_delay: bool = True,
) -> Dict[str, Any]:
    """Scout, optimize, and rank optimal repeater sites for a region using offline fixtures."""
    bounds, candidates = load_regional_fixtures(region=region)
    if not candidates:
        return _scout_error("NO_CANDIDATE_SITES", f"No candidate sites found for region '{region}'.")

    grid_res = generate_target_grid(
        bounds=bounds,
        lat_steps=4,
        lon_steps=4,
        elevation_fn=lambda lat, lon: 95.0,
        rx_height_m=2.0,
    )
    if not grid_res.ok or not grid_res.value:
        msg = grid_res.error.message if grid_res.error else "Target grid generation failed"
        return _scout_error("GRID_GENERATION_FAILED", msg)

    radio = RadioConfig(frequency_mhz=915.0, tx_power_dbm=20.0)
    viewsheds, coverage_by_site = _compute_candidate_viewsheds(candidates, grid_res.value, radio)

    opt_res = solve_minimum_set_cover(
        viewsheds=viewsheds,
        target_coverage_fraction=min_coverage,
        max_repeaters=max_repeaters,
    )
    if not opt_res.ok or opt_res.value is None:
        code = opt_res.error.code if opt_res.error else "OPTIMIZATION_FAILED"
        msg = opt_res.error.message if opt_res.error else "Set-cover optimization failed"
        return _scout_error(code, msg)

    rank_res = rank_candidate_sites(sites=candidates, coverage_by_site=coverage_by_site)
    ranked_scores = rank_res.value if (rank_res.ok and rank_res.value) else []
    score_lookup = {s.site.site_id: s for s in ranked_scores}
    opt = opt_res.value

    envelope = RepeaterScoutEnvelope(
        ok=True,
        region=bounds.name,
        no_delay=no_delay,
        total_candidates_evaluated=len(candidates),
        total_target_points=opt.total_targets,
        target_coverage_threshold=opt.target_coverage_threshold,
        achieved_coverage_fraction=opt.achieved_coverage_fraction,
        achieved_weighted_coverage_fraction=opt.achieved_weighted_coverage_fraction,
        threshold_met=opt.threshold_met,
        total_deployment_cost=opt.total_cost,
        selected_repeaters=_build_repeater_selection_summaries(opt.selection_steps, score_lookup),
        top_ranked_sites=_build_top_ranked_summaries(ranked_scores, coverage_by_site),
    )
    return envelope.model_dump(mode="json", exclude_unset=True)


def _link_error(code: str, message: str) -> Dict[str, Any]:
    """Build a validated error payload for `evaluate_link_budget`."""
    return LinkEvaluationEnvelope(
        ok=False,
        error=MeshScoutError(code=code, message=message),
    ).model_dump(mode="json", exclude_unset=True)


def _build_radio_or_error(
    hardware_id: str,
    protocol_profile: str,
    season_profile: str,
    role_label: str,
) -> Tuple[Optional[RadioConfig], Optional[Dict[str, Any]]]:
    """Build a RadioConfig from presets or return a validated link error payload."""
    res = build_radio_config(hardware_id=hardware_id, protocol_id=protocol_profile, season_id=season_profile)
    if res.ok and res.value is not None:
        return res.value, None
    code = res.error.code if res.error else "RADIO_CONFIG_ERROR"
    msg = res.error.message if res.error else f"Failed to build {role_label} radio configuration."
    return None, _link_error(code, msg)


def _resolve_dual_mode_radios(
    evaluation_mode: Optional[str],
    source_preset: Optional[str],
    target_preset: Optional[str],
    client_env: Optional[str],
    protocol_profile: str,
    season_profile: str,
) -> Tuple[Optional[Tuple[str, str, str, Optional[str], float, RadioConfig, RadioConfig]], Optional[Dict[str, Any]]]:
    """Validate dual-mode presets and resolve source/target RadioConfig objects."""
    mode_norm = evaluation_mode.strip().lower() if evaluation_mode is not None else "client"
    if mode_norm not in ("client", "backhaul"):
        return None, _link_error(
            "INVALID_EVALUATION_MODE",
            f"Unsupported evaluation_mode '{evaluation_mode}'. Must be 'client' or 'backhaul'.",
        )

    env_key = client_env.strip().upper() if client_env is not None else "OUTDOOR_CLEAR"
    if client_env is not None and env_key not in CLIENT_ENVIRONMENT_PROFILES:
        return None, _link_error(
            "UNKNOWN_CLIENT_ENV",
            f"Unknown client_env '{client_env}'. Available: {sorted(CLIENT_ENVIRONMENT_PROFILES.keys())}",
        )

    is_backhaul = mode_norm == "backhaul"
    client_env_loss_db = 0.0 if is_backhaul else CLIENT_ENVIRONMENT_PROFILES[env_key].clutter_loss_db
    eff_env_key = None if is_backhaul else env_key
    eff_src = (source_preset or "STATION_G2_BACKBONE").strip().upper()
    eff_tgt = (target_preset or ("RAK4631_SOLAR" if is_backhaul else "SENSECAP_T1000E")).strip().upper()

    src_radio, src_err = _build_radio_or_error(eff_src, protocol_profile, season_profile, "source")
    if src_err is not None or src_radio is None:
        return None, src_err
    tgt_radio, tgt_err = _build_radio_or_error(eff_tgt, protocol_profile, season_profile, "target")
    if tgt_err is not None or tgt_radio is None:
        return None, tgt_err

    return (mode_norm, eff_src, eff_tgt, eff_env_key, client_env_loss_db, src_radio, tgt_radio), None


def _build_transect_profile(
    source_spec: Tuple[float, float, float, float],
    target_spec: Tuple[float, float, float, float],
) -> Tuple[Optional[ElevationProfile], Optional[Dict[str, Any]]]:
    """Construct endpoints and sample an offline elevation transect profile."""
    source_lat, source_lon, source_elev_m, source_mast_m = source_spec
    target_lat, target_lon, target_elev_m, target_mast_m = target_spec
    source_site = SiteCandidate(
        site_id="SOURCE-NODE",
        name="Source Node",
        location=Coordinate(lat=source_lat, lon=source_lon, elevation_m=source_elev_m),
        site_type=SiteType.CUSTOM,
        mast_height_m=source_mast_m,
    )
    target_site = SiteCandidate(
        site_id="TARGET-NODE",
        name="Target Node",
        location=Coordinate(lat=target_lat, lon=target_lon, elevation_m=target_elev_m),
        site_type=SiteType.CUSTOM,
        mast_height_m=target_mast_m,
    )
    bounds = RegionalBounds(
        name="Link_Transect_Bounds",
        min_lat=max(-90.0, min(source_lat, target_lat) - 0.05),
        max_lat=min(90.0, max(source_lat, target_lat) + 0.05),
        min_lon=max(-180.0, min(source_lon, target_lon) - 0.05),
        max_lon=min(180.0, max(source_lon, target_lon) + 0.05),
    )
    prof_res = _build_offline_elevation_adapter(bounds=bounds).get_elevation_profile(
        source=source_site,
        target=target_site,
        num_samples=25,
    )
    if not prof_res.ok or prof_res.value is None:
        code = prof_res.error.code if prof_res.error else "PROFILE_ERROR"
        msg = prof_res.error.message if prof_res.error else "Failed to generate elevation profile"
        return None, _link_error(code, msg)
    return prof_res.value, None


def _run_link_models(
    profile: ElevationProfile,
    rf_params: Tuple[float, float, bool],
    radios: Tuple[Optional[RadioConfig], Optional[RadioConfig]],
    losses: Tuple[float, float, float],
) -> Tuple[Optional[FresnelAnalysisSummary], Optional[LinkBudgetResult], Optional[Dict[str, Any]]]:
    """Run Fresnel clearance and Longley-Rice ITM evaluation for legacy or dual-mode."""
    frequency_mhz, tx_power_dbm, is_dual_mode = rf_params
    source_radio, target_radio = radios
    source_noise_penalty_db, target_noise_penalty_db, client_env_loss_db = losses
    if not is_dual_mode:
        fresnel_res = analyze_fresnel_clearance(profile=profile, frequency_mhz=frequency_mhz)
        itm_res = evaluate_point_to_point_link(
            profile=profile,
            radio=RadioConfig(frequency_mhz=frequency_mhz, tx_power_dbm=tx_power_dbm),
        )
    else:
        if source_radio is None or target_radio is None:
            return None, None, _link_error(
                "RADIO_CONFIG_ERROR",
                "Dual-mode evaluation requires valid source and target radio configurations.",
            )
        fresnel_res = analyze_fresnel_clearance(profile=profile, frequency_mhz=source_radio.frequency_mhz)
        itm_res = evaluate_point_to_point_link(
            profile=profile,
            radio=source_radio,
            target_radio=target_radio,
            source_noise_penalty_db=float(source_noise_penalty_db),
            target_noise_penalty_db=float(target_noise_penalty_db),
            client_env_loss_db=client_env_loss_db,
        )

    if not fresnel_res.ok or fresnel_res.value is None:
        code = fresnel_res.error.code if fresnel_res.error else "FRESNEL_ERROR"
        msg = fresnel_res.error.message if fresnel_res.error else "Fresnel analysis failed"
        return None, None, _link_error(code, msg)
    if not itm_res.ok or itm_res.value is None:
        code = itm_res.error.code if itm_res.error else "ITM_ERROR"
        msg = itm_res.error.message if itm_res.error else "ITM link budget failed"
        return None, None, _link_error(code, msg)

    fr = fresnel_res.value
    fresnel_summary = FresnelAnalysisSummary(
        total_distance_m=fr.total_distance_m,
        frequency_mhz=fr.frequency_mhz,
        has_line_of_sight=fr.has_line_of_sight,
        fresnel_60pct_clear=fr.fresnel_60pct_clear,
        min_clearance_m=round(fr.min_clearance_m, 3),
        min_clearance_ratio=round(fr.min_clearance_ratio, 4),
        max_knife_edge_nu=round(fr.max_knife_edge_nu, 4),
    )
    return fresnel_summary, itm_res.value, None


def _dump_link_envelope(envelope: LinkEvaluationEnvelope) -> Dict[str, Any]:
    """Serialize LinkEvaluationEnvelope while preserving explicit LinkBudgetResult null fields."""
    payload = envelope.model_dump(mode="json", exclude_unset=True)
    if envelope.link_budget is not None:
        payload["link_budget"] = envelope.link_budget.model_dump(mode="json")
    return payload


def _build_link_success_payload(
    dual_ctx: Optional[Tuple[str, str, str, Optional[str], float, RadioConfig, RadioConfig]],
    protocol_profile: str,
    season_profile: str,
    link: LinkBudgetResult,
    fresnel_summary: FresnelAnalysisSummary,
) -> Dict[str, Any]:
    """Assemble and serialize a successful LinkEvaluationEnvelope."""
    if not dual_ctx:
        return _dump_link_envelope(LinkEvaluationEnvelope(ok=True, link_budget=link, fresnel_analysis=fresnel_summary))
    return _dump_link_envelope(
        LinkEvaluationEnvelope(
            ok=True,
            evaluation_mode=dual_ctx[0],
            source_preset=dual_ctx[1],
            target_preset=dual_ctx[2],
            client_env=dual_ctx[3],
            client_env_loss_db=dual_ctx[4],
            protocol_profile=protocol_profile.strip().upper(),
            season_profile=season_profile.strip().upper(),
            link_budget=link,
            fresnel_analysis=fresnel_summary,
        )
    )


def evaluate_link_budget(
    source_lat: float,
    source_lon: float,
    source_elev_m: float,
    target_lat: float,
    target_lon: float,
    target_elev_m: float,
    frequency_mhz: float = 915.0,
    tx_power_dbm: float = 20.0,
    source_mast_m: float = 10.0,
    target_mast_m: float = 5.0,
    evaluation_mode: Optional[str] = None,
    source_preset: Optional[str] = None,
    target_preset: Optional[str] = None,
    client_env: Optional[str] = None,
    protocol_profile: str = "MESHTASTIC_LONGFAST",
    season_profile: str = "SUMMER_FOLIAGE",
    source_noise_penalty_db: float = 0.0,
    target_noise_penalty_db: float = 0.0,
) -> Dict[str, Any]:
    """Evaluate point-to-point Fresnel clearance and Longley-Rice ITM link budget offline."""
    is_dual = any(v is not None for v in (evaluation_mode, source_preset, target_preset, client_env)) or bool(
        source_noise_penalty_db or target_noise_penalty_db
    )
    dual_ctx = None
    if is_dual:
        dual_ctx, err = _resolve_dual_mode_radios(
            evaluation_mode, source_preset, target_preset, client_env, protocol_profile, season_profile
        )
        if err is not None:
            return err

    profile, prof_err = _build_transect_profile(
        (source_lat, source_lon, source_elev_m, source_mast_m),
        (target_lat, target_lon, target_elev_m, target_mast_m),
    )
    if prof_err is not None or profile is None:
        return prof_err or _link_error("PROFILE_ERROR", "Failed to generate elevation profile")

    src_radio, tgt_radio, client_env_loss_db = (
        (dual_ctx[5], dual_ctx[6], dual_ctx[4]) if dual_ctx else (None, None, 0.0)
    )
    fresnel_summary, link, model_err = _run_link_models(
        profile,
        (frequency_mhz, tx_power_dbm, is_dual),
        (src_radio, tgt_radio),
        (source_noise_penalty_db, target_noise_penalty_db, client_env_loss_db),
    )
    if model_err is not None or fresnel_summary is None or link is None:
        return model_err or _link_error("ITM_ERROR", "ITM link budget failed")

    return _build_link_success_payload(dual_ctx, protocol_profile, season_profile, link, fresnel_summary)


def inspect_site_feasibility(
    site_id: str,
    nearby_850_900mhz_erp_watts: float = 0.0,
) -> Dict[str, Any]:
    """Inspect a candidate site's co-location RF desense risk, ownership score, and hardware guidance."""
    target_site = _resolve_site_by_id(site_id)
    if target_site is None:
        return {
            "ok": False,
            "error": {
                "code": "SITE_NOT_FOUND",
                "message": f"Site ID '{site_id}' was not found in bundled regional fixtures.",
            },
        }

    emitters: List[EmitterSpec] = []
    if nearby_850_900mhz_erp_watts > 0.0:
        emitters.append(
            EmitterSpec(
                emitter_id=f"CO-LOC-{target_site.site_id}",
                location=Coordinate(
                    lat=target_site.location.lat + 0.0002,
                    lon=target_site.location.lon + 0.0002,
                    elevation_m=target_site.location.elevation_m,
                ),
                frequency_mhz=880.0,
                erp_watts=nearby_850_900mhz_erp_watts,
                service_type="cellular",
            )
        )

    score_res = score_site_viability(
        site=target_site,
        nearby_emitters=emitters,
    )
    if not score_res.ok or score_res.value is None:
        return {
            "ok": False,
            "error": {
                "code": score_res.error.code if score_res.error else "VIABILITY_SCORE_ERROR",
                "message": score_res.error.message if score_res.error else "Failed scoring site feasibility",
            },
        }

    viability = score_res.value
    return {
        "ok": True,
        "site_id": target_site.site_id,
        "name": target_site.name,
        "site_type": target_site.site_type.value,
        "viability": viability.model_dump(),
    }


def resolve_regulatory_domain(
    domain: Optional[str] = None,
    region: Optional[str] = None,
) -> RegulatoryDomain:
    """Resolve the active regulatory domain from an explicit enum value or region fallback."""
    if domain:
        try:
            return RegulatoryDomain(domain)
        except ValueError:
            detected_from_domain = detect_regulatory_domain(domain)
            if detected_from_domain != RegulatoryDomain.US_FCC_PART15 or not region:
                return detected_from_domain
            return detect_regulatory_domain(region)
    if region:
        return detect_regulatory_domain(region)
    return RegulatoryDomain.US_FCC_PART15


def advise_eirp(
    tx_power_dbm: float = 20.0,
    antenna_gain_dbi: float = 3.0,
    cable_loss_db: float = 0.0,
    frequency_mhz: float = 915.0,
    domain: Optional[str] = None,
    region: Optional[str] = None,
    transmission_mode: str = "omni_p2mp",
    bandwidth_khz: Optional[float] = None,
) -> Dict[str, Any]:
    """Evaluate transmitter conducted power and EIRP limits against FCC Part 15.247 / ISED RSS-247 rules."""
    try:
        mode_raw = (
            transmission_mode.value
            if isinstance(transmission_mode, TransmissionMode)
            else str(transmission_mode).strip().lower()
        )
        mode_enum = TransmissionMode(mode_raw)
    except ValueError as exc:
        return {
            "ok": False,
            "error": {
                "code": "INVALID_TRANSMISSION_MODE",
                "message": str(exc),
            },
        }

    try:
        bw_val: Optional[float] = None
        if bandwidth_khz is not None:
            bw_val = float(bandwidth_khz)
            if bw_val <= 0.0:
                raise ValueError(f"bandwidth_khz must be greater than 0, got {bandwidth_khz}")
        reg_domain = resolve_regulatory_domain(domain=domain, region=region)
        report = core_advise_eirp(
            tx_power_dbm=float(tx_power_dbm),
            antenna_gain_dbi=float(antenna_gain_dbi),
            cable_loss_db=float(cable_loss_db),
            frequency_mhz=float(frequency_mhz),
            domain=reg_domain,
            transmission_mode=mode_enum,
            bandwidth_khz=bw_val,
        )
    except (ValidationError, ValueError, TypeError) as exc:
        return {
            "ok": False,
            "error": {
                "code": "INVALID_EIRP_PARAMS",
                "message": str(exc),
            },
        }
    res = report.model_dump(mode="json")
    res["ok"] = True
    return res


def _compute_backbone_report(
    sites: Sequence[SiteCandidate],
    bounds: RegionalBounds,
    radio_config: RadioConfig,
    min_margin_db: float,
) -> Tuple[Optional[Any], Optional[Dict[str, Any]]]:
    """Compute composite viewshed and topology resilience report for selected sites."""
    elev_fn = _make_offline_elev_fn(bounds)
    cv = compute_composite_viewshed(
        list(sites),
        num_radials=8,
        direction="two_way",
        elevation_fn=elev_fn,
        radio_config=radio_config,
    )
    if not cv.ok or cv.value is None:
        return None, {
            "ok": False,
            "error": {
                "code": cv.error.code if cv.error else "VIEWSHED_ERROR",
                "message": cv.error.message if cv.error else "Failed composite viewshed",
            },
        }

    links = [
        (lnk.site_a_id, lnk.site_b_id, lnk.link_margin_db)
        for lnk in cv.value.intersite_backhaul_links
    ]
    rep_res = evaluate_topology_resilience(
        sites=list(sites),
        links=links,
        min_margin_db=float(min_margin_db),
    )
    if not rep_res.ok or rep_res.value is None:
        return None, {
            "ok": False,
            "error": {
                "code": rep_res.error.code if rep_res.error else "RESILIENCE_ERROR",
                "message": rep_res.error.message if rep_res.error else "Failed resilience evaluation",
            },
        }
    return rep_res.value, None


def evaluate_backbone_resilience(
    region: str = "vt_chittenden",
    site_ids: Optional[Sequence[str]] = None,
    min_margin_db: float = 0.0,
    channel_name: str = "LongFast",
    protocol_key: str = "MESHTASTIC_LONGFAST",
    hardware_id: str = "RAK4631_SOLAR",
) -> Dict[str, Any]:
    """Evaluate backbone topology SPOFs, bridge links, BOM, and Meshtastic channel slot."""
    bounds, sites = load_regional_fixtures(region)
    if site_ids:
        allowed = set(site_ids)
        sites = [s for s in sites if s.site_id in allowed]
    if not sites:
        return {
            "ok": False,
            "error": {"code": "EMPTY_TOPOLOGY", "message": "No candidate sites matched selection."},
        }

    rc_res = build_radio_config(hardware_id, protocol_key)
    if not rc_res.ok or rc_res.value is None:
        return {
            "ok": False,
            "error": {
                "code": rc_res.error.code if rc_res.error else "INVALID_CONFIG",
                "message": rc_res.error.message if rc_res.error else "Invalid radio configuration",
            },
        }

    report, err = _compute_backbone_report(sites, bounds, rc_res.value, min_margin_db)
    if err is not None or report is None:
        return err or {
            "ok": False,
            "error": {"code": "RESILIENCE_ERROR", "message": "Failed resilience evaluation"},
        }

    slot_res = compute_meshtastic_channel_slot(channel_name=channel_name, region_code="US")
    return {
        "ok": True,
        "region": region,
        "report": report.model_dump(mode="json"),
        "channel_slot": (
            slot_res.value.model_dump(mode="json")
            if (slot_res.ok and slot_res.value is not None)
            else None
        ),
    }


def compute_channel_slot(
    channel_name: str = "LongFast",
    region_code: str = "US",
    bandwidth_khz: float = 250.0,
    explicit_channel_num: int = 0,
) -> Dict[str, Any]:
    """Compute Meshtastic djb2 channel hash, 1-indexed frequency slot, and center frequency."""
    res = compute_meshtastic_channel_slot(
        channel_name=channel_name,
        region_code=region_code,
        bandwidth_khz=float(bandwidth_khz),
        explicit_channel_num=int(explicit_channel_num),
    )
    if not res.ok or res.value is None:
        return {
            "ok": False,
            "error": (
                res.error.model_dump(mode="json")
                if res.error
                else {
                    "code": "INVALID_CHANNEL_PARAMS",
                    "message": "Invalid channel parameters",
                }
            ),
        }
    return {"ok": True, **res.value.model_dump(mode="json")}


def snap_site_highpoint(
    lat: float,
    lon: float,
    radius_m: float = 500.0,
    step_m: float = 50.0,
) -> Dict[str, Any]:
    """Snap a candidate coordinate to the highest local terrain point within radius_m."""
    adapter = _build_offline_elevation_adapter(VT_CHITTENDEN_BOUNDS)

    def elev_fn(sample_lat: float, sample_lon: float) -> float:
        r = adapter.get_elevation_at(sample_lat, sample_lon)
        return (
            float(r.value)
            if (r.ok and r.value is not None)
            else float(_synthetic_vermont_elevation_fn(sample_lat, sample_lon))
        )

    origin = Coordinate(
        lat=float(lat),
        lon=float(lon),
        elevation_m=elev_fn(float(lat), float(lon)),
    )
    res = find_local_highpoint(
        origin=origin,
        elevation_fn=elev_fn,
        radius_m=float(radius_m),
        step_m=float(step_m),
    )
    if res.ok and res.value is not None:
        return {"ok": True, **res.value.model_dump(mode="json")}
    return {
        "ok": False,
        "error": (
            res.error.model_dump(mode="json")
            if res.error
            else {"code": "INVALID_SEARCH_GRID", "message": "Highpoint search failed"}
        ),
    }


def export_cot_bundle(
    region: str = "vt_chittenden",
    site_ids: Optional[Sequence[str]] = None,
    stale_minutes: int = 60,
) -> Dict[str, Any]:
    """Export regional candidate repeater sites as an ATAK Cursor-on-Target (CoT) 2.0 XML bundle."""
    _, sites = load_regional_fixtures(region)
    if site_ids:
        allowed = set(site_ids)
        sites = [s for s in sites if s.site_id in allowed]
    return {
        "ok": True,
        "region": region,
        "site_count": len(sites),
        "cot_xml": export_atak_cot_xml(sites, stale_minutes=int(stale_minutes)),
    }


def import_sites_csv(csv_text: str) -> Dict[str, Any]:
    """Parse and validate candidate repeater sites from bulk CSV text."""
    res = parse_bulk_sites_csv(csv_text)
    if res.ok and res.value is not None:
        return {
            "ok": True,
            "count": len(res.value),
            "sites": [s.model_dump(mode="json") for s in res.value],
        }
    return {
        "ok": False,
        "error": (
            res.error.model_dump(mode="json")
            if res.error
            else {"code": "INVALID_CSV_ROW", "message": "CSV import failed"}
        ),
    }


def _select_trunk_sites(sites: Sequence[SiteCandidate]) -> List[SiteCandidate]:
    """Select alpine mega-summits or fallback to the highest-elevation site."""
    trunk = [
        s
        for s in sites
        if classify_site_archetype(s) == SiteArchetype.ALPINE_MEGA_SUMMIT
    ]
    if trunk:
        return trunk
    return [max(sites, key=lambda s: (s.location.elevation_m, s.site_id))]


def _build_fabric_site_profiles(
    sites: Sequence[SiteCandidate],
    radio: RadioConfig,
    access_freq_mhz: float,
    backhaul_freq_mhz: float,
    directional_gain_dbi: float,
    vertical_sep_m: float,
) -> Dict[str, MultiInterfaceSiteProfile]:
    """Build dual-interface (access_infill + backhaul_bridge) profiles for all sites."""
    return {
        s.site_id: MultiInterfaceSiteProfile(
            site_id=s.site_id,
            interfaces=[
                RadioInterfaceSpec(
                    interface_id="access_infill",
                    tier=InterfaceTier.ACCESS_INFILL,
                    radio=radio.model_copy(update={"frequency_mhz": float(access_freq_mhz)}),
                    mast_mount_m=s.mast_height_m,
                    bridge_group="trunk",
                    protocol_family="Meshtastic",
                ),
                RadioInterfaceSpec(
                    interface_id="backhaul_bridge",
                    tier=InterfaceTier.BACKHAUL_BRIDGE,
                    radio=radio.model_copy(
                        update={
                            "frequency_mhz": float(backhaul_freq_mhz),
                            "antenna_gain_dbi": float(directional_gain_dbi),
                        }
                    ),
                    mast_mount_m=s.mast_height_m + float(vertical_sep_m),
                    bridge_group="trunk",
                    protocol_family="MeshCore",
                ),
            ],
        )
        for s in sites
    }


def _run_fabric_solve(
    bounds: RegionalBounds,
    sites: Sequence[SiteCandidate],
    radio: RadioConfig,
    solve_cfg: Tuple[float, float, float],
    freq_cfg: Tuple[float, float, float],
) -> Any:
    """Compute candidate viewsheds and run two-tier fabric optimization."""
    target_coverage, min_backhaul_margin_db, directional_gain_dbi = solve_cfg
    access_freq_mhz, backhaul_freq_mhz, vertical_sep_m = freq_cfg
    elev_fn = _make_offline_elev_fn(bounds)
    trunk = _select_trunk_sites(sites)
    trunk_ids = {s.site_id for s in trunk}
    infill = [s for s in sites if s.site_id not in trunk_ids]
    targets = generate_target_grid(bounds, lat_steps=4, lon_steps=4, elevation_fn=elev_fn).value or []
    viewsheds = [
        r.value
        for s in [*infill, *trunk]
        if (r := compute_viewshed(s, targets, elevation_fn=elev_fn, radio=radio)).ok
        and r.value is not None
    ]
    site_profiles = _build_fabric_site_profiles(
        sites, radio, access_freq_mhz, backhaul_freq_mhz, directional_gain_dbi, vertical_sep_m
    )
    return solve_two_tier_fabric(
        trunk,
        viewsheds,
        target_coverage_fraction=float(target_coverage),
        elevation_fn=elev_fn,
        min_backhaul_margin_db=float(min_backhaul_margin_db),
        directional_trunk_gain_dbi=float(directional_gain_dbi),
        site_profiles=site_profiles,
    )


def plan_tiered_rf_fabric(
    region: str = "vt_chittenden",
    target_coverage: float = 0.85,
    min_backhaul_margin_db: float = 6.0,
    directional_gain_dbi: float = 9.0,
    access_freq_mhz: float = 915.0,
    backhaul_freq_mhz: float = 906.875,
    vertical_sep_m: float = 3.0,
) -> Dict[str, Any]:
    """Plan a two-tier directional trunk and backhaul-viable valley infill RF fabric."""
    try:
        bounds, sites = load_regional_fixtures(region)
        if not sites:
            return {"ok": False, "error": {"code": "EMPTY_TOPOLOGY", "message": "No candidate sites matched selection."}}
        rc_res = build_radio_config("RAK4631_SOLAR", "MESHTASTIC_LONGFAST")
        if not rc_res.ok or rc_res.value is None:
            err = rc_res.error.model_dump(mode="json") if rc_res.error else {"code": "INVALID_CONFIG", "message": "Failed to build base radio configuration"}
            return {"ok": False, "error": err}
        res = _run_fabric_solve(
            bounds,
            sites,
            rc_res.value,
            (target_coverage, min_backhaul_margin_db, directional_gain_dbi),
            (access_freq_mhz, backhaul_freq_mhz, vertical_sep_m),
        )
    except (ValidationError, ValueError, TypeError, KeyError, OSError) as exc:
        return {"ok": False, "error": {"code": "FABRIC_PLAN_FAILED", "message": str(exc)}}

    if res.ok and res.value is not None:
        return {"ok": True, "region": region, "plan": res.value.model_dump(mode="json")}
    err = res.error.model_dump(mode="json") if res.error else {"code": "FABRIC_PLAN_FAILED", "message": "Two-tier fabric planning failed"}
    return {"ok": False, "error": err}


def _build_cosite_profile(
    site: SiteCandidate,
    access_freq_mhz: float,
    backhaul_freq_mhz: float,
    vertical_sep_m: float,
    filter_rejection_db: float,
    tx_power_dbm: float,
) -> MultiInterfaceSiteProfile:
    """Build a two-interface MultiInterfaceSiteProfile for co-site desense analysis."""
    return MultiInterfaceSiteProfile(
        site_id=site.site_id,
        interfaces=[
            RadioInterfaceSpec(
                interface_id="access_infill",
                tier=InterfaceTier.ACCESS_INFILL,
                radio=RadioConfig(frequency_mhz=float(access_freq_mhz), tx_power_dbm=float(tx_power_dbm)),
                mast_mount_m=site.mast_height_m,
                filter_rejection_db=float(filter_rejection_db),
            ),
            RadioInterfaceSpec(
                interface_id="backhaul_bridge",
                tier=InterfaceTier.BACKHAUL_BRIDGE,
                radio=RadioConfig(frequency_mhz=float(backhaul_freq_mhz), tx_power_dbm=float(tx_power_dbm)),
                mast_mount_m=site.mast_height_m + float(vertical_sep_m),
                filter_rejection_db=float(filter_rejection_db),
            ),
        ],
    )


def evaluate_site_cosite_desense(
    site_id: str,
    access_freq_mhz: float = 915.0,
    backhaul_freq_mhz: float = 906.875,
    vertical_sep_m: float = 3.0,
    filter_rejection_db: float = 0.0,
    tx_power_dbm: float = 22.0,
) -> Dict[str, Any]:
    """Evaluate pairwise co-site broadband noise desense and RX compression risk for a resolved site."""
    site = _resolve_site_by_id(site_id)
    if site is None:
        return {"ok": False, "error": {"code": "SITE_NOT_FOUND", "message": f"Site '{site_id}' was not found."}}

    try:
        profile = _build_cosite_profile(
            site, access_freq_mhz, backhaul_freq_mhz, vertical_sep_m, filter_rejection_db, tx_power_dbm
        )
        pairs = evaluate_cosite_desense(site, profile)
    except (ValidationError, ValueError, TypeError) as exc:
        return {"ok": False, "error": {"code": "INVALID_COSITE_INPUT", "message": str(exc)}}

    return {
        "ok": True,
        "site_id": site.site_id,
        "site_name": site.name,
        "blocking_count": sum(1 for p in pairs if p.blocking_risk),
        "pairs": [p.model_dump(mode="json") for p in pairs],
    }


__all__ = [
    "FCC_ASR_FIXTURE",
    "FIXTURES_DIR",
    "VERMONT_STATE_BOUNDS",
    "VT_CHITTENDEN_BOUNDS",
    "VT_CHITTENDEN_FIXTURE",
    "VT_VCGI_FIXTURE",
    "_build_offline_elevation_adapter",
    "_resolve_site_by_id",
    "advise_eirp",
    "build_offline_elevation_adapter",
    "compute_channel_slot",
    "evaluate_backbone_resilience",
    "evaluate_link_budget",
    "evaluate_site_cosite_desense",
    "export_cot_bundle",
    "import_sites_csv",
    "inspect_site_feasibility",
    "load_regional_fixtures",
    "plan_tiered_rf_fabric",
    "resolve_regulatory_domain",
    "scout_repeater_sites",
    "snap_site_highpoint",
]
