"""Property-based behavioral characterization oracles for MeshScout Wave 1.

Covers six L1/L2 behavioral oracle families prior to Wave 2 parser decomposition:
1. FSPL and Bullington diffraction/path-loss monotonicity with distance and obstacle height.
2. Fresnel zone radius and clearance reciprocity/symmetry between endpoints A-to-B and B-to-A.
3. Coordinate and RegionalBounds WGS84 range acceptance and inverted/out-of-range rejection.
4. Meshtastic djb2 channel-slot determinism and bounded slot indices across band plans.
5. Canadian ISED 1-arcsecond station collapse idempotence and max-height/licensee preservation.
6. 50-meter Overpass civic high-site spatial suppression against FCC/ISED towers with ODbL isolation.
"""

from __future__ import annotations

import io
import math
from pathlib import Path
import tempfile
from typing import List, Optional, Tuple

from pydantic import ValidationError
import pytest

hypothesis = pytest.importorskip("hypothesis")
hypothesis.configuration.set_hypothesis_home_dir(
    Path(tempfile.gettempdir()) / "meshscout_hypothesis_cache"
)
from hypothesis import given, settings, strategies as st

from meshscout.adapters.civic_highsites import (
    harvest_civic_features_from_geojson,
    overpass_json_to_geojson,
)
from meshscout.adapters.ised_sms import parse_ised_sms_records
from meshscout.adapters.pack_builder import (
    haversine_distance_m as pack_haversine_distance_m,
    ingest_civic_candidates_with_suppression,
    is_spatially_suppressed,
)
from meshscout.core.contracts import (
    AccessDifficulty,
    Coordinate,
    ElevationPoint,
    ElevationProfile,
    RadioConfig,
    RegionalBounds,
    SiteCandidate,
    SiteType,
)
from meshscout.core.fresnel import (
    EARTH_RADIUS_M,
    analyze_fresnel_clearance,
    earth_curvature_bulge_m,
    first_fresnel_radius_m,
    knife_edge_diffraction_nu,
)
from meshscout.core.itm import (
    bullington_diffraction_loss_db,
    evaluate_point_to_point_link,
    free_space_path_loss_db,
    knife_edge_diffraction_loss_db,
)
from meshscout.core.presets import MESHTASTIC_BAND_PLANS
from meshscout.core.tower_registry import UnifiedTowerRegistry
from meshscout.core.traffic import compute_meshtastic_channel_slot

ORACLE_SETTINGS = settings(
    max_examples=75,
    deadline=None,
    derandomize=True,
    database=None,
)

_SHARED_MEMORY_REGISTRY: Optional[UnifiedTowerRegistry] = None


def _get_clean_memory_registry() -> UnifiedTowerRegistry:
    """Return a clean in-memory UnifiedTowerRegistry without repeated DDL or disk stat overhead."""
    global _SHARED_MEMORY_REGISTRY
    if _SHARED_MEMORY_REGISTRY is None:
        _SHARED_MEMORY_REGISTRY = UnifiedTowerRegistry(db_path=":memory:")
    with _SHARED_MEMORY_REGISTRY.conn:
        _SHARED_MEMORY_REGISTRY.conn.execute("DELETE FROM towers;")
    return _SHARED_MEMORY_REGISTRY


def _make_site(
    site_id: str,
    lat: float,
    lon: float,
    elevation_m: float,
    mast_height_m: float = 10.0,
) -> SiteCandidate:
    """Create a minimal deterministic SiteCandidate for property tests."""
    return SiteCandidate(
        site_id=site_id,
        name=f"Site {site_id}",
        location=Coordinate(lat=lat, lon=lon, elevation_m=elevation_m),
        site_type=SiteType.MOUNTAIN_PEAK,
        mast_height_m=mast_height_m,
    )


