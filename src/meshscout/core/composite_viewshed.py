"""Pure mathematical Multi-Origin Composite Viewshed and Backhaul Matrix Engine for MeshScout.

Aggregates 360-degree radial viewshed polygons across multiple candidate repeater sites,
computes total illuminated coverage footprint, identifies municipal town illumination,
and calculates inter-site microwave/VHF backhaul line-of-sight and link margins.
Follows zero runtime dependencies beyond pydantic>=2.0.0.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from pydantic import BaseModel, Field

from meshscout.core.contracts import (
    CompositeViewshedParams,
    Coordinate,
    ElevationPoint,
    ElevationProfile,
    RadioConfig,
    ReachabilityState,
    Result,
    SiteCandidate,
    SiteRadioProfile,
)
from meshscout.core.itm import evaluate_point_to_point_link
from meshscout.core.presets import get_site_noise_penalty_db
from meshscout.core.viewshed import (
    VALID_DIRECTIONS,
    _synthetic_vermont_elevation_fn as _synthetic_vermont_elevation_fn,
    compute_radial_viewshed_polygon,
    haversine_distance_km,
)

# Physical geodesy constant for 4/3 Earth curvature refraction
EFFECTIVE_EARTH_RADIUS_M: float = 6371000.0 * (4.0 / 3.0)


def _point_in_polygon(lon: float, lat: float, poly: Sequence[Sequence[float]]) -> bool:
    """Ray casting algorithm to test whether [lon, lat] is inside a polygon ring [[lon, lat], ...]."""
    inside = False
    n = len(poly)
    if n < 3:
        return False
    p1_lon, p1_lat = poly[0][0], poly[0][1]
    for i in range(1, n + 1):
        p2_lon, p2_lat = poly[i % n][0], poly[i % n][1]
        if lat > min(p1_lat, p2_lat):
            if lat <= max(p1_lat, p2_lat):
                if lon <= max(p1_lon, p2_lon):
                    if p1_lat != p2_lat:
                        xinters = (lat - p1_lat) * (p2_lon - p1_lon) / (p2_lat - p1_lat) + p1_lon
                    else:
                        xinters = p1_lon
                    if p1_lon == p2_lon or lon <= xinters:
                        inside = not inside
        p1_lon, p1_lat = p2_lon, p2_lat
    return inside


def _parse_lat_lon_pair(lat_val: Any, lon_val: Any) -> Optional[Tuple[float, float]]:
    """Convert raw lat/lon values to float tuple or return None."""
    if lat_val is None or lon_val is None:
        return None
    try:
        return float(lat_val), float(lon_val)
    except (ValueError, TypeError):
        return None


def _extract_town_info(name_key: str, data: Dict[str, Any]) -> Optional[Tuple[str, float, float]]:
    """Extract (town_name, lat, lon) from varied town dictionary representations."""
    name = str(data.get("name") or name_key)
    direct = _parse_lat_lon_pair(data.get("lat"), data.get("lon"))
    if direct is not None:
        return name, direct[0], direct[1]

    coords = data.get("coordinates")
    if isinstance(coords, (list, tuple)) and len(coords) >= 2:
        geo = _parse_lat_lon_pair(coords[1], coords[0])
        if geo is not None:
            return name, geo[0], geo[1]

    coord_obj = data.get("coordinate")
    if hasattr(coord_obj, "lat") and hasattr(coord_obj, "lon"):
        return name, float(coord_obj.lat), float(coord_obj.lon)
    if isinstance(coord_obj, dict):
        nested = _parse_lat_lon_pair(coord_obj.get("lat"), coord_obj.get("lon"))
        if nested is not None:
            return name, nested[0], nested[1]
    return None


def _check_direct_line_of_sight(
    origin: SiteCandidate,
    target_lat: float,
    target_lon: float,
    target_elev_m: float,
    elevation_fn: Callable[[float, float], float],
    num_samples: int = 15,
) -> bool:
    """Evaluate if an unobstructed optical line-of-sight ray exists between origin and target point."""
    target_coord = Coordinate(lat=target_lat, lon=target_lon, elevation_m=target_elev_m)
    d_km = haversine_distance_km(origin.location, target_coord)
    if d_km <= 0.0:
        return True

    tx_alt = origin.location.elevation_m + origin.mast_height_m
    rx_alt = target_elev_m + 2.0
    d_total_m = d_km * 1000.0

    target_earth_drop = (d_total_m ** 2) / (2.0 * EFFECTIVE_EARTH_RADIUS_M)
    target_elev_angle = (rx_alt - tx_alt - target_earth_drop) / d_total_m

    for s in range(1, num_samples):
        frac = s / float(num_samples)
        d_m = frac * d_total_m
        lat = origin.location.lat + frac * (target_lat - origin.location.lat)
        lon = origin.location.lon + frac * (target_lon - origin.location.lon)
        terr_elev = float(elevation_fn(lat, lon))
        earth_drop = (d_m ** 2) / (2.0 * EFFECTIVE_EARTH_RADIUS_M)
        elev_angle = (terr_elev - tx_alt - earth_drop) / d_m
        if elev_angle > target_elev_angle:
            return False
    return True


class BackhaulLinkStatus(BaseModel):
    """Pairwise RF backhaul line-of-sight and link margin evaluation between two candidate sites."""

    site_a_id: str
    site_b_id: str
    distance_km: float
    has_line_of_sight: bool
    link_margin_db: float
    fresnel_clearance_ratio: float
    forward_margin_db: Optional[float] = Field(default=None)
    reverse_margin_db: Optional[float] = Field(default=None)
    reachability_state: Optional[ReachabilityState] = Field(default=None)


class CompositeViewshedResult(BaseModel):
    """Multi-origin composite viewshed coverage, municipal reach, and intersite backhaul analysis."""

    origin_site_ids: List[str]
    individual_polygons: Dict[str, List[List[float]]] = Field(
        default_factory=dict,
        description="Per-site [lon, lat] coordinates forming each site's 360-deg viewshed polygon",
    )
    composite_polygons: List[List[List[float]]] = Field(
        default_factory=list,
        description="List of [lon, lat] coordinate rings for the composite multi-site footprint",
    )
    total_illuminated_area_sq_km: float = Field(
        default=0.0,
        description="Estimated total illuminated ground area in sq km",
    )
    illuminated_towns: List[str] = Field(
        default_factory=list,
        description="List of municipal town names having line-of-sight to at least one origin site",
    )
    intersite_backhaul_links: List[BackhaulLinkStatus] = Field(
        default_factory=list,
        description="Pairwise line-of-sight analysis between the candidate sites",
    )
    direction: str = Field(
        default="downlink",
        description="Evaluated RF link direction ('downlink', 'uplink', or 'two_way')",
    )


def _is_legacy_symmetric(params: CompositeViewshedParams) -> bool:
    """Return True when composite viewshed uses legacy symmetric radio defaults."""
    return (
        params.client_radio is None
        and params.client_rx_height_m is None
        and params.client_env_loss_db == 0.0
        and params.direction == "downlink"
        and params.site_profiles is None
    )


def _resolve_site_profile(
    site: SiteCandidate,
    active_radio: RadioConfig,
    site_profiles: Optional[Dict[str, SiteRadioProfile]],
) -> SiteRadioProfile:
    """Resolve SiteRadioProfile for a site, falling back to site-type noise penalty."""
    prof = site_profiles.get(site.site_id) if site_profiles is not None else None
    if prof is not None:
        return prof
    return SiteRadioProfile(
        radio=active_radio,
        noise_penalty_db=get_site_noise_penalty_db(site.site_type),
    )


def _compute_individual_polygons(
    origins: Sequence[SiteCandidate],
    params: CompositeViewshedParams,
) -> Tuple[Dict[str, List[List[float]]], List[List[List[float]]], List[float]]:
    """Compute per-site 360-deg viewshed polygons in GeoJSON [lon, lat] order."""
    elev_fn = params.elevation_fn or _synthetic_vermont_elevation_fn
    active_radio = params.radio_config or RadioConfig()
    legacy = _is_legacy_symmetric(params)

    individual_polygons: Dict[str, List[List[float]]] = {}
    composite_polygons: List[List[List[float]]] = []
    site_areas_sq_km: List[float] = []

    for site in origins:
        if legacy:
            res = compute_radial_viewshed_polygon(
                origin=site,
                num_radials=params.num_radials,
                max_range_km=params.max_range_km,
                radio=active_radio,
                elevation_fn=elev_fn,
            )
        else:
            site_prof = _resolve_site_profile(site, active_radio, params.site_profiles)
            res = compute_radial_viewshed_polygon(
                origin=site,
                num_radials=params.num_radials,
                max_range_km=params.max_range_km,
                radio=site_prof.radio,
                elevation_fn=elev_fn,
                client_radio=params.client_radio,
                client_rx_height_m=params.client_rx_height_m,
                client_env_loss_db=params.client_env_loss_db,
                site_noise_penalty_db=site_prof.noise_penalty_db,
                direction=params.direction,
            )
        if not res.ok or res.value is None:
            continue

        poly_lon_lat: List[List[float]] = [[pt[1], pt[0]] for pt in res.value.los_polygon]
        individual_polygons[site.site_id] = poly_lon_lat
        composite_polygons.append(poly_lon_lat)
        site_areas_sq_km.append(res.value.los_area_sq_km)

    return individual_polygons, composite_polygons, site_areas_sq_km


def _compute_total_illuminated_area(
    origins: Sequence[SiteCandidate],
    site_areas_sq_km: Sequence[float],
    max_range_km: float,
) -> float:
    """Aggregate composite footprint area with multi-site overlap deduplication."""
    raw_area_sum = sum(site_areas_sq_km)
    if len(origins) <= 1:
        return round(raw_area_sum, 1)

    has_near_pair = any(
        haversine_distance_km(origins[i].location, origins[j].location) < (1.5 * max_range_km)
        for i in range(len(origins))
        for j in range(i + 1, len(origins))
    )
    overlap_factor = 0.85 if has_near_pair else 1.0
    return round(raw_area_sum * overlap_factor, 1)


def _build_backhaul_profile(
    site_a: SiteCandidate,
    site_b: SiteCandidate,
    dist_km: float,
    elev_fn: Callable[[float, float], float],
) -> ElevationProfile:
    """Build intermediate elevation profile transect between two candidate sites."""
    total_d_m = dist_km * 1000.0
    num_samples = max(20, min(100, int(dist_km * 2)))
    points: List[ElevationPoint] = []
    for s in range(num_samples + 1):
        frac = s / float(num_samples)
        lat = site_a.location.lat + frac * (site_b.location.lat - site_a.location.lat)
        lon = site_a.location.lon + frac * (site_b.location.lon - site_a.location.lon)
        elev = float(elev_fn(lat, lon))
        pt_coord = Coordinate(lat=round(lat, 6), lon=round(lon, 6), elevation_m=round(elev, 2))
        points.append(
            ElevationPoint(
                distance_m=round(frac * total_d_m, 2),
                elevation_m=round(elev, 2),
                coordinate=pt_coord,
            )
        )
    return ElevationProfile(
        source_site=site_a,
        target_site=site_b,
        distance_km=round(dist_km, 4),
        points=points,
    )


def _eval_simple_backhaul_pair(
    site_a: SiteCandidate,
    site_b: SiteCandidate,
    profile: ElevationProfile,
    dist_km: float,
    active_radio: RadioConfig,
) -> BackhaulLinkStatus:
    """Evaluate symmetric backhaul link without per-site SiteRadioProfile."""
    link_res = evaluate_point_to_point_link(profile=profile, radio=active_radio)
    if link_res.ok and link_res.value is not None:
        return BackhaulLinkStatus(
            site_a_id=site_a.site_id,
            site_b_id=site_b.site_id,
            distance_km=round(link_res.value.distance_km, 3),
            has_line_of_sight=link_res.value.has_line_of_sight,
            link_margin_db=round(link_res.value.link_margin_db, 2),
            fresnel_clearance_ratio=round(link_res.value.fresnel_clearance_ratio, 3),
        )
    return BackhaulLinkStatus(
        site_a_id=site_a.site_id,
        site_b_id=site_b.site_id,
        distance_km=round(dist_km, 3),
        has_line_of_sight=False,
        link_margin_db=-99.0,
        fresnel_clearance_ratio=0.0,
    )


def _eval_profiled_backhaul_pair(
    site_a: SiteCandidate,
    site_b: SiteCandidate,
    profile: ElevationProfile,
    dist_km: float,
    params: CompositeViewshedParams,
) -> BackhaulLinkStatus:
    """Evaluate asymmetric backhaul link using per-site SiteRadioProfiles."""
    active_radio = params.radio_config or RadioConfig()
    prof_a = _resolve_site_profile(site_a, active_radio, params.site_profiles)
    prof_b = _resolve_site_profile(site_b, active_radio, params.site_profiles)
    link_res = evaluate_point_to_point_link(
        profile=profile,
        radio=prof_a.radio,
        target_radio=prof_b.radio,
        source_noise_penalty_db=prof_a.noise_penalty_db,
        target_noise_penalty_db=prof_b.noise_penalty_db,
        client_env_loss_db=0.0,
    )
    if (
        link_res.ok
        and link_res.value is not None
        and link_res.value.downlink_margin_db is not None
        and link_res.value.uplink_margin_db is not None
    ):
        dl_m = round(link_res.value.downlink_margin_db, 2)
        ul_m = round(link_res.value.uplink_margin_db, 2)
        return BackhaulLinkStatus(
            site_a_id=site_a.site_id,
            site_b_id=site_b.site_id,
            distance_km=round(link_res.value.distance_km, 3),
            has_line_of_sight=link_res.value.has_line_of_sight,
            link_margin_db=round(min(dl_m, ul_m), 2),
            fresnel_clearance_ratio=round(link_res.value.fresnel_clearance_ratio, 3),
            forward_margin_db=dl_m,
            reverse_margin_db=ul_m,
            reachability_state=link_res.value.reachability_state,
        )
    return BackhaulLinkStatus(
        site_a_id=site_a.site_id,
        site_b_id=site_b.site_id,
        distance_km=round(dist_km, 3),
        has_line_of_sight=False,
        link_margin_db=-99.0,
        fresnel_clearance_ratio=0.0,
        forward_margin_db=-99.0,
        reverse_margin_db=-99.0,
        reachability_state=ReachabilityState.UNREACHABLE,
    )


def _eval_backhaul_pair(
    site_a: SiteCandidate,
    site_b: SiteCandidate,
    params: CompositeViewshedParams,
) -> BackhaulLinkStatus:
    """Evaluate pairwise RF backhaul link status between two candidate sites."""
    dist_km = haversine_distance_km(site_a.location, site_b.location)
    has_profiles = params.site_profiles is not None
    if dist_km <= 0.0:
        return BackhaulLinkStatus(
            site_a_id=site_a.site_id,
            site_b_id=site_b.site_id,
            distance_km=0.0,
            has_line_of_sight=True,
            link_margin_db=99.0,
            fresnel_clearance_ratio=1.0,
            forward_margin_db=99.0 if has_profiles else None,
            reverse_margin_db=99.0 if has_profiles else None,
            reachability_state=ReachabilityState.TWO_WAY if has_profiles else None,
        )

    elev_fn = params.elevation_fn or _synthetic_vermont_elevation_fn
    profile = _build_backhaul_profile(site_a, site_b, dist_km, elev_fn)
    if not has_profiles:
        return _eval_simple_backhaul_pair(
            site_a, site_b, profile, dist_km, params.radio_config or RadioConfig()
        )
    return _eval_profiled_backhaul_pair(site_a, site_b, profile, dist_km, params)


def _evaluate_intersite_backhaul(
    origins: Sequence[SiteCandidate],
    params: CompositeViewshedParams,
) -> List[BackhaulLinkStatus]:
    """Evaluate all unique pairwise inter-site backhaul links."""
    return [
        _eval_backhaul_pair(origins[i], origins[j], params)
        for i in range(len(origins))
        for j in range(i + 1, len(origins))
    ]


def _resolve_towns_data(
    reference_towns: Optional[Dict[str, Dict[str, Any]]],
) -> Dict[str, Dict[str, Any]]:
    """Resolve municipal reference town dictionary."""
    if reference_towns is not None:
        return reference_towns
    try:
        from meshscout.adapters.geodata import VERMONT_REFERENCE_TOWNS_DATA

        return VERMONT_REFERENCE_TOWNS_DATA
    except ImportError:
        return {}


def _is_town_illuminated(
    t_lat: float,
    t_lon: float,
    tdata: Dict[str, Any],
    origins: Sequence[SiteCandidate],
    individual_polygons: Dict[str, List[List[float]]],
    params: CompositeViewshedParams,
) -> bool:
    """Return True if town coordinate is illuminated by at least one origin site."""
    elev_fn = params.elevation_fn or _synthetic_vermont_elevation_fn
    asymmetric_mode = not _is_legacy_symmetric(params)

    for site in origins:
        poly = individual_polygons.get(site.site_id)
        if poly and _point_in_polygon(t_lon, t_lat, poly):
            return True
        if asymmetric_mode and poly:
            continue
        d_to_site = haversine_distance_km(
            site.location, Coordinate(lat=t_lat, lon=t_lon, elevation_m=0.0)
        )
        if d_to_site <= params.max_range_km:
            t_elev = float(tdata.get("elevation_m") or elev_fn(t_lat, t_lon))
            if _check_direct_line_of_sight(
                origin=site,
                target_lat=t_lat,
                target_lon=t_lon,
                target_elev_m=t_elev,
                elevation_fn=elev_fn,
            ):
                return True
    return False


def _find_illuminated_towns(
    origins: Sequence[SiteCandidate],
    individual_polygons: Dict[str, List[List[float]]],
    params: CompositeViewshedParams,
) -> List[str]:
    """Identify sorted list of municipal towns illuminated by any origin site."""
    towns_data = _resolve_towns_data(params.reference_towns)
    illuminated: set[str] = set()
    for town_key, tdata in towns_data.items():
        info = _extract_town_info(town_key, tdata)
        if info is None:
            continue
        town_name, t_lat, t_lon = info
        if _is_town_illuminated(t_lat, t_lon, tdata, origins, individual_polygons, params):
            illuminated.add(town_name)
    return sorted(illuminated)


def compute_composite_viewshed(
    origins: Sequence[SiteCandidate],
    max_range_km: float = 60.0,
    num_radials: int = 72,
    elevation_fn: Optional[Callable[[float, float], float]] = None,
    reference_towns: Optional[Dict[str, Dict[str, Any]]] = None,
    radio_config: Optional[RadioConfig] = None,
    client_radio: Optional[RadioConfig] = None,
    client_rx_height_m: Optional[float] = None,
    client_env_loss_db: float = 0.0,
    direction: str = "downlink",
    site_profiles: Optional[Dict[str, SiteRadioProfile]] = None,
) -> Result[CompositeViewshedResult]:
    """Compute combined multi-origin viewshed coverage, illuminated towns, and inter-site backhaul links."""
    if direction not in VALID_DIRECTIONS:
        return Result.fail(
            code="INVALID_DIRECTION",
            message=f"Invalid viewshed direction '{direction}'. Must be one of {VALID_DIRECTIONS}.",
        )

    if not origins:
        return Result.success(
            CompositeViewshedResult(
                origin_site_ids=[],
                individual_polygons={},
                composite_polygons=[],
                total_illuminated_area_sq_km=0.0,
                illuminated_towns=[],
                intersite_backhaul_links=[],
                direction=direction,
            )
        )

    params = CompositeViewshedParams(
        max_range_km=max_range_km,
        num_radials=num_radials,
        elevation_fn=elevation_fn,
        reference_towns=reference_towns,
        radio_config=radio_config,
        client_radio=client_radio,
        client_rx_height_m=client_rx_height_m,
        client_env_loss_db=client_env_loss_db,
        direction=direction,
        site_profiles=site_profiles,
    )
    individual_polygons, composite_polygons, site_areas_sq_km = _compute_individual_polygons(
        origins, params
    )
    total_area = _compute_total_illuminated_area(origins, site_areas_sq_km, max_range_km)
    backhaul_links = _evaluate_intersite_backhaul(origins, params)
    illuminated_towns = _find_illuminated_towns(origins, individual_polygons, params)

    return Result.success(
        CompositeViewshedResult(
            origin_site_ids=[site.site_id for site in origins],
            individual_polygons=individual_polygons,
            composite_polygons=composite_polygons,
            total_illuminated_area_sq_km=total_area,
            illuminated_towns=illuminated_towns,
            intersite_backhaul_links=backhaul_links,
            direction=direction,
        )
    )
