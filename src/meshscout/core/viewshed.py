"""Pure mathematical Point-to-Multipoint Valley Basin Viewshed Engine for MeshScout.

Implements terrain-aware viewshed analysis along radial transects from a repeater
candidate to target basin grid points. Computes great-circle distances, intermediate
geodesic interpolation, 4/3 Earth curvature bulge, First Fresnel zone clearance,
knife-edge diffraction loss, and link margin coverage fractions without any I/O.
"""

from __future__ import annotations

import math
from typing import Callable, Dict, List, Optional, Sequence, Tuple
from pydantic import BaseModel, Field

from meshscout.core.contracts import (
    Coordinate,
    ElevationPoint,
    ElevationProfile,
    RadioConfig,
    RegionalBounds,
    Result,
    SiteCandidate,
    ViewshedEvalParams,
)
from meshscout.core.itm import (
    calculate_azimuth_pattern_loss_db,
    forward_azimuth_deg,
)

# Physical constants for RF propagation and geodesy
EARTH_RADIUS_KM: float = 6371.0
EFFECTIVE_EARTH_RADIUS_M: float = 6371000.0 * (4.0 / 3.0)  # k = 4/3 atmospheric refraction
SPEED_OF_LIGHT_M_S: float = 299792458.0
VALID_DIRECTIONS: Tuple[str, str, str] = ("downlink", "uplink", "two_way")


class TargetGridPoint(BaseModel):
    """A discrete receiver location in the target basin or valley floor."""

    target_id: str = Field(..., min_length=1, description="Unique identifier for the target point")
    coordinate: Coordinate
    rx_height_m: float = Field(default=2.0, ge=0.0, description="Receiver antenna height above ground in meters")
    population_weight: float = Field(
        default=1.0, gt=0.0, description="Relative population or priority importance weight"
    )


class TargetCoveragePoint(BaseModel):
    """Evaluated RF coverage metrics at a single target grid point."""

    target_id: str
    coordinate: Coordinate
    distance_km: float = Field(..., ge=0.0)
    has_line_of_sight: bool
    fresnel_clearance_ratio: float
    estimated_rx_dbm: float
    link_margin_db: float
    is_covered: bool
    downlink_margin_db: Optional[float] = None
    uplink_margin_db: Optional[float] = None


class ViewshedResult(BaseModel):
    """Aggregated point-to-multipoint viewshed coverage report for a candidate repeater."""

    repeater: SiteCandidate
    total_targets: int = Field(..., ge=0)
    covered_targets: int = Field(..., ge=0)
    coverage_fraction: float = Field(..., ge=0.0, le=1.0)
    weighted_coverage_fraction: float = Field(..., ge=0.0, le=1.0)
    target_results: List[TargetCoveragePoint] = Field(default_factory=list)
    covered_target_ids: List[str] = Field(default_factory=list)
    shadowed_target_ids: List[str] = Field(default_factory=list)
    direction: str = Field(default="downlink")