def _build_five_point_profile(
    distance_km: float,
    base_elev_m: float,
    mast_m: float,
    mid_elev_m: float,
) -> ElevationProfile:
    """Construct a 5-sample elevation profile with a central terrain obstacle."""
    total_m = distance_km * 1000.0
    elevs = [base_elev_m, base_elev_m, mid_elev_m, base_elev_m, base_elev_m]
    points: List[ElevationPoint] = []
    for idx, z_m in enumerate(elevs):
        frac = idx / 4.0
        lat = 44.40 + 0.10 * frac
        lon = -73.10 + 0.10 * frac
        points.append(
            ElevationPoint(
                distance_m=frac * total_m,
                elevation_m=z_m,
                coordinate=Coordinate(lat=lat, lon=lon, elevation_m=z_m),
            )
        )
    src = _make_site("SRC", 44.40, -73.10, base_elev_m, mast_m)
    tgt = _make_site("TGT", 44.50, -73.00, base_elev_m, mast_m)
    return ElevationProfile(
        source_site=src,
        target_site=tgt,
        distance_km=distance_km,
        points=points,
    )


def _build_reversible_profiles(
    distance_km: float,
    endpoints: Tuple[float, float, float, float],
    intermediate_elevs: List[float],
) -> Tuple[ElevationProfile, ElevationProfile]:
    """Build forward (A->B) and exact reversed (B->A) profiles for asymmetric terrain."""
    elev_a, mast_a, elev_b, mast_b = endpoints
    total_m = distance_km * 1000.0
    all_elevs = [elev_a, *intermediate_elevs, elev_b]
    n_seg = len(all_elevs) - 1

    site_a = _make_site("SITE-A", 44.30, -73.20, elev_a, mast_a)
    site_b = _make_site("SITE-B", 44.60, -72.80, elev_b, mast_b)

    fwd_pts: List[ElevationPoint] = []
    for idx, z_m in enumerate(all_elevs):
        frac = idx / n_seg
        coord = Coordinate(
            lat=44.30 + 0.30 * frac,
            lon=-73.20 + 0.40 * frac,
            elevation_m=z_m,
        )
        fwd_pts.append(ElevationPoint(distance_m=frac * total_m, elevation_m=z_m, coordinate=coord))

    rev_pts = [
        ElevationPoint(
            distance_m=max(0.0, total_m - pt.distance_m),
            elevation_m=pt.elevation_m,
            coordinate=pt.coordinate,
        )
        for pt in reversed(fwd_pts)
    ]
    prof_ab = ElevationProfile(source_site=site_a, target_site=site_b, distance_km=distance_km, points=fwd_pts)
    prof_ba = ElevationProfile(source_site=site_b, target_site=site_a, distance_km=distance_km, points=rev_pts)
    return prof_ab, prof_ba


def _make_tafl_row(
    callsign_id: str,
    prov: str,
    latlon: Tuple[float, float],
    elev_height_freq: Tuple[float, float, float],
    licensee: str,
) -> str:
    """Format a 61-column headerless Canadian ISED TAFL_LTAF.csv record."""
    lat, lon = latlon
    elevation_m, height_m, freq_mhz = elev_height_freq
    cols = [""] * 61
    cols[0] = "TX"
    cols[2] = callsign_id
    cols[4] = f"{freq_mhz:.4f}"
    cols[31] = "MONT-ROYAL RELAY"
    cols[39] = prov
    cols[40] = f"{lat:.7f}"
    cols[41] = f"{lon:.7f}"
    cols[42] = f"{elevation_m:.2f}"
    cols[43] = f"{height_m:.2f}"
    cols[54] = licensee
    return ",".join(f'"{c}"' for c in cols)


def _offset_coordinate_m(
    lat: float,
    lon: float,
    distance_m: float,
    bearing_deg: float,
) -> Tuple[float, float]:
    """Displace a WGS84 coordinate by a small local planar distance and bearing."""
    bearing_rad = math.radians(bearing_deg)
    d_north_m = distance_m * math.cos(bearing_rad)
    d_east_m = distance_m * math.sin(bearing_rad)
    d_lat = (d_north_m / EARTH_RADIUS_M) * (180.0 / math.pi)
    cos_lat = max(math.cos(math.radians(lat)), 0.1)
    d_lon = (d_east_m / (EARTH_RADIUS_M * cos_lat)) * (180.0 / math.pi)
    return lat + d_lat, lon + d_lon


