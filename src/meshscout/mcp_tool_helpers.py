"""Layer 3 helper handlers for MeshScout MCP tools, resources, and prompts.

Implements domain resolution, payload formatting, living-mesh state dispatch,
resource loading, and prompt rendering outside `meshscout.core` (preserving the
Day-0 core AST capability invariant) and free of Layer 4 imports.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from meshscout import commands
from meshscout.adapters.geodata import VERMONT_REFERENCE_TOWNS_DATA
from meshscout.adapters.mqtt import (
    analyze_unobserved_areas,
    ingest_mqtt_packets,
    load_mqtt_fixture,
)
from meshscout.adapters.pack_client import PackClient
from meshscout.adapters.vt_counties import (
    VT_14_COUNTIES_FIXTURE,
    list_vermont_counties,
    load_county_candidates,
)
from meshscout.core.archetypes import (
    COMMUNITY_SITE_ARCHETYPES,
    SiteArchetype,
    classify_site_archetype,
    get_archetype_recommendation,
)
from meshscout.core.contracts import Coordinate, RegionalBounds
from meshscout.core.fresnel import analyze_fresnel_clearance, haversine_distance_km
from meshscout.core.packs import list_installed_packs as core_list_installed_packs
from meshscout.core.presets import (
    CLIENT_ENVIRONMENT_PROFILES,
    HARDWARE_PRESETS,
    PROTOCOL_PROFILES,
    SITE_NOISE_PENALTIES_DB,
    build_radio_config,
)
from meshscout.core.provisioning import ProvisioningTarget, generate_site_provisioning
from meshscout.core.registry import (
    DeploymentStatus,
    LivingMeshRegistry,
    evaluate_home_node_reach,
)
from meshscout.core.regulatory import RegulatoryDomain
from meshscout.core.scorer import score_site_viability
from meshscout.core.solar import (
    BatteryChemistry,
    SolarSetup,
    simulate_winter_battery_survival,
)
from meshscout.core.telemetry import calibrate_ground_truth_clutter, parse_wardrive_log
from meshscout.core.tower_registry import UnifiedTowerRegistry
from meshscout.core.traffic import (
    advise_node_role,
    compute_lora_airtime_ms,
    forecast_channel_utilization,
    recommend_summit_backhaul,
)
from meshscout.core.viewshed import _synthetic_vermont_elevation_fn
from meshscout.reporting import generate_landowner_pitch_html

logger = logging.getLogger(__name__)

DEFAULT_PACK_ATTRIBUTIONS: Dict[str, str] = {
    "fcc_asr": "FCC Antenna Structure Registration (Public Domain)",
    "ised_sms": "ISED TAFL (Open Government Licence - Canada 2.0)",
    "civic_osm": "© OpenStreetMap contributors (ODbL 1.0)",
}

_CHEM_ALIASES: Dict[str, BatteryChemistry] = {
    "lto": BatteryChemistry.LTO,
    "lifepo4": BatteryChemistry.LIFEPO4,
    "sodium_ion": BatteryChemistry.SODIUM_ION,
    "sodium-ion": BatteryChemistry.SODIUM_ION,
    "agm": BatteryChemistry.LEAD_ACID_AGM,
    "lead_acid": BatteryChemistry.LEAD_ACID_AGM,
    "lead-acid": BatteryChemistry.LEAD_ACID_AGM,
}

_LIVING_MESH_OPTION_KEYS: frozenset[str] = frozenset({
    "home_lat",
    "home_lon",
    "home_name",
    "home_elev_m",
    "home_height_agl_m",
    "client_preset",
    "client_env",
    "protocol_profile",
    "season_profile",
    "pack_json",
    "pack",
})


def _err_payload(code: str, message: str) -> Dict[str, Any]:
    """Build a structured MCP failure response dictionary."""
    return {"ok": False, "error": {"code": code, "message": message}}


def resolve_regulatory_domain(
    domain: Optional[str] = None,
    region: Optional[str] = None,
) -> RegulatoryDomain:
    """Resolve regulatory domain from explicit enum/code string or region identifier."""
    return commands.resolve_regulatory_domain(domain=domain, region=region)


def build_region_packs_payload(
    installed: List[Dict[str, Any]],
    available: List[Dict[str, Any]],
    manifest_error: Optional[str] = None,
) -> Dict[str, Any]:
    """Assemble standardized MCP response dictionary for regional data packs."""
    return {
        "ok": True,
        "installed": installed,
        "installed_count": len(installed),
        "available": available,
        "manifest_error": manifest_error,
        "attributions": dict(DEFAULT_PACK_ATTRIBUTIONS),
    }


def advise_eirp(
    tx_power_dbm: float,
    antenna_gain_dbi: float,
    cable_loss_db: float = 0.0,
    frequency_mhz: float = 915.0,
    domain: Optional[str] = None,
    region: Optional[str] = None,
) -> Dict[str, Any]:
    """Evaluate transmitter conducted power and EIRP limits against FCC Part 15.247 / ISED RSS-247 rules."""
    return commands.advise_eirp(
        tx_power_dbm=tx_power_dbm,
        antenna_gain_dbi=antenna_gain_dbi,
        cable_loss_db=cable_loss_db,
        frequency_mhz=frequency_mhz,
        domain=domain,
        region=region,
    )


def list_region_packs(
    db_path: Optional[str] = None,
    include_available: bool = False,
) -> Dict[str, Any]:
    """List installed and available regional tower data packs with provenance and licensing metadata."""
    with UnifiedTowerRegistry(db_path=db_path) as reg:
        installed = core_list_installed_packs(reg)

    available: List[Dict[str, Any]] = []
    manifest_error: Optional[str] = None
    if include_available:
        try:
            client = PackClient()
            avail_res = client.list_available_packs()
            if avail_res.ok and avail_res.value is not None:
                available = [p.model_dump(mode="json") for p in avail_res.value]
            else:
                manifest_error = (
                    avail_res.error.message
                    if avail_res.error
                    else "Failed to retrieve manifest"
                )
        except (OSError, ValueError, RuntimeError) as exc:
            manifest_error = str(exc)

    return build_region_packs_payload(
        installed=installed,
        available=available,
        manifest_error=manifest_error,
    )


def advise_node_role_and_airtime(
    site_id: str,
    exposed_population: int = 5000,
    overlapping_router_count: int = 0,
    protocol_family: str = "Meshtastic",
) -> Dict[str, Any]:
    """Evaluate operational role recommendation, LoRa airtime, and channel utilization forecast."""
    target_site = commands._resolve_site_by_id(site_id)
    if target_site is None:
        return _err_payload(
            "SITE_NOT_FOUND",
            f"Site ID '{site_id}' was not found in bundled regional fixtures.",
        )

    rec = advise_node_role(
        site=target_site,
        exposed_population=exposed_population,
        overlapping_router_count=overlapping_router_count,
        protocol_family=protocol_family,
    )
    sf = 9 if rec.recommended_preset == "MediumFast" else 11
    airtime = compute_lora_airtime_ms(payload_bytes=32, sf=sf, bw_hz=250000.0)
    forecast = forecast_channel_utilization(
        exposed_population=exposed_population,
        airtime_ms=airtime.total_airtime_ms,
        hop_limit=rec.recommended_hop_limit,
    )

    arch = classify_site_archetype(target_site, exposed_population=exposed_population)
    arch_guidance = get_archetype_recommendation(arch, protocol_family=protocol_family)
    resp: Dict[str, Any] = {
        "ok": True,
        "site_id": target_site.site_id,
        "site_name": target_site.name,
        "site_archetype": arch.value,
        "recommendation": rec.model_dump(mode="json"),
        "archetype_guidance": arch_guidance,
        "airtime": airtime.model_dump(mode="json"),
        "forecast": forecast.model_dump(mode="json"),
    }
    if arch == SiteArchetype.ALPINE_MEGA_SUMMIT:
        resp["anti_pattern_warning"] = (
            "CRITICAL: High mountain summit qualifies as Tier 1 Alpine Mega-Summit. "
            "Do NOT deploy as a naive single-radio co-channel repeater on the public channel. "
            "Deploy a Dual-Radio Split-Channel Bridge (with 3.0m vertical mast isolation) or native "
            "Layer 3 cryptographic routing (MeshCore / Reticulum) to prevent catastrophic co-channel ping-pong loops."
        )
    return resp


def _measure_backhaul_path(source_cand: Any, target_cand: Any) -> Tuple[float, bool]:
    """Compute summit-to-summit distance in km and Fresnel line-of-sight status."""
    bounds = RegionalBounds(
        name="Backhaul_Link_Bounds",
        min_lat=max(-90.0, min(source_cand.location.lat, target_cand.location.lat) - 0.05),
        max_lat=min(90.0, max(source_cand.location.lat, target_cand.location.lat) + 0.05),
        min_lon=max(-180.0, min(source_cand.location.lon, target_cand.location.lon) - 0.05),
        max_lon=min(180.0, max(source_cand.location.lon, target_cand.location.lon) + 0.05),
    )
    elev_adapter = commands._build_offline_elevation_adapter(bounds=bounds)
    prof_res = elev_adapter.get_elevation_profile(
        source=source_cand,
        target=target_cand,
        num_samples=25,
    )
    if prof_res.ok and prof_res.value is not None:
        fresnel_res = analyze_fresnel_clearance(profile=prof_res.value, frequency_mhz=915.0)
        has_los = (
            fresnel_res.value.has_line_of_sight
            if (fresnel_res.ok and fresnel_res.value is not None)
            else True
        )
        return prof_res.value.distance_km, has_los
    return haversine_distance_km(source_cand.location, target_cand.location), True


def _enrich_backhaul_recommendation(
    rec_dump: Dict[str, Any],
    is_mega_summit: bool,
) -> Dict[str, Any]:
    """Annotate backhaul recommendation dictionary with split-horizon summit safeguards."""
    if is_mega_summit:
        rec_dump["community_validated_architecture"] = "dual_radio_split_channel_bridge"
        rec_dump["anti_pattern_warning"] = (
            "CRITICAL: Elevated line-of-sight summit. Do NOT operate a single-radio co-channel repeater. "
            "Hardware dual-radio bridge or native Layer 3 split-horizon routing is required."
        )
        rec_dump["split_horizon_required"] = True
    else:
        rec_dump["community_validated_architecture"] = "single_radio_infill_repeater"
        rec_dump["anti_pattern_warning"] = None
        rec_dump["split_horizon_required"] = False
    return rec_dump


def recommend_backhaul_architecture(
    source_site_id: str,
    target_site_id: str,
    channel_utilization_pct: float = 10.0,
    protocol_family: str = "Meshtastic",
) -> Dict[str, Any]:
    """Recommend summit-to-summit backhaul architecture and RF decoupling parameters."""
    source_cand = commands._resolve_site_by_id(source_site_id)
    if source_cand is None:
        return _err_payload(
            "SITE_NOT_FOUND",
            f"Source site ID '{source_site_id}' was not found in regional fixtures.",
        )

    target_cand = commands._resolve_site_by_id(target_site_id)
    if target_cand is None:
        return _err_payload(
            "SITE_NOT_FOUND",
            f"Target site ID '{target_site_id}' was not found in regional fixtures.",
        )

    dist_km, has_los = _measure_backhaul_path(source_cand, target_cand)
    rec = recommend_summit_backhaul(
        site_a=source_cand,
        site_b=target_cand,
        distance_km=dist_km,
        line_of_sight=has_los,
        channel_utilization_pct=channel_utilization_pct,
    )

    source_arch = classify_site_archetype(source_cand)
    target_arch = classify_site_archetype(target_cand)
    is_mega = SiteArchetype.ALPINE_MEGA_SUMMIT in (source_arch, target_arch)
    guidance_arch = SiteArchetype.ALPINE_MEGA_SUMMIT if is_mega else source_arch
    rec_dump = _enrich_backhaul_recommendation(rec.model_dump(mode="json"), is_mega)

    return {
        "ok": True,
        "source_site_id": source_cand.site_id,
        "source_archetype": source_arch.value,
        "target_site_id": target_cand.site_id,
        "target_archetype": target_arch.value,
        "distance_km": round(dist_km, 2),
        "has_line_of_sight": has_los,
        "recommendation": rec_dump,
        "archetype_guidance": get_archetype_recommendation(
            guidance_arch,
            protocol_family=protocol_family,
        ),
    }


def provision_node_radio(
    site_id: str,
    target: str = "meshtastic",
    channel_name: str = "MeshScout",
    psk_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate multi-protocol provisioning configuration and pure-Python SVG QR code."""
    try:
        prov_target = ProvisioningTarget(target.strip().lower())
    except ValueError:
        return _err_payload(
            "INVALID_TARGET",
            f"Unsupported provisioning target '{target}'. Must be one of: meshtastic, meshcore, reticulum.",
        )

    site = commands._resolve_site_by_id(site_id)
    if site is None:
        return _err_payload(
            "SITE_NOT_FOUND",
            f"Site ID '{site_id}' was not found in regional fixtures.",
        )

    try:
        bundle = generate_site_provisioning(
            site=site,
            target=prov_target,
            channel_name=channel_name,
            psk_override=psk_override,
        )
    except (ValueError, TypeError, RuntimeError) as exc:
        return _err_payload(
            "PROVISIONING_ERROR",
            f"Failed generating radio provisioning for site '{site_id}': {exc}",
        )

    return {
        "ok": True,
        "site_id": site.site_id,
        "site_name": site.name,
        "target": bundle.target.value,
        "channel_name": bundle.channel_name,
        "frequency_mhz": bundle.frequency_mhz,
        "bandwidth_khz": bundle.bandwidth_khz,
        "spreading_factor": bundle.spreading_factor,
        "raw_url_or_text": bundle.raw_url_or_text,
        "cli_commands": bundle.cli_commands,
        "inline_svg_qr": bundle.inline_svg_qr,
    }