def haversine_distance_km(c1: Coordinate, c2: Coordinate) -> float:
    """Calculate the great-circle distance in kilometers between two coordinates."""
    lat1_rad = math.radians(c1.lat)
    lat2_rad = math.radians(c2.lat)
    dlat_rad = math.radians(c2.lat - c1.lat)
    dlon_rad = math.radians(c2.lon - c1.lon)

    a = (
        math.sin(dlat_rad / 2.0) ** 2
        + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlon_rad / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_KM * c


def format_hgt_tile_filename(lat: float, lon: float) -> str:
    """Resolve standard 1-degree SRTM HGT tile filename from coordinates."""
    lat_dir = "N" if lat >= 0 else "S"
    lon_dir = "E" if lon >= 0 else "W"
    return f"{lat_dir}{abs(math.floor(lat)):02d}{lon_dir}{abs(math.floor(lon)):03d}.hgt"


def _synthetic_vermont_elevation_fn(lat: float, lon: float) -> float:
    """Deterministic topographic model of the Champlain Valley and Green Mountains.

    Models Lake Champlain basin (~60-120m in the west near -73.25) rising toward the
    Green Mountain spine (~800-1300m in the east near -72.81).
    """
    # West-to-east rise toward Green Mountain ridge (-72.81)
    east_progress = max(0.0, min(1.0, (lon - (-73.30)) / 0.50))
    valley_base = 65.0 + 180.0 * (east_progress ** 1.6)
    ridge_bonus = 950.0 * max(0.0, 1.0 - abs(lon - (-72.8143)) / 0.12) ** 2
    return round(valley_base + ridge_bonus, 2)


def get_required_hgt_tiles_for_bounds(bounds: RegionalBounds) -> List[str]:
    """Calculate the required standard 1x1 degree SRTM HGT tile filenames for regional bounds.

    Each 1x1 degree tile NyyWxxx covers [yy, yy+1) in latitude and [-xxx, -xxx+1) in longitude
    (or [-xxx-1, -xxx) in west convention).
    For an integer-aligned 2x3 degree box (e.g. lat 43.0 to 45.0, lon -74.0 to -71.0),
    it covers latitudes 43 and 44, longitudes -74, -73, and -72, yielding exactly 6 tiles.
    """
    lat_min = int(math.floor(bounds.min_lat))
    lat_max = int(math.ceil(bounds.max_lat))
    if lat_max <= lat_min:
        lat_max = lat_min + 1

    lon_min = int(math.floor(bounds.min_lon))
    lon_max = int(math.ceil(bounds.max_lon))
    if lon_max <= lon_min:
        lon_max = lon_min + 1

    tiles: List[str] = []
    for lat_floor in range(lat_min, lat_max):
        for lon_floor in range(lon_min, lon_max):
            tiles.append(format_hgt_tile_filename(lat_floor, lon_floor))

    return sorted(list(set(tiles)))


def generate_target_grid(
    bounds: RegionalBounds,
    lat_steps: int = 5,
    lon_steps: int = 5,
    elevation_fn: Optional[Callable[[float, float], float]] = None,
    rx_height_m: float = 2.0,
    weight_fn: Optional[Callable[[float, float], float]] = None,
) -> Result[List[TargetGridPoint]]:
    """Generate a regular grid of TargetGridPoints across a RegionalBounds box.

    Args:
        bounds: Regional bounding box.
        lat_steps: Number of latitude grid divisions (>= 1).
        lon_steps: Number of longitude grid divisions (>= 1).
        elevation_fn: Optional pure function `(lat, lon) -> elevation_m` (defaults to 0.0m).
        rx_height_m: Receiver antenna height above ground in meters.
        weight_fn: Optional pure function `(lat, lon) -> population_weight` (defaults to 1.0).

    Returns:
        Result containing the list of generated TargetGridPoint instances.
    """
    if lat_steps < 1 or lon_steps < 1:
        return Result.fail(
            code="INVALID_GRID_DIMENSIONS",
            message=f"Grid steps must be >= 1 (got lat_steps={lat_steps}, lon_steps={lon_steps})",
        )

    points: List[TargetGridPoint] = []
    for i in range(lat_steps):
        lat_frac = 0.5 if lat_steps == 1 else i / (lat_steps - 1)
        lat = bounds.min_lat + lat_frac * (bounds.max_lat - bounds.min_lat)
        for j in range(lon_steps):
            lon_frac = 0.5 if lon_steps == 1 else j / (lon_steps - 1)
            lon = bounds.min_lon + lon_frac * (bounds.max_lon - bounds.min_lon)
            elev = float(elevation_fn(lat, lon)) if elevation_fn is not None else 0.0
            weight = float(weight_fn(lat, lon)) if weight_fn is not None else 1.0
            if weight <= 0.0:
                weight = 1.0
            points.append(
                TargetGridPoint(
                    target_id=f"GRID-{i:02d}-{j:02d}",
                    coordinate=Coordinate(lat=round(lat, 6), lon=round(lon, 6), elevation_m=elev),
                    rx_height_m=rx_height_m,
                    population_weight=weight,
                )
            )

    return Result.success(points)


def sample_transect_points(
    source_coord: Coordinate,
    target_coord: Coordinate,
    elevation_fn: Optional[Callable[[float, float], float]] = None,
    num_samples: int = 25,
) -> List[ElevationPoint]:
    """Sample intermediate terrain elevation points along the great-circle path.

    Endpoints use the exact elevation of `source_coord` and `target_coord`.
    Intermediate points query `elevation_fn(lat, lon)` when provided, or use a
    concave valley-basin profile `frac**2` between the low valley floor and high site
    when `elevation_fn` is None.
    """
    total_dist_m = haversine_distance_km(source_coord, target_coord) * 1000.0
    steps = max(2, num_samples)
    sampled: List[ElevationPoint] = []
    min_elev = min(source_coord.elevation_m, target_coord.elevation_m)
    max_elev = max(source_coord.elevation_m, target_coord.elevation_m)

    for idx in range(steps):
        frac = idx / (steps - 1)
        lat = source_coord.lat + frac * (target_coord.lat - source_coord.lat)
        lon = source_coord.lon + frac * (target_coord.lon - source_coord.lon)
        dist_m = frac * total_dist_m

        if idx == 0:
            elev = source_coord.elevation_m
        elif idx == steps - 1:
            elev = target_coord.elevation_m
        elif elevation_fn is not None:
            elev = float(elevation_fn(lat, lon))
        else:
            # Concave valley floor profile when no custom DEM callable is supplied
            if source_coord.elevation_m >= target_coord.elevation_m:
                elev = min_elev + (max_elev - min_elev) * ((1.0 - frac) ** 2.2)
            else:
                elev = min_elev + (max_elev - min_elev) * (frac ** 2.2)

        sampled.append(
            ElevationPoint(
                distance_m=dist_m,
                elevation_m=elev,
                coordinate=Coordinate(lat=lat, lon=lon, elevation_m=elev),
            )
        )

    return sampled


def _knife_edge_diffraction_db(nu: float) -> float:
    """Compute ITU-R P.526 single knife-edge diffraction loss in dB from parameter nu."""
    if nu <= -0.78:
        return 0.0
    inner = math.sqrt((nu - 0.1) ** 2 + 1.0) + nu - 0.1
    if inner <= 0.0:
        return 0.0
    return max(0.0, 6.9 + 20.0 * math.log10(inner))


def _free_space_path_loss_db(distance_km: float, frequency_mhz: float) -> float:
    """Compute Free-Space Path Loss (FSPL) in dB."""
    if distance_km <= 1e-6:
        return 0.0
    return 32.44 + 20.0 * math.log10(distance_km) + 20.0 * math.log10(frequency_mhz)


def _is_symmetric_default(params: ViewshedEvalParams) -> bool:
    """Return True when link evaluation uses symmetric default radio settings."""
    return (
        params.client_radio is None
        and params.client_env_loss_db == 0.0
        and params.site_noise_penalty_db == 0.0
        and params.direction == "downlink"
    )


def _compute_directional_link_metrics(
    params: ViewshedEvalParams,
    fspl_db: float,
    diff_loss_db: float,
    az_loss_db: float = 0.0,
) -> Tuple[float, float, float, float]:
    """Compute directional (rx_power_dbm, margin_db, down_margin_db, up_margin_db)."""
    active_radio = params.radio
    c_radio = params.client_radio if params.client_radio is not None else active_radio
    passive_gain_db = (
        active_radio.antenna_gain_dbi
        + c_radio.antenna_gain_dbi
        - active_radio.cable_loss_db
        - c_radio.cable_loss_db
        - az_loss_db
    )
    clutter_db = (
        max(active_radio.environmental_clutter_db, c_radio.environmental_clutter_db)
        + params.client_env_loss_db
    )
    path_loss_db = fspl_db + diff_loss_db + clutter_db

    down_rx = active_radio.tx_power_dbm + passive_gain_db - path_loss_db
    down_margin = down_rx - c_radio.rx_sensitivity_dbm

    up_rx = c_radio.tx_power_dbm + passive_gain_db - path_loss_db
    up_margin = up_rx - (active_radio.rx_sensitivity_dbm + params.site_noise_penalty_db)

    if params.direction == "downlink":
        return down_rx, down_margin, down_margin, up_margin
    if params.direction == "uplink":
        return up_rx, up_margin, down_margin, up_margin
    if params.direction == "two_way":
        return min(down_rx, up_rx), min(down_margin, up_margin), down_margin, up_margin
    raise ValueError(
        f"Invalid direction '{params.direction}'. Expected one of {VALID_DIRECTIONS}."
    )


def _compute_link_power_and_margin(
    params: ViewshedEvalParams,
    fspl_db: float,
    diff_loss_db: float,
    az_loss_db: float,
) -> Tuple[float, float, Optional[float], Optional[float]]:
    """Compute (rx_power_dbm, link_margin_db, down_margin_out, up_margin_out)."""
    if _is_symmetric_default(params):
        radio = params.radio
        total_loss_db = (
            fspl_db + diff_loss_db + radio.environmental_clutter_db + az_loss_db
            if fspl_db > 0.0 or diff_loss_db > 0.0
            else az_loss_db
        )
        rx_power_dbm = (
            radio.tx_power_dbm
            + 2.0 * radio.antenna_gain_dbi
            - 2.0 * radio.cable_loss_db
            - total_loss_db
        )
        return rx_power_dbm, rx_power_dbm - radio.rx_sensitivity_dbm, None, None

    rx_power_dbm, link_margin_db, down_m, up_m = _compute_directional_link_metrics(
        params=params,
        fspl_db=fspl_db,
        diff_loss_db=diff_loss_db,
        az_loss_db=az_loss_db,
    )
    has_client = params.client_radio is not None
    return (
        rx_power_dbm,
        link_margin_db,
        round(down_m, 2) if has_client else None,
        round(up_m, 2) if has_client else None,
    )


def _resolve_target_transect(
    repeater: SiteCandidate,
    target: TargetGridPoint,
    profile: Optional[ElevationProfile],
    params: ViewshedEvalParams,
) -> Tuple[float, List[ElevationPoint]]:
    """Resolve distance_km and terrain elevation points for a repeater-target pair."""
    if profile is not None and len(profile.points) >= 2:
        dist_km = (
            profile.distance_km
            if profile.distance_km > 0.0
            else haversine_distance_km(repeater.location, target.coordinate)
        )
        return dist_km, profile.points

    dist_km = haversine_distance_km(repeater.location, target.coordinate)
    points = sample_transect_points(
        source_coord=repeater.location,
        target_coord=target.coordinate,
        elevation_fn=params.elevation_fn,
        num_samples=params.num_samples,
    )
    return dist_km, points


def _compute_azimuth_loss(
    repeater: SiteCandidate,
    target: TargetGridPoint,
    params: ViewshedEvalParams,
) -> float:
    """Compute combined TX and optional client RX azimuth pattern attenuation in dB."""
    az_fwd = forward_azimuth_deg(repeater.location, target.coordinate)
    az_loss_db = calculate_azimuth_pattern_loss_db(az_fwd, params.radio.antenna_pattern)
    if params.client_radio is not None and params.client_radio.antenna_pattern is not None:
        az_rev = forward_azimuth_deg(target.coordinate, repeater.location)
        az_loss_db += calculate_azimuth_pattern_loss_db(
            az_rev, params.client_radio.antenna_pattern
        )
    return az_loss_db


def _evaluate_transect_obstruction(
    points: Sequence[ElevationPoint],
    total_dist_m: float,
    tx_alt_m: float,
    rx_alt_m: float,
    wavelength_m: float,
) -> Tuple[bool, float, float]:
    """Evaluate intermediate terrain samples for LOS, Fresnel clearance, and diffraction nu."""
    min_fresnel_ratio = float("inf")
    max_nu = -float("inf")
    has_los = True

    for pt in points[1:-1]:
        d1 = pt.distance_m
        d2 = total_dist_m - d1
        if d1 <= 0.0 or d2 <= 0.0:
            continue

        frac = d1 / total_dist_m
        los_height_m = tx_alt_m + frac * (rx_alt_m - tx_alt_m)
        earth_bulge_m = (d1 * d2) / (2.0 * EFFECTIVE_EARTH_RADIUS_M)
        clearance_m = los_height_m - (pt.elevation_m + earth_bulge_m)
        if clearance_m < 0.0:
            has_los = False

        fresnel_r1_m = math.sqrt((wavelength_m * d1 * d2) / total_dist_m)
        if fresnel_r1_m > 0.0:
            min_fresnel_ratio = min(min_fresnel_ratio, clearance_m / fresnel_r1_m)

        nu = (-clearance_m) * math.sqrt((2.0 * total_dist_m) / (wavelength_m * d1 * d2))
        max_nu = max(max_nu, nu)

    if min_fresnel_ratio == float("inf"):
        min_fresnel_ratio = 1.0
    if max_nu == -float("inf"):
        max_nu = -2.0
    return has_los, min_fresnel_ratio, max_nu


def evaluate_target_coverage(
    repeater: SiteCandidate,
    target: TargetGridPoint,
    radio: RadioConfig,
    elevation_fn: Optional[Callable[[float, float], float]] = None,
    profile: Optional[ElevationProfile] = None,
    num_samples: int = 25,
    min_margin_db: float = 6.0,
    require_los: bool = False,
    client_radio: Optional[RadioConfig] = None,
    client_rx_height_m: Optional[float] = None,
    client_env_loss_db: float = 0.0,
    site_noise_penalty_db: float = 0.0,
    direction: str = "downlink",
) -> TargetCoveragePoint:
    """Evaluate point-to-point terrain viewshed and RF link margin from repeater to target."""
    if direction not in VALID_DIRECTIONS:
        raise ValueError(
            f"Invalid direction '{direction}'. Expected one of {VALID_DIRECTIONS}."
        )

    params = ViewshedEvalParams(
        radio=radio,
        elevation_fn=elevation_fn,
        num_samples=num_samples,
        min_margin_db=min_margin_db,
        require_los=require_los,
        client_radio=client_radio,
        client_rx_height_m=client_rx_height_m,
        client_env_loss_db=client_env_loss_db,
        site_noise_penalty_db=site_noise_penalty_db,
        direction=direction,
    )
    distance_km, points = _resolve_target_transect(repeater, target, profile, params)
    total_dist_m = distance_km * 1000.0
    az_loss_db = _compute_azimuth_loss(repeater, target, params)

    if total_dist_m <= 1.0 or len(points) < 2:
        rx_power_dbm, link_margin_db, down_m_out, up_m_out = _compute_link_power_and_margin(
            params, 0.0, 0.0, az_loss_db
        )
        return TargetCoveragePoint(
            target_id=target.target_id,
            coordinate=target.coordinate,
            distance_km=round(distance_km, 4),
            has_line_of_sight=True,
            fresnel_clearance_ratio=1.0,
            estimated_rx_dbm=round(rx_power_dbm, 2),
            link_margin_db=round(link_margin_db, 2),
            is_covered=link_margin_db >= min_margin_db,
            downlink_margin_db=down_m_out,
            uplink_margin_db=up_m_out,
        )

    rx_height = client_rx_height_m if client_rx_height_m is not None else target.rx_height_m
    has_los, min_fresnel_ratio, max_nu = _evaluate_transect_obstruction(
        points=points,
        total_dist_m=total_dist_m,
        tx_alt_m=repeater.location.elevation_m + repeater.mast_height_m,
        rx_alt_m=target.coordinate.elevation_m + rx_height,
        wavelength_m=SPEED_OF_LIGHT_M_S / (radio.frequency_mhz * 1e6),
    )
    fspl_db = _free_space_path_loss_db(distance_km, radio.frequency_mhz)
    diffraction_db = _knife_edge_diffraction_db(max_nu)
    rx_power_dbm, link_margin_db, down_m_out, up_m_out = _compute_link_power_and_margin(
        params, fspl_db, diffraction_db, az_loss_db
    )
    is_covered = (has_los and link_margin_db >= min_margin_db) if require_los else (link_margin_db >= min_margin_db)

    return TargetCoveragePoint(
        target_id=target.target_id,
        coordinate=target.coordinate,
        distance_km=round(distance_km, 4),
        has_line_of_sight=has_los,
        fresnel_clearance_ratio=round(min_fresnel_ratio, 4),
        estimated_rx_dbm=round(rx_power_dbm, 2),
        link_margin_db=round(link_margin_db, 2),
        is_covered=is_covered,
        downlink_margin_db=down_m_out,
        uplink_margin_db=up_m_out,
    )


def _evaluate_viewshed_targets(
    repeater: SiteCandidate,
    targets: Sequence[TargetGridPoint],
    profile_map: Dict[str, ElevationProfile],
    params: ViewshedEvalParams,
) -> Tuple[List[TargetCoveragePoint], List[str], List[str], float, float]:
    """Evaluate all target points and accumulate coverage counts and weights."""
    target_results: List[TargetCoveragePoint] = []
    covered_ids: List[str] = []
    shadowed_ids: List[str] = []
    total_weight = 0.0
    covered_weight = 0.0

    for target in targets:
        cov = evaluate_target_coverage(
            repeater=repeater,
            target=target,
            radio=params.radio,
            elevation_fn=params.elevation_fn,
            profile=profile_map.get(target.target_id),
            num_samples=params.num_samples,
            min_margin_db=params.min_margin_db,
            require_los=params.require_los,
            client_radio=params.client_radio,
            client_rx_height_m=params.client_rx_height_m,
            client_env_loss_db=params.client_env_loss_db,
            site_noise_penalty_db=params.site_noise_penalty_db,
            direction=params.direction,
        )
        target_results.append(cov)
        total_weight += target.population_weight
        if cov.is_covered:
            covered_ids.append(target.target_id)
            covered_weight += target.population_weight
        else:
            shadowed_ids.append(target.target_id)

    return target_results, covered_ids, shadowed_ids, total_weight, covered_weight


def compute_viewshed(
    repeater: SiteCandidate,
    targets: Sequence[TargetGridPoint],
    elevation_fn: Optional[Callable[[float, float], float]] = None,
    profiles_by_target: Optional[Dict[str, ElevationProfile]] = None,
    radio: Optional[RadioConfig] = None,
    min_margin_db: float = 6.0,
    require_los: bool = False,
    num_samples: int = 25,
    client_radio: Optional[RadioConfig] = None,
    client_rx_height_m: Optional[float] = None,
    client_env_loss_db: float = 0.0,
    site_noise_penalty_db: float = 0.0,
    direction: str = "downlink",
) -> Result[ViewshedResult]:
    """Compute a Point-to-Multipoint viewshed coverage report from a repeater across target points."""
    if direction not in VALID_DIRECTIONS:
        return Result.fail(
            code="INVALID_DIRECTION",
            message=f"Invalid viewshed direction '{direction}'. Must be one of {VALID_DIRECTIONS}.",
        )
    if not targets:
        return Result.fail(
            code="EMPTY_TARGET_GRID",
            message="Cannot compute viewshed: targets sequence must contain at least one TargetGridPoint.",
        )
    if num_samples < 2:
        return Result.fail(
            code="INVALID_SAMPLE_COUNT",
            message=f"num_samples must be >= 2 (got {num_samples}).",
        )

    params = ViewshedEvalParams(
        radio=radio if radio is not None else RadioConfig(),
        elevation_fn=elevation_fn,
        num_samples=num_samples,
        min_margin_db=min_margin_db,
        require_los=require_los,
        client_radio=client_radio,
        client_rx_height_m=client_rx_height_m,
        client_env_loss_db=client_env_loss_db,
        site_noise_penalty_db=site_noise_penalty_db,
        direction=direction,
    )
    target_results, covered_ids, shadowed_ids, total_weight, covered_weight = (
        _evaluate_viewshed_targets(repeater, targets, profiles_by_target or {}, params)
    )
    total_targets = len(targets)
    covered_targets = len(covered_ids)
    coverage_fraction = covered_targets / total_targets
    weighted_coverage_fraction = covered_weight / total_weight if total_weight > 0.0 else 0.0

    return Result.success(
        ViewshedResult(
            repeater=repeater,
            total_targets=total_targets,
            covered_targets=covered_targets,
            coverage_fraction=round(coverage_fraction, 4),
            weighted_coverage_fraction=round(weighted_coverage_fraction, 4),
            target_results=target_results,
            covered_target_ids=covered_ids,
            shadowed_target_ids=shadowed_ids,
            direction=direction,
        )
    )


class RadialViewshedPolygonResult(BaseModel):
    """360-degree elevation-occluded radial viewshed footprint."""

    origin_site_id: str
    origin_coordinate: Coordinate
    origin_total_height_m: float
    num_radials: int
    max_range_km: float
    radio_horizon_km: float
    los_polygon: List[List[float]] = Field(
        ..., description="Outer vertices [lat, lon] of line-of-sight perimeter"
    )
    diffracted_polygon: List[List[float]] = Field(
        ..., description="Outer vertices [lat, lon] of diffracted (0dB margin) perimeter"
    )
    los_area_sq_km: float = Field(default=0.0)
    diffracted_area_sq_km: float = Field(default=0.0)
    direction: str = Field(default="downlink")

    @property
    def marginal_area_sq_km(self) -> float:
        """Alias for diffracted_area_sq_km representing outer marginal perimeter area."""
        return self.diffracted_area_sq_km


def _radial_step_diffraction_db(
    dist_km: float,
    d_ridge_m: float,
    obs_drop_m: float,
    frequency_mhz: float,
) -> float:
    """Compute Bullington/knife-edge diffraction loss in dB for a shadowed radial step."""
    d_m = dist_km * 1000.0
    wavelength_m = SPEED_OF_LIGHT_M_S / (frequency_mhz * 1e6)
    d1_m = max(10.0, d_ridge_m)
    d2_m = max(10.0, d_m - d_ridge_m)
    nu = obs_drop_m * math.sqrt((2.0 * d_m) / (wavelength_m * d1_m * d2_m))
    return _knife_edge_diffraction_db(nu)


def _sample_radial_terrain_m(
    coord: Coordinate,
    pt_lat: float,
    pt_lon: float,
    dist_ratio: float,
    elevation_fn: Optional[Callable[[float, float], float]],
) -> float:
    """Sample terrain elevation at a radial step or fall back to synthetic valley decay."""
    if elevation_fn is not None:
        return float(elevation_fn(pt_lat, pt_lon))
    return max(20.0, coord.elevation_m * max(0.1, 1.0 - dist_ratio ** 1.5))


def _trace_single_radial(
    origin: SiteCandidate,
    az_deg: float,
    tx_alt_m: float,
    effective_max_km: float,
    params: ViewshedEvalParams,
) -> Tuple[float, float]:
    """Trace one radial bearing outward and return (los_cutoff_km, diff_cutoff_km)."""
    coord = origin.location
    rx_height_m = max(0.0, params.client_rx_height_m) if params.client_rx_height_m is not None else 2.0
    az_rad = math.radians(az_deg)
    sin_az, cos_az = math.sin(az_rad), math.cos(az_rad)
    cos_origin_lat = max(0.2, math.cos(math.radians(coord.lat)))
    az_loss_db = calculate_azimuth_pattern_loss_db(az_deg, params.radio.antenna_pattern)

    steps = max(10, params.distance_steps)
    step_km = effective_max_km / steps
    max_horizon_elev_angle, d_ridge_m = -1e9, 0.0
    los_cutoff_km, diff_cutoff_km = effective_max_km, effective_max_km

    for s_idx in range(1, steps + 1):
        dist_km = s_idx * step_km
        d_m = dist_km * 1000.0
        pt_lat = coord.lat + (dist_km / 111.32) * cos_az
        pt_lon = coord.lon + (dist_km / (111.32 * cos_origin_lat)) * sin_az
        terr_elev_m = _sample_radial_terrain_m(
            coord, pt_lat, pt_lon, dist_km / effective_max_km, params.elevation_fn
        )
        earth_drop_m = (d_m ** 2) / (2.0 * EFFECTIVE_EARTH_RADIUS_M)
        terrain_angle = (terr_elev_m - tx_alt_m - earth_drop_m) / d_m
        rx_elev_angle = (terr_elev_m + rx_height_m - tx_alt_m - earth_drop_m) / d_m
        fspl_db = _free_space_path_loss_db(dist_km, params.radio.frequency_mhz)

        if rx_elev_angle < max_horizon_elev_angle and d_ridge_m > 0.0:
            if los_cutoff_km == effective_max_km:
                los_cutoff_km = max(0.5, dist_km - step_km)
            diff_loss_db = _radial_step_diffraction_db(
                dist_km, d_ridge_m, (max_horizon_elev_angle - rx_elev_angle) * d_m, params.radio.frequency_mhz
            )
            _, margin_db, _, _ = _compute_link_power_and_margin(params, fspl_db, diff_loss_db, az_loss_db)
            if margin_db < params.min_margin_db and diff_cutoff_km == effective_max_km:
                diff_cutoff_km = dist_km
        else:
            _, margin_db, _, _ = _compute_link_power_and_margin(params, fspl_db, 0.0, az_loss_db)
            if margin_db < params.min_margin_db:
                los_cutoff_km = dist_km if los_cutoff_km == effective_max_km else los_cutoff_km
                diff_cutoff_km = dist_km if diff_cutoff_km == effective_max_km else diff_cutoff_km

        if terrain_angle > max_horizon_elev_angle:
            max_horizon_elev_angle, d_ridge_m = terrain_angle, d_m

    return los_cutoff_km, diff_cutoff_km


def _trace_all_radials(
    origin: SiteCandidate,
    tx_alt_m: float,
    effective_max_km: float,
    params: ViewshedEvalParams,
) -> Tuple[List[List[float]], List[List[float]], float, float]:
    """Trace all 360-degree radials and return (los_poly, diff_poly, los_area, diff_area)."""
    coord = origin.location
    cos_origin_lat = max(0.2, math.cos(math.radians(coord.lat)))
    delta_rad = (2.0 * math.pi) / params.num_radials
    los_poly: List[List[float]] = []
    diff_poly: List[List[float]] = []
    los_area_sum = 0.0
    diff_area_sum = 0.0

    for r_idx in range(params.num_radials):
        az_deg = (360.0 / params.num_radials) * r_idx
        los_cutoff_km, diff_cutoff_km = _trace_single_radial(
            origin, az_deg, tx_alt_m, effective_max_km, params
        )
        az_rad = math.radians(az_deg)
        sin_az, cos_az = math.sin(az_rad), math.cos(az_rad)
        los_poly.append([
            round(coord.lat + (los_cutoff_km / 111.32) * cos_az, 5),
            round(coord.lon + (los_cutoff_km / (111.32 * cos_origin_lat)) * sin_az, 5),
        ])
        diff_poly.append([
            round(coord.lat + (diff_cutoff_km / 111.32) * cos_az, 5),
            round(coord.lon + (diff_cutoff_km / (111.32 * cos_origin_lat)) * sin_az, 5),
        ])
        los_area_sum += 0.5 * (los_cutoff_km ** 2) * delta_rad
        diff_area_sum += 0.5 * (diff_cutoff_km ** 2) * delta_rad

    if los_poly and los_poly[0] != los_poly[-1]:
        los_poly.append(list(los_poly[0]))
    if diff_poly and diff_poly[0] != diff_poly[-1]:
        diff_poly.append(list(diff_poly[0]))
    return los_poly, diff_poly, los_area_sum, diff_area_sum


def compute_radial_viewshed_polygon(
    origin: SiteCandidate,
    num_radials: int = 72,
    max_range_km: float = 60.0,
    radio: Optional[RadioConfig] = None,
    elevation_fn: Optional[Callable[[float, float], float]] = None,
    min_margin_db: float = 0.0,
    distance_steps: int = 30,
    client_radio: Optional[RadioConfig] = None,
    client_rx_height_m: Optional[float] = None,
    client_env_loss_db: float = 0.0,
    site_noise_penalty_db: float = 0.0,
    direction: str = "downlink",
) -> Result[RadialViewshedPolygonResult]:
    """Compute a 360-degree elevation-occluded coverage polygon using radial horizon ray-casting."""
    if direction not in VALID_DIRECTIONS:
        return Result.fail(
            code="INVALID_DIRECTION",
            message=f"Invalid viewshed direction '{direction}'. Must be one of {VALID_DIRECTIONS}.",
        )

    clamped_radials = max(8, num_radials)
    params = ViewshedEvalParams(
        radio=radio if radio is not None else RadioConfig(),
        elevation_fn=elevation_fn,
        min_margin_db=min_margin_db,
        client_radio=client_radio,
        client_rx_height_m=client_rx_height_m,
        client_env_loss_db=client_env_loss_db,
        site_noise_penalty_db=site_noise_penalty_db,
        direction=direction,
        num_radials=clamped_radials,
        max_range_km=max_range_km,
        distance_steps=distance_steps,
    )
    coord = origin.location
    tx_alt_m = max(1.0, coord.elevation_m + origin.mast_height_m)
    rx_height_m = max(0.0, client_rx_height_m) if client_rx_height_m is not None else 2.0
    d_tx_horiz_km = math.sqrt(2.0 * EFFECTIVE_EARTH_RADIUS_M * tx_alt_m) / 1000.0
    d_rx_horiz_km = math.sqrt(2.0 * EFFECTIVE_EARTH_RADIUS_M * rx_height_m) / 1000.0
    radio_horiz_km = round(d_tx_horiz_km + d_rx_horiz_km, 2)
    effective_max_km = min(max_range_km, max(12.0, radio_horiz_km))

    los_poly, diff_poly, los_area_sum, diff_area_sum = _trace_all_radials(
        origin, tx_alt_m, effective_max_km, params
    )
    return Result.success(
        RadialViewshedPolygonResult(
            origin_site_id=origin.site_id,
            origin_coordinate=coord,
            origin_total_height_m=round(tx_alt_m, 1),
            num_radials=clamped_radials,
            max_range_km=round(effective_max_km, 1),
            radio_horizon_km=radio_horiz_km,
            los_polygon=los_poly,
            diffracted_polygon=diff_poly,
            los_area_sq_km=round(los_area_sum, 1),
            diffracted_area_sq_km=round(diff_area_sum, 1),
            direction=direction,
        )
    )


class HighpointSnapResult(BaseModel):
    """Result of snapping a candidate coordinate to the highest nearby terrain point."""

    origin: Coordinate
    snapped: Coordinate
    gain_m: float
    offset_m: float
    samples_checked: int


def _scan_highpoint_grid(
    origin: Coordinate,
    origin_elev: float,
    elevation_fn: Callable[[float, float], float],
    radius_m: float,
    step_m: float,
) -> Tuple[float, float, float, float, int]:
    """Scan local circular grid around origin and return (best_elev, best_dist_m, best_lat, best_lon, samples)."""
    cos_origin_lat = max(1e-6, math.cos(math.radians(origin.lat)))
    meters_per_deg_lat = 111_320.0
    meters_per_deg_lon = 111_320.0 * cos_origin_lat
    max_steps = int(math.floor((radius_m / step_m) + 1e-9))
    radius_sq_limit = (radius_m * radius_m) * (1.0 + 1e-9)

    best_elev = origin_elev
    best_dist_m = 0.0
    best_lat, best_lon = origin.lat, origin.lon
    samples_checked = 0

    for ix in range(-max_steps, max_steps + 1):
        dx = ix * step_m
        for iy in range(-max_steps, max_steps + 1):
            dy = iy * step_m
            if (dx * dx + dy * dy) > radius_sq_limit:
                continue
            sample_lat = origin.lat + (dy / meters_per_deg_lat)
            if sample_lat < -90.0 or sample_lat > 90.0:
                continue
            samples_checked += 1
            if ix == 0 and iy == 0:
                continue
            sample_lon = origin.lon + (dx / meters_per_deg_lon)
            dist_m = math.hypot(dx, dy)
            elev = float(elevation_fn(sample_lat, sample_lon))
            if elev > best_elev or (elev == best_elev and dist_m < best_dist_m):
                best_elev, best_dist_m, best_lat, best_lon = elev, dist_m, sample_lat, sample_lon

    return best_elev, best_dist_m, best_lat, best_lon, samples_checked


def find_local_highpoint(
    origin: Coordinate,
    elevation_fn: Callable[[float, float], float],
    radius_m: float = 500.0,
    step_m: float = 50.0,
) -> Result[HighpointSnapResult]:
    """Snap a candidate coordinate to the highest terrain point within a local radius."""
    if radius_m <= 0.0 or step_m <= 0.0:
        return Result.fail(
            code="INVALID_SEARCH_GRID",
            message=f"Search radius and step must be > 0 (got radius_m={radius_m}, step_m={step_m}).",
        )

    origin_elev = float(elevation_fn(origin.lat, origin.lon))
    origin_coord_with_elev = Coordinate(lat=origin.lat, lon=origin.lon, elevation_m=origin_elev)
    best_elev, best_dist_m, best_lat, best_lon, samples_checked = _scan_highpoint_grid(
        origin, origin_elev, elevation_fn, radius_m, step_m
    )

    return Result.success(
        HighpointSnapResult(
            origin=origin_coord_with_elev,
            snapped=Coordinate(lat=best_lat, lon=best_lon, elevation_m=best_elev),
            gain_m=round(best_elev - origin_elev, 2),
            offset_m=round(best_dist_m, 2),
            samples_checked=samples_checked,
        )
    )


class HorizonSkylinePoint(BaseModel):
    """Maximum k=4/3 curvature-adjusted terrain horizon obstruction along one azimuth."""

    azimuth_deg: float
    horizon_angle_deg: float
    obstruction_dist_km: float
    obstruction_elev_m: float


def _scan_azimuth_horizon(
    origin: Coordinate,
    tx_alt_m: float,
    az_deg: float,
    max_radius_km: float,
    radial_steps: int,
    elevation_fn: Callable[[float, float], float],
) -> HorizonSkylinePoint:
    """Scan terrain along a single azimuth bearing and return its horizon obstruction."""
    cos_origin_lat = max(0.2, math.cos(math.radians(origin.lat)))
    step_km = max_radius_km / radial_steps
    az_rad = math.radians(az_deg)
    sin_az, cos_az = math.sin(az_rad), math.cos(az_rad)

    max_angle_deg = -math.inf
    best_dist_km = step_km
    best_elev_m = origin.elevation_m

    for step in range(1, radial_steps + 1):
        dist_km = step * step_km
        d_m = dist_km * 1000.0
        pt_lat = origin.lat + (dist_km / 111.32) * cos_az
        pt_lon = origin.lon + (dist_km / (111.32 * cos_origin_lat)) * sin_az
        terrain_m = float(elevation_fn(pt_lat, pt_lon))
        bulge_m = (d_m ** 2) / (2.0 * EFFECTIVE_EARTH_RADIUS_M)
        angle_deg = math.degrees(math.atan2(terrain_m - bulge_m - tx_alt_m, d_m))
        if angle_deg > max_angle_deg:
            max_angle_deg, best_dist_km, best_elev_m = angle_deg, dist_km, terrain_m

    return HorizonSkylinePoint(
        azimuth_deg=az_deg,
        horizon_angle_deg=round(max_angle_deg, 3),
        obstruction_dist_km=round(best_dist_km, 2),
        obstruction_elev_m=round(best_elev_m, 1),
    )


def compute_horizon_skyline(
    origin: Coordinate,
    mast_height_m: float,
    elevation_fn: Callable[[float, float], float],
    max_radius_km: float = 30.0,
    azimuth_step_deg: int = 10,
    radial_steps: int = 40,
) -> List[HorizonSkylinePoint]:
    """Compute a 360-degree horizon skyline profile from origin with k=4/3 Earth curvature."""
    if azimuth_step_deg <= 0 or max_radius_km <= 0.0 or radial_steps <= 0:
        return []

    origin_elev = (
        origin.elevation_m
        if origin.elevation_m != 0.0
        else float(elevation_fn(origin.lat, origin.lon))
    )
    tx_alt_m = origin_elev + mast_height_m
    skyline: List[HorizonSkylinePoint] = []
    az_idx = 0
    while (az_deg := float(az_idx * azimuth_step_deg)) < 360.0 - 1e-9:
        az_idx += 1
        skyline.append(
            _scan_azimuth_horizon(
                origin, tx_alt_m, az_deg, max_radius_km, radial_steps, elevation_fn
            )
        )
    return skyline