# ---------------------------------------------------------------------------
# Oracle Family A: FSPL and Bullington diffraction/path-loss monotonicity
# ---------------------------------------------------------------------------


@ORACLE_SETTINGS
@given(
    base_km=st.floats(min_value=0.05, max_value=80.0, allow_nan=False, allow_infinity=False),
    delta_km=st.floats(min_value=0.01, max_value=40.0, allow_nan=False, allow_infinity=False),
    freq_mhz=st.floats(min_value=144.0, max_value=5850.0, allow_nan=False, allow_infinity=False),
    nu_base=st.floats(min_value=-4.0, max_value=6.0, allow_nan=False, allow_infinity=False),
    nu_delta=st.floats(min_value=0.0, max_value=4.0, allow_nan=False, allow_infinity=False),
)
def test_fspl_and_knife_edge_monotonicity(
    base_km: float,
    delta_km: float,
    freq_mhz: float,
    nu_base: float,
    nu_delta: float,
) -> None:
    """FSPL strictly increases with distance/frequency and J(nu) is monotonic in nu."""
    loss_near = free_space_path_loss_db(base_km, freq_mhz)
    loss_far = free_space_path_loss_db(base_km + delta_km, freq_mhz)
    loss_higher_freq = free_space_path_loss_db(base_km, freq_mhz + 10.0)
    loss_double_dist = free_space_path_loss_db(base_km * 2.0, freq_mhz)

    assert loss_far > loss_near
    assert loss_higher_freq > loss_near
    assert math.isclose(loss_double_dist - loss_near, 20.0 * math.log10(2.0), rel_tol=1e-9)

    j_low = knife_edge_diffraction_loss_db(nu_base)
    j_high = knife_edge_diffraction_loss_db(nu_base + nu_delta)
    assert j_low >= 0.0
    assert j_high >= j_low - 1e-12
    if nu_base <= -0.78:
        assert j_low == 0.0


@ORACLE_SETTINGS
@given(
    distance_km=st.floats(min_value=1.0, max_value=35.0, allow_nan=False, allow_infinity=False),
    base_elev_m=st.floats(min_value=50.0, max_value=900.0, allow_nan=False, allow_infinity=False),
    mast_m=st.floats(min_value=5.0, max_value=40.0, allow_nan=False, allow_infinity=False),
    ridge_offset_m=st.floats(min_value=0.0, max_value=250.0, allow_nan=False, allow_infinity=False),
    extra_ridge_m=st.floats(min_value=0.5, max_value=200.0, allow_nan=False, allow_infinity=False),
)
def test_bullington_and_link_path_loss_obstacle_monotonicity(
    distance_km: float,
    base_elev_m: float,
    mast_m: float,
    ridge_offset_m: float,
    extra_ridge_m: float,
) -> None:
    """Raising a central terrain obstacle monotonically increases diffraction and total path loss."""
    prof_low = _build_five_point_profile(distance_km, base_elev_m, mast_m, base_elev_m + ridge_offset_m)
    prof_high = _build_five_point_profile(
        distance_km,
        base_elev_m,
        mast_m,
        base_elev_m + ridge_offset_m + extra_ridge_m,
    )

    bull_low, ratio_low, los_low = bullington_diffraction_loss_db(prof_low, frequency_mhz=915.0)
    bull_high, ratio_high, los_high = bullington_diffraction_loss_db(prof_high, frequency_mhz=915.0)

    assert bull_high >= bull_low - 1e-9
    assert ratio_high < ratio_low
    if not los_low:
        assert not los_high

    radio = RadioConfig(frequency_mhz=915.0)
    res_low = evaluate_point_to_point_link(prof_low, radio=radio)
    res_high = evaluate_point_to_point_link(prof_high, radio=radio)
    assert res_low.ok and res_low.value is not None
    assert res_high.ok and res_high.value is not None
    assert res_high.value.total_path_loss_db >= res_low.value.total_path_loss_db - 1e-4
    assert res_high.value.link_margin_db <= res_low.value.link_margin_db + 1e-4