def _resolve_solar_target_coord(
    site_id: Optional[str],
    lat: Optional[float],
    lon: Optional[float],
) -> Tuple[Optional[Coordinate], Optional[str], Optional[Dict[str, Any]]]:
    """Resolve solar simulation target coordinates from site_id or explicit lat/lon."""
    if site_id:
        site = commands._resolve_site_by_id(site_id)
        if site is None:
            return None, None, _err_payload(
                "SITE_NOT_FOUND",
                f"Site ID '{site_id}' was not found in regional fixtures.",
            )
        return site.location, site.name, None

    if lat is not None and lon is not None:
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            return None, None, _err_payload(
                "INVALID_COORDINATES",
                f"Invalid latitude ({lat}) or longitude ({lon}).",
            )
        return Coordinate(lat=lat, lon=lon, elevation_m=0.0), None, None

    return None, None, _err_payload(
        "MISSING_COORDINATES",
        "Either site_id or both lat and lon must be provided.",
    )


def _build_validated_solar_setup(
    panel_watts: float,
    battery_chemistry: str,
    battery_capacity_wh: float,
    radio_power_mw: float,
    consecutive_cloudy_days: int,
) -> Tuple[Optional[SolarSetup], Optional[Dict[str, Any]]]:
    """Validate solar/battery numeric parameters and construct a SolarSetup contract."""
    chem = _CHEM_ALIASES.get(battery_chemistry.strip().lower())
    if chem is None:
        return None, _err_payload(
            "INVALID_BATTERY_CHEMISTRY",
            f"Unsupported battery chemistry '{battery_chemistry}'. Allowed: lto, lifepo4, sodium_ion, agm.",
        )
    if panel_watts <= 0.0:
        return None, _err_payload(
            "INVALID_PANEL_WATTS",
            f"panel_watts must be strictly positive, got {panel_watts}",
        )
    if battery_capacity_wh <= 0.0:
        return None, _err_payload(
            "INVALID_BATTERY_CAPACITY",
            f"battery_capacity_wh must be strictly positive, got {battery_capacity_wh}",
        )
    if radio_power_mw <= 0.0:
        return None, _err_payload(
            "INVALID_RADIO_POWER",
            f"radio_power_mw must be strictly positive, got {radio_power_mw}",
        )
    if consecutive_cloudy_days < 0 or consecutive_cloudy_days > 30:
        return None, _err_payload(
            "INVALID_CLOUDY_DAYS",
            f"consecutive_cloudy_days must be between 0 and 30, got {consecutive_cloudy_days}",
        )
    return (
        SolarSetup(
            panel_watts=panel_watts,
            battery_chemistry=chem,
            battery_capacity_wh=battery_capacity_wh,
            radio_power_mw=radio_power_mw,
        ),
        None,
    )


def simulate_winter_solar_survival(
    site_id: Optional[str] = None,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    panel_watts: float = 10.0,
    battery_chemistry: str = "lto",
    battery_capacity_wh: float = 24.0,
    **options: Any,
) -> Dict[str, Any]:
    """Simulate mountaintop winter solstice solar irradiance and sub-zero battery survival."""
    radio_power_mw = float(options.pop("radio_power_mw", 45.0))
    consecutive_cloudy_days = int(options.pop("consecutive_cloudy_days", 5))
    if options:
        raise TypeError(f"Unexpected keyword arguments: {sorted(options)}")

    coord, resolved_name, coord_err = _resolve_solar_target_coord(site_id, lat, lon)
    if coord_err is not None or coord is None:
        return coord_err or _err_payload("MISSING_COORDINATES", "Missing coordinates")

    setup, setup_err = _build_validated_solar_setup(
        panel_watts,
        battery_chemistry,
        battery_capacity_wh,
        radio_power_mw,
        consecutive_cloudy_days,
    )
    if setup_err is not None or setup is None:
        return setup_err or _err_payload("SIMULATION_FAILED", "Invalid solar setup")

    sim_res = simulate_winter_battery_survival(
        coord=coord,
        setup=setup,
        consecutive_cloudy_days=consecutive_cloudy_days,
    )
    if not sim_res.ok or sim_res.value is None:
        return _err_payload(
            sim_res.error.code if sim_res.error else "SIMULATION_FAILED",
            sim_res.error.message if sim_res.error else "Simulation failed",
        )

    return {
        "ok": True,
        "site_id": site_id,
        "site_name": resolved_name,
        **sim_res.value.model_dump(mode="json"),
    }