# ---------------------------------------------------------------------------
# Oracle Family B: Fresnel zone radius and clearance reciprocity/symmetry
# ---------------------------------------------------------------------------


@ORACLE_SETTINGS
@given(
    d1_m=st.floats(min_value=1.0, max_value=50_000.0, allow_nan=False, allow_infinity=False),
    d2_m=st.floats(min_value=1.0, max_value=50_000.0, allow_nan=False, allow_infinity=False),
    freq_mhz=st.floats(min_value=144.0, max_value=5850.0, allow_nan=False, allow_infinity=False),
    k_factor=st.floats(min_value=0.8, max_value=2.0, allow_nan=False, allow_infinity=False),
    h_obs_m=st.floats(min_value=-150.0, max_value=150.0, allow_nan=False, allow_infinity=False),
)
def test_fresnel_scalar_helpers_endpoint_symmetry(
    d1_m: float,
    d2_m: float,
    freq_mhz: float,
    k_factor: float,
    h_obs_m: float,
) -> None:
    """First Fresnel radius, Earth bulge, and knife-edge nu are invariant under d1/d2 swap."""
    f1_ab = first_fresnel_radius_m(d1_m, d2_m, frequency_mhz=freq_mhz)
    f1_ba = first_fresnel_radius_m(d2_m, d1_m, frequency_mhz=freq_mhz)
    assert f1_ab > 0.0
    assert math.isclose(f1_ab, f1_ba, rel_tol=1e-12)

    bulge_ab = earth_curvature_bulge_m(d1_m, d2_m, k_factor=k_factor)
    bulge_ba = earth_curvature_bulge_m(d2_m, d1_m, k_factor=k_factor)
    assert bulge_ab > 0.0
    assert math.isclose(bulge_ab, bulge_ba, rel_tol=1e-12)

    nu_ab = knife_edge_diffraction_nu(h_obs_m, d1_m, d2_m, frequency_mhz=freq_mhz)
    nu_ba = knife_edge_diffraction_nu(h_obs_m, d2_m, d1_m, frequency_mhz=freq_mhz)
    assert math.isclose(nu_ab, nu_ba, rel_tol=1e-12, abs_tol=1e-12)


@ORACLE_SETTINGS
@given(
    distance_km=st.floats(min_value=0.5, max_value=40.0, allow_nan=False, allow_infinity=False),
    endpoints=st.tuples(
        st.floats(min_value=20.0, max_value=1400.0, allow_nan=False, allow_infinity=False),
        st.floats(min_value=2.0, max_value=50.0, allow_nan=False, allow_infinity=False),
        st.floats(min_value=20.0, max_value=1400.0, allow_nan=False, allow_infinity=False),
        st.floats(min_value=2.0, max_value=50.0, allow_nan=False, allow_infinity=False),
    ),
    intermediate_elevs=st.lists(
        st.floats(min_value=0.0, max_value=1500.0, allow_nan=False, allow_infinity=False),
        min_size=1,
        max_size=7,
    ),
    freq_mhz=st.sampled_from([433.0, 868.0, 906.875, 915.0, 2400.0]),
)
def test_fresnel_and_bullington_profile_reversal_reciprocity(
    distance_km: float,
    endpoints: Tuple[float, float, float, float],
    intermediate_elevs: List[float],
    freq_mhz: float,
) -> None:
    """Reversing an asymmetric A->B profile to B->A preserves Fresnel clearance and diffraction."""
    prof_ab, prof_ba = _build_reversible_profiles(distance_km, endpoints, intermediate_elevs)

    fres_ab = analyze_fresnel_clearance(prof_ab, frequency_mhz=freq_mhz)
    fres_ba = analyze_fresnel_clearance(prof_ba, frequency_mhz=freq_mhz)
    assert fres_ab.ok and fres_ab.value is not None
    assert fres_ba.ok and fres_ba.value is not None

    val_ab = fres_ab.value
    val_ba = fres_ba.value
    assert math.isclose(val_ab.min_clearance_m, val_ba.min_clearance_m, rel_tol=1e-9, abs_tol=1e-9)
    assert math.isclose(val_ab.min_clearance_ratio, val_ba.min_clearance_ratio, rel_tol=1e-9, abs_tol=1e-9)
    assert math.isclose(val_ab.max_knife_edge_nu, val_ba.max_knife_edge_nu, rel_tol=1e-9, abs_tol=1e-9)

    for pa_fwd, pa_rev in zip(val_ab.point_analyses, reversed(val_ba.point_analyses)):
        assert math.isclose(pa_fwd.first_fresnel_radius_m, pa_rev.first_fresnel_radius_m, rel_tol=1e-9, abs_tol=1e-9)
        assert math.isclose(pa_fwd.clearance_m, pa_rev.clearance_m, rel_tol=1e-9, abs_tol=1e-9)

    bull_ab, ratio_ab, _ = bullington_diffraction_loss_db(prof_ab, frequency_mhz=freq_mhz)
    bull_ba, ratio_ba, _ = bullington_diffraction_loss_db(prof_ba, frequency_mhz=freq_mhz)
    assert math.isclose(bull_ab, bull_ba, rel_tol=1e-7, abs_tol=1e-7)
    assert math.isclose(ratio_ab, ratio_ba, rel_tol=1e-7, abs_tol=1e-7)