def _load_gap_heard_nodes(
    use_fixture: bool,
    custom_json_or_ndjson: Optional[str],
) -> Tuple[Optional[List[Any]], Optional[Dict[str, Any]]]:
    """Load heard MQTT telemetry nodes from custom JSON/NDJSON or bundled regional fixture."""
    if custom_json_or_ndjson and custom_json_or_ndjson.strip():
        ingest_res = ingest_mqtt_packets(custom_json_or_ndjson, apply_privacy_fuzz=True)
        if not ingest_res.ok or ingest_res.value is None:
            return None, _err_payload(
                ingest_res.error.code if ingest_res.error else "INGESTION_FAILED",
                ingest_res.error.message if ingest_res.error else "Failed to parse custom MQTT packets",
            )
        return ingest_res.value, None

    if not use_fixture:
        return [], None

    fix_path = commands.FIXTURES_DIR / "vt_mqtt_live_sample.json"
    if not fix_path.exists():
        return None, _err_payload("FIXTURE_NOT_FOUND", f"MQTT fixture not found at {fix_path}")

    load_res = load_mqtt_fixture(fix_path, apply_privacy_fuzz=True)
    if not load_res.ok or load_res.value is None:
        return None, _err_payload(
            load_res.error.code if load_res.error else "LOAD_FAILED",
            load_res.error.message if load_res.error else "Failed to load MQTT fixture",
        )
    return load_res.value, None


def _load_statewide_gap_candidates() -> List[Any]:
    """Gather deduplicated statewide and county repeater candidates for gap ranking."""
    _, candidates = commands.load_regional_fixtures("vt_statewide")
    try:
        c_res = load_county_candidates("all")
        if c_res.ok and c_res.value:
            cand_map = {c.site_id: c for c in candidates}
            for item in c_res.value:
                cand_map.setdefault(item.site_id, item)
            return list(cand_map.values())
    except (OSError, ValueError, ImportError, LookupError) as exc:
        logger.debug("Skipping county candidate fixture overlay: %s", exc)
    return candidates


def analyze_mesh_coverage_gaps(
    coverage_radius_km: float = 8.0,
    use_fixture: bool = True,
    custom_json_or_ndjson: Optional[str] = None,
) -> Dict[str, Any]:
    """Analyze mesh coverage gaps comparing heard MQTT nodes against municipal reference towns."""
    if coverage_radius_km <= 0.0:
        return _err_payload(
            "INVALID_COVERAGE_RADIUS",
            f"coverage_radius_km must be strictly positive, got {coverage_radius_km}",
        )

    heard_nodes, load_err = _load_gap_heard_nodes(use_fixture, custom_json_or_ndjson)
    if load_err is not None or heard_nodes is None:
        return load_err or _err_payload("LOAD_FAILED", "Failed loading heard nodes")

    gap_res = analyze_unobserved_areas(
        heard_nodes=heard_nodes,
        registry_active_nodes=[],
        candidate_sites=_load_statewide_gap_candidates(),
        reference_towns=VERMONT_REFERENCE_TOWNS_DATA,
        coverage_radius_km=coverage_radius_km,
    )
    if not gap_res.ok or gap_res.value is None:
        return _err_payload(
            gap_res.error.code if gap_res.error else "ANALYSIS_FAILED",
            gap_res.error.message if gap_res.error else "Gap analysis failed",
        )

    return {
        "ok": True,
        "coverage_radius_km": coverage_radius_km,
        "heard_nodes_count": len(heard_nodes),
        **gap_res.value.model_dump(mode="json"),
    }


def _load_wardrive_packets(
    raw_log: Optional[str],
    format_hint: str,
    use_fixture: bool,
) -> Tuple[Optional[List[Any]], Optional[Dict[str, Any]]]:
    """Parse wardriving telemetry packets from inline log text or bundled sample fixture."""
    if raw_log and raw_log.strip():
        parse_res = parse_wardrive_log(raw_log, format_hint=format_hint)
        if not parse_res.ok or not parse_res.value:
            return None, _err_payload(
                parse_res.error.code if parse_res.error else "PARSE_ERROR",
                parse_res.error.message if parse_res.error else "Failed to parse wardriving telemetry log",
            )
        return parse_res.value, None

    if not use_fixture:
        return None, _err_payload(
            "NO_TELEMETRY_LOG",
            "Either raw_log must be provided or use_fixture must be True.",
        )

    fixture_path = commands.FIXTURES_DIR / "wardriving_sample.json"
    if not fixture_path.exists():
        return None, _err_payload(
            "FIXTURE_NOT_FOUND",
            f"Wardriving fixture sample not found at {fixture_path}",
        )
    try:
        raw_text = fixture_path.read_text(encoding="utf-8")
    except OSError as exc:
        return None, _err_payload("IO_ERROR", f"Failed reading wardriving fixture: {exc}")

    parse_res = parse_wardrive_log(raw_text, format_hint="json")
    if not parse_res.ok or not parse_res.value:
        return None, _err_payload(
            parse_res.error.code if parse_res.error else "PARSE_ERROR",
            parse_res.error.message if parse_res.error else "Failed parsing wardriving fixture",
        )
    return parse_res.value, None


def calibrate_empirical_clutter(
    transmitter_site_id: str,
    raw_log: Optional[str] = None,
    format_hint: str = "auto",
    use_fixture: bool = True,
) -> Dict[str, Any]:
    """Ingest wardrive telemetry and calibrate ITM propagation and clutter loss in dB/km."""
    site = commands._resolve_site_by_id(transmitter_site_id)
    if site is None:
        return _err_payload(
            "SITE_NOT_FOUND",
            f"Transmitter site ID '{transmitter_site_id}' was not found in regional fixtures.",
        )

    packets, pkt_err = _load_wardrive_packets(raw_log, format_hint, use_fixture)
    if pkt_err is not None or packets is None:
        return pkt_err or _err_payload("PARSE_ERROR", "Failed loading wardrive packets")

    calib_res = calibrate_ground_truth_clutter(
        packets=packets,
        transmitter_site=site,
        elevation_fn=_synthetic_vermont_elevation_fn,
    )
    if not calib_res.ok or calib_res.value is None:
        return _err_payload(
            calib_res.error.code if calib_res.error else "CALIBRATION_FAILED",
            calib_res.error.message if calib_res.error else "Clutter calibration failed",
        )

    return {
        "ok": True,
        "transmitter_site_id": site.site_id,
        "transmitter_site_name": site.name,
        **calib_res.value.model_dump(mode="json"),
    }


def generate_landowner_brief(
    site_id: str,
    contact_org: str = "Vermont Community Emergency Mesh Initiative",
) -> Dict[str, Any]:
    """Generate a printable 1-page civic landowner host brief and reassurance pitch HTML."""
    site = commands._resolve_site_by_id(site_id)
    if site is None:
        return _err_payload(
            "SITE_NOT_FOUND",
            f"Site ID '{site_id}' was not found in regional fixtures.",
        )

    score_res = score_site_viability(site)
    viability = score_res.value if (score_res.ok and score_res.value) else None
    html_brief = generate_landowner_pitch_html(
        site=site,
        viability=viability,
        contact_org=contact_org,
    )
    return {
        "ok": True,
        "site_id": site.site_id,
        "site_name": site.name,
        "site_type": site.site_type.value,
        "contact_org": contact_org,
        "composite_score": viability.composite_score if viability else None,
        "desense_risk": viability.desense_risk.value if viability else None,
        "requires_cavity_filter": viability.requires_cavity_filter if viability else None,
        "html_brief": html_brief,
    }


def _resolve_mcp_field_kit_dir(output_dir: Optional[str]) -> Path:
    """Resolve and confine MCP field-kit output_dir to approved staging roots."""
    from meshscout.adapters.drives import list_removable_drives

    default_dir = Path.home() / ".meshscout" / "field-kit"
    if not output_dir:
        return default_dir

    candidate = Path(output_dir).resolve()
    approved_roots = [default_dir.resolve()]
    for drv in list_removable_drives():
        if drv.get("path"):
            approved_roots.append(Path(drv["path"]).resolve())

    if not any(candidate.is_relative_to(root) for root in approved_roots):
        raise ValueError(
            "output_dir must reside under ~/.meshscout/field-kit or a mounted removable drive."
        )
    return candidate


def stage_offline_field_kit(
    state: str = "VT",
    output_dir: Optional[str] = None,
    buffer_km: float = 20.0,
    min_zoom: int = 7,
    max_zoom: int = 12,
    **options: Any,
) -> Dict[str, Any]:
    """Stage a turnkey offline cartography field kit or calculate dry-run storage estimates."""
    from meshscout.core.staging import stage_offline_region

    include_dem = bool(options.pop("include_dem", True))
    dry_run = bool(options.pop("dry_run", True))
    if options:
        raise TypeError(f"Unexpected keyword arguments: {sorted(options)}")

    if min_zoom < 0 or max_zoom > 18 or min_zoom > max_zoom:
        return {"ok": False, "error": "Invalid zoom range (must satisfy 0 <= min_zoom <= max_zoom <= 18)"}
    try:
        out_dir = _resolve_mcp_field_kit_dir(output_dir)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    res = stage_offline_region(
        state_code=state,
        output_dir=out_dir,
        buffer_km=buffer_km,
        min_zoom=min_zoom,
        max_zoom=max_zoom,
        include_dem=include_dem,
        dry_run=dry_run,
    )
    if not res.ok:
        return {"ok": False, "error": res.error or "Failed to stage field kit"}
    return {
        "ok": True,
        "dry_run": dry_run,
        "summary": res.value,
        "output_dir": str(out_dir),
    }


def _parse_deployment_status(
    raw_status: str,
) -> Tuple[Optional[DeploymentStatus], Optional[Dict[str, Any]]]:
    """Validate and parse DeploymentStatus enum token."""
    try:
        return DeploymentStatus(raw_status.strip().lower()), None
    except ValueError:
        return None, _err_payload(
            "INVALID_STATUS",
            (
                f"Invalid deployment status: '{raw_status}'. "
                "Valid statuses: candidate, testing, active_on_air, blocked, dismantled"
            ),
        )


def _mesh_action_list(registry: LivingMeshRegistry, params: Dict[str, Any]) -> Dict[str, Any]:
    """List registered living-mesh nodes with optional DeploymentStatus filter."""
    dep_status = None
    raw_status = params.get("status")
    if raw_status:
        dep_status, status_err = _parse_deployment_status(str(raw_status))
        if status_err is not None:
            return status_err

    nodes = registry.list_nodes(status=dep_status)
    return {
        "ok": True,
        "action": "list",
        "filter_status": dep_status.value if dep_status else None,
        "total_nodes": len(nodes),
        "nodes": [n.model_dump(mode="json") for n in nodes],
    }


def _mesh_action_update_status(
    registry: LivingMeshRegistry,
    params: Dict[str, Any],
) -> Dict[str, Any]:
    """Update a node's deployment lifecycle status, auto-seeding regional fixtures if needed."""
    site_id = params.get("site_id")
    if not site_id:
        return _err_payload("MISSING_SITE_ID", "site_id is required for update_status action.")
    raw_status = params.get("status")
    if not raw_status:
        return _err_payload("MISSING_STATUS", "status is required for update_status action.")

    dep_status, status_err = _parse_deployment_status(str(raw_status))
    if status_err is not None or dep_status is None:
        return status_err or _err_payload("INVALID_STATUS", "Invalid deployment status")

    notes = params.get("notes")
    res = registry.update_node_status(site_id=site_id, status=dep_status, notes=notes)
    if not res.ok and res.error and res.error.code == "NODE_NOT_FOUND":
        cand = commands._resolve_site_by_id(site_id)
        if cand is not None:
            registry.seed_candidates([cand])
            res = registry.update_node_status(site_id=site_id, status=dep_status, notes=notes)

    if not res.ok or res.value is None:
        return _err_payload(
            res.error.code if res.error else "UPDATE_FAILED",
            res.error.message if res.error else f"Failed to update status for site '{site_id}'",
        )
    return {"ok": True, "action": "update_status", "node": res.value.model_dump(mode="json")}