# ---------------------------------------------------------------------------
# Oracle Family C: Coordinate and RegionalBounds validation
# ---------------------------------------------------------------------------


@ORACLE_SETTINGS
@given(
    min_lat=st.floats(min_value=-89.0, max_value=88.0, allow_nan=False, allow_infinity=False),
    lat_span=st.floats(min_value=0.01, max_value=10.0, allow_nan=False, allow_infinity=False),
    min_lon=st.floats(min_value=-179.0, max_value=170.0, allow_nan=False, allow_infinity=False),
    lon_span=st.floats(min_value=0.01, max_value=15.0, allow_nan=False, allow_infinity=False),
    elev_m=st.floats(min_value=-400.0, max_value=8848.0, allow_nan=False, allow_infinity=False),
)
def test_coordinate_and_regional_bounds_valid_acceptance(
    min_lat: float,
    lat_span: float,
    min_lon: float,
    lon_span: float,
    elev_m: float,
) -> None:
    """Valid WGS84 coordinates and strictly ordered RegionalBounds are accepted and classify containment."""
    max_lat = min(90.0, min_lat + lat_span)
    max_lon = min(180.0, min_lon + lon_span)
    bounds = RegionalBounds(
        name="Property_Region",
        min_lat=min_lat,
        max_lat=max_lat,
        min_lon=min_lon,
        max_lon=max_lon,
    )
    mid_coord = Coordinate(
        lat=(min_lat + max_lat) / 2.0,
        lon=(min_lon + max_lon) / 2.0,
        elevation_m=elev_m,
    )
    corner_coord = Coordinate(lat=min_lat, lon=max_lon, elevation_m=elev_m)
    assert bounds.contains(mid_coord) is True
    assert bounds.contains(corner_coord) is True

    if max_lat < 89.9:
        outside_north = Coordinate(lat=max_lat + 0.05, lon=mid_coord.lon)
        assert bounds.contains(outside_north) is False
    if min_lon > -179.9:
        outside_west = Coordinate(lat=mid_coord.lat, lon=min_lon - 0.05)
        assert bounds.contains(outside_west) is False


@ORACLE_SETTINGS
@given(
    bad_lat=st.one_of(
        st.floats(min_value=-1000.0, max_value=-90.0001, allow_nan=False, allow_infinity=False),
        st.floats(min_value=90.0001, max_value=1000.0, allow_nan=False, allow_infinity=False),
    ),
    bad_lon=st.one_of(
        st.floats(min_value=-1000.0, max_value=-180.0001, allow_nan=False, allow_infinity=False),
        st.floats(min_value=180.0001, max_value=1000.0, allow_nan=False, allow_infinity=False),
    ),
    valid_lat=st.floats(min_value=-80.0, max_value=80.0, allow_nan=False, allow_infinity=False),
    valid_lon=st.floats(min_value=-170.0, max_value=170.0, allow_nan=False, allow_infinity=False),
    delta=st.floats(min_value=0.0, max_value=10.0, allow_nan=False, allow_infinity=False),
)
def test_coordinate_and_regional_bounds_invalid_rejection(
    bad_lat: float,
    bad_lon: float,
    valid_lat: float,
    valid_lon: float,
    delta: float,
) -> None:
    """Out-of-range WGS84 coordinates and inverted or equal min/max RegionalBounds raise ValidationError."""
    with pytest.raises(ValidationError):
        Coordinate(lat=bad_lat, lon=valid_lon)
    with pytest.raises(ValidationError):
        Coordinate(lat=valid_lat, lon=bad_lon)
    with pytest.raises(ValidationError):
        RegionalBounds(
            name="Inverted_Lat",
            min_lat=valid_lat,
            max_lat=max(-90.0, valid_lat - delta),
            min_lon=valid_lon - 1.0,
            max_lon=valid_lon + 1.0,
        )
    with pytest.raises(ValidationError):
        RegionalBounds(
            name="Inverted_Lon",
            min_lat=valid_lat - 1.0,
            max_lat=valid_lat + 1.0,
            min_lon=valid_lon,
            max_lon=max(-180.0, valid_lon - delta),
        )
    with pytest.raises(ValidationError):
        RegionalBounds(
            name="Out_Of_Range_Bounds",
            min_lat=bad_lat,
            max_lat=85.0,
            min_lon=-75.0,
            max_lon=-70.0,
        )


# ---------------------------------------------------------------------------
# Oracle Family D: djb2 Meshtastic channel-slot determinism & bounded range
# ---------------------------------------------------------------------------


@ORACLE_SETTINGS
@given(
    channel_name=st.text(
        alphabet=st.characters(min_codepoint=32, max_codepoint=0x03FF),
        min_size=0,
        max_size=48,
    ),
    region_code=st.sampled_from(["US", "CA", "ANZ", "EU_868", " us ", "ca", "anz", "eu_868"]),
    bandwidth_khz=st.sampled_from([62.5, 125.0, 250.0, 500.0]),
)
def test_djb2_channel_slot_determinism_and_bounded_range(
    channel_name: str,
    region_code: str,
    bandwidth_khz: float,
) -> None:
    """djb2 channel slot derivation is deterministic and strictly bounded within regional band plans."""
    res_first = compute_meshtastic_channel_slot(
        channel_name=channel_name,
        region_code=region_code,
        bandwidth_khz=bandwidth_khz,
        explicit_channel_num=0,
    )
    res_second = compute_meshtastic_channel_slot(
        channel_name=channel_name,
        region_code=region_code,
        bandwidth_khz=bandwidth_khz,
        explicit_channel_num=0,
    )
    assert res_first.ok and res_first.value is not None
    assert res_first == res_second

    plan = res_first.value
    norm_region = region_code.strip().upper()
    f_start, f_end = MESHTASTIC_BAND_PLANS[norm_region]
    assert plan.region_code == norm_region
    assert 0 <= plan.hash_uint32 <= 0xFFFFFFFF
    assert plan.num_channels >= 1
    assert 0 <= plan.slot_index < plan.num_channels
    assert plan.frequency_slot == plan.slot_index + 1

    if bandwidth_khz <= (f_end - f_start) * 1000.0 + 1e-6:
        assert f_start <= plan.center_freq_mhz <= f_end
        assert plan.guard_band_mhz >= -1e-6

    override_ok = compute_meshtastic_channel_slot(channel_name, norm_region, bandwidth_khz, plan.num_channels)
    assert override_ok.ok and override_ok.value is not None
    assert override_ok.value.slot_index == plan.num_channels - 1

    override_bad = compute_meshtastic_channel_slot(channel_name, norm_region, bandwidth_khz, plan.num_channels + 1)
    assert not override_bad.ok and override_bad.error is not None
    assert override_bad.error.code == "INVALID_CHANNEL_PARAMS"