def _mesh_action_set_home(registry: LivingMeshRegistry, params: Dict[str, Any]) -> Dict[str, Any]:
    """Persist operator home node coordinates and friendly label."""
    prefs = registry.get_preferences()
    if params.get("home_lat") is not None:
        prefs.home_lat = float(params["home_lat"])
        prefs.last_lat = float(params["home_lat"])
    if params.get("home_lon") is not None:
        prefs.home_lon = float(params["home_lon"])
        prefs.last_lon = float(params["home_lon"])
    if params.get("home_name") is not None:
        prefs.home_name = str(params["home_name"])
    saved = registry.save_preferences(prefs)
    return {"ok": True, "action": "set_home", "preferences": saved.model_dump(mode="json")}


def _mesh_action_get_preferences(
    registry: LivingMeshRegistry,
    _params: Dict[str, Any],
) -> Dict[str, Any]:
    """Retrieve persisted operator workspace preferences."""
    prefs = registry.get_preferences()
    return {"ok": True, "action": "get_preferences", "preferences": prefs.model_dump(mode="json")}


def _mesh_action_reconcile_dismantled(
    registry: LivingMeshRegistry,
    _params: Dict[str, Any],
) -> Dict[str, Any]:
    """Mark living-mesh sites dismantled in FCC ASR records."""
    from meshscout.adapters.fcc_asr import extract_dismantled_site_ids

    dismantled_ids = extract_dismantled_site_ids()
    count = registry.reconcile_dismantled_sites(dismantled_ids)
    return {"ok": True, "reconciled_count": count, "dismantled_ids": dismantled_ids}


def _mesh_action_export_pack(
    registry: LivingMeshRegistry,
    _params: Dict[str, Any],
) -> Dict[str, Any]:
    """Export privacy-fuzzed living-mesh snapshot pack."""
    return {"ok": True, "pack": registry.export_snapshot(fuzz_private_nodes=True)}


def _mesh_action_import_pack(
    registry: LivingMeshRegistry,
    params: Dict[str, Any],
) -> Dict[str, Any]:
    """Import a mesh snapshot dictionary or JSON string into the living-mesh registry."""
    target_pack = params.get("pack")
    pack_json = params.get("pack_json")
    if target_pack is None and pack_json:
        try:
            target_pack = json.loads(pack_json)
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            return _err_payload("INVALID_PACK_JSON", f"Failed to parse pack_json: {exc}")

    if target_pack is None:
        return _err_payload(
            "MISSING_PACK",
            "pack or pack_json is required for import_pack action.",
        )

    res = registry.import_snapshot(target_pack)
    if not res.ok:
        return _err_payload(
            res.error.code if res.error else "IMPORT_FAILED",
            res.error.message if res.error else "Failed to import mesh pack snapshot",
        )
    return {"ok": True, "imported_count": res.value}


def _resolve_reach_coord(
    prefs: Any,
    params: Dict[str, Any],
) -> Tuple[Optional[Coordinate], Optional[Dict[str, Any]]]:
    """Validate and resolve client Coordinate (lat, lon, elevation_m) from params and prefs."""
    raw_lat = params.get("home_lat")
    raw_lon = params.get("home_lon")
    lat = float(raw_lat) if raw_lat is not None else prefs.home_lat
    lon = float(raw_lon) if raw_lon is not None else prefs.home_lon
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None, _err_payload(
            "INVALID_COORDINATES",
            f"Invalid home latitude ({lat}) or longitude ({lon}).",
        )

    if params.get("home_elev_m") is not None:
        elev_m = float(params["home_elev_m"])
    elif raw_lat is not None or raw_lon is not None:
        elev_m = _synthetic_vermont_elevation_fn(lat, lon)
    else:
        elev_m = prefs.home_elev_m
    return Coordinate(lat=lat, lon=lon, elevation_m=elev_m), None