# ---------------------------------------------------------------------------
# Oracle Family E: 1-arcsecond Canadian ISED station collapse idempotence
# ---------------------------------------------------------------------------


@ORACLE_SETTINGS
@given(
    prov=st.sampled_from(["QC", "ON", "BC", "NB"]),
    base_arcsec=st.tuples(
        st.integers(min_value=44 * 3600, max_value=55 * 3600),
        st.integers(min_value=-125 * 3600, max_value=-60 * 3600),
    ),
    tx_specs=st.lists(
        st.tuples(
            st.floats(min_value=-0.35, max_value=0.35, allow_nan=False, allow_infinity=False),
            st.floats(min_value=-0.35, max_value=0.35, allow_nan=False, allow_infinity=False),
            st.floats(min_value=50.0, max_value=800.0, allow_nan=False, allow_infinity=False),
            st.floats(min_value=8.0, max_value=140.0, allow_nan=False, allow_infinity=False),
            st.floats(min_value=138.0, max_value=960.0, allow_nan=False, allow_infinity=False),
            st.sampled_from(["Bell Mobility", "Rogers Wireless", "Telus", "Hydro-Quebec", "CBC Radio", "Videotron"]),
        ),
        min_size=2,
        max_size=6,
    ),
)
def test_ised_one_arcsecond_collapse_idempotence_and_preservation(
    prov: str,
    base_arcsec: Tuple[int, int],
    tx_specs: List[Tuple[float, float, float, float, float, str]],
) -> None:
    """Co-located TAFL transmitters within 1 arcsecond collapse idempotently and keep max height/licensees."""
    lat_sec, lon_sec = base_arcsec
    rows: List[str] = []
    expected_heights: List[float] = []
    expected_elevs: List[float] = []
    unique_licensees: List[str] = []

    for idx, (j_lat, j_lon, elev_m, height_m, freq_mhz, licensee) in enumerate(tx_specs, start=1):
        lat = (lat_sec + j_lat) / 3600.0
        lon = (lon_sec + j_lon) / 3600.0
        rows.append(_make_tafl_row(f"CA{idx:04d}", prov, (lat, lon), (elev_m, height_m, freq_mhz), licensee))
        expected_heights.append(round(height_m, 2))
        expected_elevs.append(round(elev_m, 2))
        if licensee not in unique_licensees and len(unique_licensees) < 5:
            unique_licensees.append(licensee)

    once = parse_ised_sms_records(io.StringIO("\n".join(rows)), return_metadata=True)
    replayed = parse_ised_sms_records(io.StringIO("\n".join(rows + rows)), return_metadata=True)
    assert len(once) == 1
    assert once == replayed

    cand, meta = once[0]
    assert cand.mast_height_m == pytest.approx(max(expected_heights), abs=1e-2)
    assert cand.location.elevation_m == pytest.approx(max(expected_elevs), abs=1e-2)
    assert meta["jurisdiction"] == prov
    for lic in unique_licensees:
        assert lic in (cand.notes or "")
        assert lic in meta["owner"]

    distinct_row = _make_tafl_row("CA9999", prov, ((lat_sec + 12) / 3600.0, lon_sec / 3600.0), (100.0, 25.0, 450.0), "Other")
    two_sites = parse_ised_sms_records(io.StringIO("\n".join([*rows, distinct_row])))
    assert len(two_sites) == 2


# ---------------------------------------------------------------------------
# Oracle Family F: 50-meter civic spatial suppression & ODbL license isolation
# ---------------------------------------------------------------------------


@ORACLE_SETTINGS
@given(
    auth_source=st.sampled_from(["fcc_asr", "ised_sms"]),
    anchor_latlon=st.tuples(
        st.floats(min_value=28.0, max_value=55.0, allow_nan=False, allow_infinity=False),
        st.floats(min_value=-125.0, max_value=-65.0, allow_nan=False, allow_infinity=False),
    ),
    near_offset=st.tuples(
        st.floats(min_value=0.0, max_value=44.0, allow_nan=False, allow_infinity=False),
        st.floats(min_value=0.0, max_value=359.9, allow_nan=False, allow_infinity=False),
    ),
    far_offset=st.tuples(
        st.floats(min_value=75.0, max_value=1500.0, allow_nan=False, allow_infinity=False),
        st.floats(min_value=0.0, max_value=359.9, allow_nan=False, allow_infinity=False),
    ),
)
def test_civic_50m_spatial_suppression_and_odbl_isolation(
    auth_source: str,
    anchor_latlon: Tuple[float, float],
    near_offset: Tuple[float, float],
    far_offset: Tuple[float, float],
) -> None:
    """Overpass civic sites <=50m from FCC/ISED towers are suppressed; >50m sites ingest with ODbL isolation."""
    auth_lat, auth_lon = round(anchor_latlon[0], 6), round(anchor_latlon[1], 6)
    near_lat, near_lon = _offset_coordinate_m(auth_lat, auth_lon, near_offset[0], near_offset[1])
    far_lat, far_lon = _offset_coordinate_m(auth_lat, auth_lon, far_offset[0], far_offset[1])

    overpass_payload = {
        "elements": [
            {"type": "node", "id": 101, "lat": near_lat, "lon": near_lon, "tags": {"man_made": "water_tower", "name": "Near Tank"}},
            {"type": "node", "id": 202, "lat": far_lat, "lon": far_lon, "tags": {"emergency": "fire_lookout", "name": "Far Lookout"}},
        ]
    }
    civic_cands = harvest_civic_features_from_geojson(overpass_json_to_geojson(overpass_payload, region_code="VT"))
    assert len(civic_cands) == 2
    near_cand, far_cand = civic_cands[0], civic_cands[1]

    assert pack_haversine_distance_m(auth_lat, auth_lon, near_cand.location.lat, near_cand.location.lon) <= 50.0
    assert pack_haversine_distance_m(auth_lat, auth_lon, far_cand.location.lat, far_cand.location.lon) > 50.0

    auth_site = SiteCandidate(
        site_id="AUTH-0001",
        name="Authoritative Registered Mast",
        location=Coordinate(lat=auth_lat, lon=auth_lon, elevation_m=220.0),
        site_type=SiteType.COMMUNICATIONS_TOWER,
        mast_height_m=45.0,
        access_difficulty=AccessDifficulty.DRIVE_UP,
        notes="Official Registry Record | License: Public Domain",
    )
    registry = _get_clean_memory_registry()
    registry.upsert_tower(
        auth_site,
        owner="Authoritative Holder",
        owner_category="commercial_carrier",
        source_dataset=auth_source,
        region_code="VT",
    )
    assert is_spatially_suppressed(near_cand, registry, radius_m=50.0) is True
    assert is_spatially_suppressed(far_cand, registry, radius_m=50.0) is False

    inserted = ingest_civic_candidates_with_suppression(registry, civic_cands, region_code="VT", suppression_radius_m=50.0)
    assert inserted == 1

    cur = registry.conn.cursor()
    assert cur.execute("SELECT 1 FROM towers WHERE site_id = ?", (near_cand.site_id,)).fetchone() is None
    assert cur.execute("SELECT source_dataset FROM towers WHERE site_id = ?", (far_cand.site_id,)).fetchone()[0] == "civic"
    auth_row = cur.execute("SELECT name, owner, source_dataset, notes FROM towers WHERE site_id = 'AUTH-0001'").fetchone()
    assert (auth_row[0], auth_row[1], auth_row[2]) == ("Authoritative Registered Mast", "Authoritative Holder", auth_source)
    assert "OpenStreetMap" not in auth_row[3] and "ODbL" not in auth_row[3]