def _resolve_reach_radio_and_coord(
    prefs: Any,
    params: Dict[str, Any],
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Validate and resolve client coordinates, AGL height, clutter profile, and RadioConfig."""
    coord, coord_err = _resolve_reach_coord(prefs, params)
    if coord_err is not None or coord is None:
        return None, coord_err

    raw_env = params.get("client_env")
    eff_env = (raw_env or "OUTDOOR_CLEAR").strip().upper()
    if eff_env not in CLIENT_ENVIRONMENT_PROFILES:
        return None, _err_payload(
            "UNKNOWN_CLIENT_ENV",
            f"Unknown client_env '{raw_env}'. Available: {sorted(CLIENT_ENVIRONMENT_PROFILES.keys())}",
        )

    env_prof = CLIENT_ENVIRONMENT_PROFILES[eff_env]
    raw_agl = params.get("home_height_agl_m")
    agl_m = float(raw_agl) if raw_agl is not None else env_prof.default_agl_m
    eff_preset = (params.get("client_preset") or "SENSECAP_T1000E").strip().upper()
    eff_protocol = (params.get("protocol_profile") or "MESHTASTIC_LONGFAST").strip().upper()
    eff_season = (params.get("season_profile") or "SUMMER_FOLIAGE").strip().upper()

    radio_res = build_radio_config(
        hardware_id=eff_preset,
        protocol_id=eff_protocol,
        season_id=eff_season,
    )
    if not radio_res.ok or radio_res.value is None:
        return None, _err_payload(
            radio_res.error.code if radio_res.error else "RADIO_CONFIG_ERROR",
            radio_res.error.message if radio_res.error else "Failed to resolve client radio preset.",
        )

    return {
        "coord": coord,
        "agl_m": agl_m,
        "client_preset": eff_preset,
        "client_env": eff_env,
        "client_env_loss_db": env_prof.clutter_loss_db,
        "protocol_profile": eff_protocol,
        "season_profile": eff_season,
        "radio": radio_res.value,
    }, None


def evaluate_registry_client_reach(
    registry: LivingMeshRegistry,
    params: Dict[str, Any],
    default_seed_region: Optional[str] = None,
) -> Dict[str, Any]:
    """Evaluate 360-degree client uplink/downlink reachability against registry nodes."""
    prefs = registry.get_preferences()
    resolved, err = _resolve_reach_radio_and_coord(prefs, params)
    if err is not None or resolved is None:
        return err or _err_payload("REACH_EVALUATION_FAILED", "Invalid reach parameters")

    nodes = registry.list_nodes()
    if not nodes:
        seed_region = default_seed_region or prefs.last_region or "vt_chittenden"
        _, candidates = commands.load_regional_fixtures(region=seed_region)
        registry.seed_candidates(candidates)
        nodes = registry.list_nodes()

    reach_res = evaluate_home_node_reach(
        home_coord=resolved["coord"],
        home_height_agl_m=resolved["agl_m"],
        nodes=nodes,
        client_radio=resolved["radio"],
        client_env_loss_db=resolved["client_env_loss_db"],
        protocol_id=resolved["protocol_profile"],
        season_id=resolved["season_profile"],
        elevation_fn=_synthetic_vermont_elevation_fn,
    )
    if not reach_res.ok or reach_res.value is None:
        return _err_payload(
            reach_res.error.code if reach_res.error else "REACH_EVALUATION_FAILED",
            reach_res.error.message if reach_res.error else "Home reachability evaluation failed.",
        )

    report_dict = reach_res.value.model_dump(mode="json")
    return {
        "ok": True,
        "client_preset": resolved["client_preset"],
        "client_env": resolved["client_env"],
        "client_env_loss_db": resolved["client_env_loss_db"],
        "protocol_profile": resolved["protocol_profile"],
        "season_profile": resolved["season_profile"],
        **report_dict,
        "report": report_dict,
    }


def _mesh_action_check_reach(
    registry: LivingMeshRegistry,
    params: Dict[str, Any],
) -> Dict[str, Any]:
    """Execute `manage_living_mesh_state(action='check_reach')`."""
    payload = evaluate_registry_client_reach(registry, params)
    if not payload.get("ok"):
        return payload
    return {"ok": True, "action": "check_reach", **{k: v for k, v in payload.items() if k != "ok"}}


_LIVING_MESH_ACTIONS: Dict[str, Callable[[LivingMeshRegistry, Dict[str, Any]], Dict[str, Any]]] = {
    "list": _mesh_action_list,
    "update_status": _mesh_action_update_status,
    "set_home": _mesh_action_set_home,
    "get_preferences": _mesh_action_get_preferences,
    "reconcile_dismantled": _mesh_action_reconcile_dismantled,
    "export_pack": _mesh_action_export_pack,
    "import_pack": _mesh_action_import_pack,
    "check_reach": _mesh_action_check_reach,
}


def manage_living_mesh_state(
    action: str,
    site_id: Optional[str] = None,
    status: Optional[str] = None,
    notes: Optional[str] = None,
    db_path: Optional[str] = None,
    **options: Any,
) -> Dict[str, Any]:
    """Inspect and manage persistent living mesh state, lifecycle statuses, reach, and preferences."""
    unknown_keys = set(options) - _LIVING_MESH_OPTION_KEYS
    if unknown_keys:
        raise TypeError(f"Unexpected keyword arguments: {sorted(unknown_keys)}")

    action_norm = action.strip().lower() if action else ""
    handler = _LIVING_MESH_ACTIONS.get(action_norm)
    if handler is None:
        return _err_payload(
            "INVALID_ACTION",
            (
                f"Unknown action: '{action}'. "
                "Valid actions: list, update_status, set_home, get_preferences, "
                "reconcile_dismantled, export_pack, import_pack, check_reach"
            ),
        )

    registry = LivingMeshRegistry(db_path=db_path)
    params: Dict[str, Any] = {
        "site_id": site_id,
        "status": status,
        "notes": notes,
        **options,
    }
    return handler(registry, params)


def _res_sites_all(_db_path: Optional[str]) -> str:
    _, all_sites = commands.load_regional_fixtures(region="vt_statewide")
    return json.dumps([s.model_dump(mode="json") for s in all_sites], indent=2)


def _res_presets_hardware(_db_path: Optional[str]) -> str:
    hw = {k: v.model_dump(mode="json") for k, v in HARDWARE_PRESETS.items()}
    payload: Dict[str, Any] = {
        **hw,
        "hardware_presets": hw,
        "client_environment_profiles": {
            k: v.model_dump(mode="json") for k, v in CLIENT_ENVIRONMENT_PROFILES.items()
        },
        "site_noise_penalties_db": {k.value: v for k, v in SITE_NOISE_PENALTIES_DB.items()},
    }
    return json.dumps(payload, indent=2)


def _res_presets_protocols(_db_path: Optional[str]) -> str:
    return json.dumps({k: v.model_dump(mode="json") for k, v in PROTOCOL_PROFILES.items()}, indent=2)


def _res_living_mesh(db_path: Optional[str]) -> str:
    reg = LivingMeshRegistry(db_path=db_path)
    nodes = reg.list_nodes()
    payload = {
        "preferences": reg.get_preferences().model_dump(mode="json"),
        "nodes": [n.model_dump(mode="json") for n in nodes],
        "total_nodes": len(nodes),
    }
    return json.dumps(payload, indent=2)


def _res_vt_counties(_db_path: Optional[str]) -> str:
    if VT_14_COUNTIES_FIXTURE.exists():
        counties_data = json.loads(VT_14_COUNTIES_FIXTURE.read_text(encoding="utf-8"))
    else:
        counties_data = {"counties": list_vermont_counties(), "sites": []}
    return json.dumps(counties_data, indent=2)


def _res_site_architectures(_db_path: Optional[str]) -> str:
    arch_data = {k.value: v.model_dump(mode="json") for k, v in COMMUNITY_SITE_ARCHETYPES.items()}
    return json.dumps(arch_data, indent=2)


def _res_regulatory_na(_db_path: Optional[str]) -> str:
    from meshscout.adapters.regions import list_north_america_regions

    return json.dumps(list_north_america_regions(), indent=2)


def _res_installed_packs(db_path: Optional[str]) -> str:
    with UnifiedTowerRegistry(db_path=db_path) as reg:
        packs = core_list_installed_packs(reg)
    return json.dumps(packs, indent=2)


_RESOURCE_READERS: Dict[str, Callable[[Optional[str]], str]] = {
    "meshscout://sites/all": _res_sites_all,
    "meshscout://presets/hardware": _res_presets_hardware,
    "meshscout://presets/protocols": _res_presets_protocols,
    "meshscout://state/living-mesh": _res_living_mesh,
    "meshscout://fixtures/vt_counties": _res_vt_counties,
    "meshscout://presets/site-architectures": _res_site_architectures,
    "meshscout://regulatory/north-america": _res_regulatory_na,
    "meshscout://packs/installed": _res_installed_packs,
}


def read_resource_content(uri: str, db_path: Optional[str] = None) -> Optional[str]:
    """Load resource payload text for a given MeshScout resource URI via table dispatch."""
    reader = _RESOURCE_READERS.get(uri.strip().rstrip("/"))
    return reader(db_path) if reader is not None else None


def _prompt_design_backbone(arguments: Dict[str, Any]) -> Tuple[str, str]:
    desc = (
        "Design an off-grid resilient emergency communications mesh backbone across mountain summits and municipal hubs."
    )
    region = str(arguments.get("region") or "vt_chittenden")
    target_cov = str(arguments.get("target_coverage") or "0.90")
    max_rep = str(arguments.get("max_repeaters") or "5")
    text = (
        f"Please design a regional emergency mesh backbone for region '{region}' targeting "
        f"{target_cov} coverage with at most {max_rep} repeater high-sites.\n\n"
        "Follow this MeshScout workflow:\n"
        "1. Scout candidate summit and repeater locations using `scout_repeater_sites`.\n"
        "2. Evaluate point-to-point link budgets and Fresnel clearance between selected nodes using `evaluate_link_budget`.\n"
        "3. Inspect RF co-location and 900 MHz desense risks using `inspect_site_feasibility`.\n"
        "4. Consult `meshscout://presets/site-architectures` and enforce the Split-Horizon principle on all Tier 1 Alpine Summits: strictly prohibit single-radio co-channel repeating on high summits.\n"
        "5. Determine optimal node operational roles and compute airtime using `advise_node_role_and_airtime`.\n"
        "6. Evaluate summit-to-summit backhaul decoupling using `recommend_backhaul_architecture` (mandating Dual-Radio Split-Channel Bridge with 3.0m vertical mast isolation or Reticulum Layer 3 routing for high summits).\n"
        "7. Verify off-grid winter solstice solar survival under sub-zero storm streaks using `simulate_winter_solar_survival`."
    )
    return desc, text


def _prompt_audit_contention(arguments: Dict[str, Any]) -> Tuple[str, str]:
    desc = "Audit LoRa channel airtime contention, duty cycle saturation, and multi-hop flood storm risks."
    site_id = str(arguments.get("site_id") or "VT-PEAK-01")
    exposed_pop = str(arguments.get("exposed_population") or "5000")
    protocol = str(arguments.get("protocol") or "Meshtastic")
    text = (
        f"Audit LoRa channel airtime contention, duty cycle saturation, and multi-hop flood storm risks "
        f"for site '{site_id}' with exposed population {exposed_pop} using protocol '{protocol}'.\n\n"
        "Follow this MeshScout workflow:\n"
        "1. Run `advise_node_role_and_airtime` to compute expected hourly packet volume and airtime consumption.\n"
        "2. If channel utilization exceeds threshold, advise transitioning to ROUTER_LATE or CLIENT role.\n"
        "3. Run `recommend_backhaul_architecture` to determine if dual-radio Pi bridging or microwave IP is required to offload backbone traffic."
    )
    return desc, text


def _prompt_selectboard_pitch(arguments: Dict[str, Any]) -> Tuple[str, str]:
    desc = "Prepare a 1-page host brief and presentation pitch for a municipal selectboard or landowner."
    site_id = str(arguments.get("site_id") or "VT-PEAK-01")
    town_name = str(arguments.get("town_name") or "Burlington")
    contact_org = str(arguments.get("contact_org") or "Vermont Community Emergency Mesh Initiative")
    text = (
        f"Prepare a civic host brief and landowner reassurance pitch for candidate site '{site_id}' in {town_name} "
        f"on behalf of '{contact_org}'.\n\n"
        "Follow this MeshScout workflow:\n"
        "1. Inspect site feasibility and ownership score using `inspect_site_feasibility`.\n"
        f"2. Generate printable HTML landowner pitch sheet using `generate_landowner_brief` with site_id '{site_id}' and contact_org '{contact_org}'.\n"
        "3. Present key civic assurances: zero RF interference with public safety, ultra-low power emission (<1W), battery/solar independence, and zero municipal cost."
    )
    return desc, text


_PROMPT_RENDERERS: Dict[str, Callable[[Dict[str, Any]], Tuple[str, str]]] = {
    "design_regional_emergency_backbone": _prompt_design_backbone,
    "audit_channel_contention": _prompt_audit_contention,
    "prepare_selectboard_pitch": _prompt_selectboard_pitch,
}


def render_prompt(name: str, arguments: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """Render an MCP prompt by name and arguments into (description, text) via table dispatch."""
    renderer = _PROMPT_RENDERERS.get(name.strip().lower())
    return renderer(arguments) if renderer is not None else None


__all__ = [
    "DEFAULT_PACK_ATTRIBUTIONS",
    "_resolve_mcp_field_kit_dir",
    "advise_eirp",
    "advise_node_role_and_airtime",
    "analyze_mesh_coverage_gaps",
    "build_region_packs_payload",
    "calibrate_empirical_clutter",
    "evaluate_registry_client_reach",
    "generate_landowner_brief",
    "list_region_packs",
    "manage_living_mesh_state",
    "provision_node_radio",
    "read_resource_content",
    "recommend_backhaul_architecture",
    "render_prompt",
    "resolve_regulatory_domain",
    "simulate_winter_solar_survival",
    "stage_offline_field_kit",
]
