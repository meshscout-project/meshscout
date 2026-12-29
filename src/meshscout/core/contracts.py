"""Pydantic v2 core schemas and contracts for MeshScout."""

from __future__ import annotations

from enum import Enum
from typing import Any, Callable, Dict, Generic, List, Optional, TypeVar
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class SiteType(str, Enum):
    """Categorization of physical high sites."""
    MOUNTAIN_PEAK = "mountain_peak"
    COMMUNICATIONS_TOWER = "communications_tower"
    WATER_TOWER = "water_tower"
    SILO = "silo"
    FIRE_LOOKOUT = "fire_lookout"
    BUILDING_ROOFTOP = "building_rooftop"
    RESEARCH_TOWER = "research_tower"
    CUSTOM = "custom"


class AccessDifficulty(str, Enum):
    """Physical access difficulty for deployment and maintenance."""
    DRIVE_UP = "drive_up"
    MODERATE = "moderate"
    HIKE_IN = "hike_in"
    HELICOPTER = "helicopter"


class ReachabilityState(str, Enum):
    """Bidirectional RF link reachability classification."""
    TWO_WAY = "two_way"
    HEAR_ONLY_ALLIGATOR = "hear_only_alligator"
    UPLINK_ONLY = "uplink_only"
    UNREACHABLE = "unreachable"


class Coordinate(BaseModel):
    """Geodetic coordinate in EPSG:4326 with elevation in meters."""
    lat: float = Field(..., ge=-90.0, le=90.0, description="Latitude in decimal degrees (-90 to 90)")
    lon: float = Field(..., ge=-180.0, le=180.0, description="Longitude in decimal degrees (-180 to 180)")
    elevation_m: float = Field(default=0.0, description="Ground elevation in meters above sea level")


class RegionalBounds(BaseModel):
    """Bounding box for geofenced regional analysis."""
    name: str = Field(..., min_length=1, description="Region identifier or name")
    min_lat: float = Field(..., ge=-90.0, le=90.0)
    max_lat: float = Field(..., ge=-90.0, le=90.0)
    min_lon: float = Field(..., ge=-180.0, le=180.0)
    max_lon: float = Field(..., ge=-180.0, le=180.0)

    @model_validator(mode="after")
    def validate_bounds(self) -> RegionalBounds:
        if self.min_lat >= self.max_lat:
            raise ValueError(f"min_lat ({self.min_lat}) must be strictly less than max_lat ({self.max_lat})")
        if self.min_lon >= self.max_lon:
            raise ValueError(f"min_lon ({self.min_lon}) must be strictly less than max_lon ({self.max_lon})")
        return self

    def contains(self, coord: Coordinate) -> bool:
        """Check if a coordinate falls inside these regional bounds."""
        return (
            self.min_lat <= coord.lat <= self.max_lat
            and self.min_lon <= coord.lon <= self.max_lon
        )


class SiteCandidate(BaseModel):
    """Potential node or repeater high-site location."""
    site_id: str = Field(..., min_length=1, description="Unique site ID (e.g. VT-CHIT-01)")
    name: str = Field(..., min_length=1, description="Descriptive human-readable site name")
    location: Coordinate
    site_type: SiteType = Field(default=SiteType.CUSTOM)
    mast_height_m: float = Field(default=5.0, ge=0.0, description="Antenna mast height above ground in meters")
    has_grid_power: bool = Field(default=False, description="Whether continuous grid AC power is available")
    solar_exposure_pct: float = Field(default=100.0, ge=0.0, le=100.0, description="Estimated unshaded solar percentage")
    access_difficulty: AccessDifficulty = Field(default=AccessDifficulty.MODERATE)
    source_url: Optional[str] = None
    notes: Optional[str] = None


class ElevationPoint(BaseModel):
    """Sampled terrain point along a transect."""
    distance_m: float = Field(..., ge=0.0, description="Distance from transect start in meters")
    elevation_m: float = Field(..., description="Terrain surface elevation in meters")
    coordinate: Coordinate


class ElevationProfile(BaseModel):
    """Terrain profile between two candidate sites."""
    source_site: SiteCandidate
    target_site: SiteCandidate
    distance_km: float = Field(..., ge=0.0, description="Great circle distance in kilometers")
    points: List[ElevationPoint] = Field(default_factory=list, description="Ordered terrain elevation samples")


class RadiationClass(str, Enum):
    """Antenna radiation pattern classification."""
    OMNI = "omni"
    SECTOR = "sector"
    DIRECTIONAL = "directional"


class InterfaceTier(str, Enum):
    """Network role tier for a site radio interface."""
    ACCESS_INFILL = "access_infill"
    BACKHAUL_BRIDGE = "backhaul_bridge"


class AntennaPattern(BaseModel):
    """Directional or sector antenna radiation pattern parameters."""
    radiation_class: RadiationClass = Field(default=RadiationClass.OMNI, description="Antenna radiation pattern classification")
    azimuth_deg: float = Field(default=0.0, ge=0.0, lt=360.0, description="Boresight azimuth in degrees clockwise from true north")
    h_beamwidth_deg: float = Field(default=360.0, gt=0.0, le=360.0, description="Horizontal half-power (-3dB) beamwidth in degrees")
    v_beamwidth_deg: Optional[float] = Field(default=None, gt=0.0, le=180.0, description="Optional vertical half-power (-3dB) beamwidth override in degrees")
    downtilt_deg: float = Field(default=0.0, ge=-45.0, le=45.0, description="Physical or electrical antenna downtilt angle in degrees")
    front_to_back_db: float = Field(default=0.0, ge=0.0, le=45.0, description="Front-to-back ratio attenuation in dB")


class RadioConfig(BaseModel):
    """Radio hardware RF parameters."""
    frequency_mhz: float = Field(default=915.0, gt=0.0, description="Carrier frequency in MHz (e.g. 915.0)")
    tx_power_dbm: float = Field(default=20.0, description="Transmit power in dBm (e.g. 20 dBm = 100mW)")
    rx_sensitivity_dbm: float = Field(default=-135.0, description="Receiver sensitivity threshold in dBm")
    antenna_gain_dbi: float = Field(default=3.0, description="Antenna gain in dBi")
    cable_loss_db: float = Field(default=1.0, ge=0.0, description="Coaxial transmission line loss in dB")
    environmental_clutter_db: float = Field(default=0.0, ge=0.0, description="Environmental foliage and clutter loss in dB")
    antenna_pattern: Optional[AntennaPattern] = Field(default=None, description="Optional directional or sector antenna pattern specification")


class SiteRadioProfile(BaseModel):
    """Resolved high-site transceiver configuration and RF noise floor penalty."""
    radio: RadioConfig
    noise_penalty_db: float = Field(default=0.0, ge=0.0, description="Local RF noise floor degradation in dB")
    hardware_preset: Optional[str] = None


class RadioInterfaceSpec(BaseModel):
    """Single radio interface specification mounted at a multi-interface site."""
    interface_id: str = Field(..., min_length=1, description="Unique interface identifier on the site")
    tier: InterfaceTier = Field(default=InterfaceTier.ACCESS_INFILL, description="Functional network tier of this radio interface")
    radio: RadioConfig = Field(default_factory=RadioConfig, description="Radio transceiver and antenna hardware configuration")
    mast_mount_m: Optional[float] = Field(default=None, ge=0.0, description="Optional interface-specific mount height above ground in meters")
    filter_rejection_db: float = Field(default=0.0, ge=0.0, description="Cavity or bandpass filter out-of-band rejection in dB")
    bridge_group: Optional[str] = None
    protocol_family: Optional[str] = None


class MultiInterfaceSiteProfile(BaseModel):
    """Multi-interface site RF profile aggregating access and backhaul radios."""
    site_id: str = Field(..., min_length=1, description="Associated candidate site ID")
    interfaces: List[RadioInterfaceSpec] = Field(..., min_length=1, description="Radio interfaces mounted at this site")
    noise_penalty_db: float = Field(default=0.0, ge=0.0, description="Site-wide local RF noise floor degradation in dB")


class DowntiltAnalysisResult(BaseModel):
    """Antenna look-down angle and vertical beamwidth alignment metrics."""
    look_down_angle_deg: float = Field(..., description="Angle from local horizontal down to target receiver in degrees")
    vertical_beamwidth_deg: float = Field(..., description="Half-power vertical beamwidth (-3dB) in degrees based on antenna gain")
    is_overshooting: bool = Field(..., description="True if look-down angle exceeds half the antenna vertical beamwidth")
    recommended_downtilt_deg: float = Field(default=0.0, description="Recommended physical downtilt in degrees")
    pattern_attenuation_db: float = Field(default=0.0, description="Estimated antenna pattern roll-off attenuation due to beam misalignment")
    recommendation: str = Field(default="", description="Operator guidance for antenna selection or tilt bracket")


class LinkBudgetResult(BaseModel):
    """Calculated point-to-point RF link characteristics."""
    source_id: str
    target_id: str
    distance_km: float
    free_space_loss_db: float
    diffraction_loss_db: float
    total_path_loss_db: float
    rx_power_dbm: float
    link_margin_db: float
    has_line_of_sight: bool
    fresnel_clearance_ratio: float = Field(..., description="First Fresnel zone minimum clearance fraction")
    downtilt_analysis: Optional[DowntiltAnalysisResult] = None
    downlink_rx_dbm: Optional[float] = None
    downlink_margin_db: Optional[float] = None
    uplink_rx_dbm: Optional[float] = None
    uplink_margin_db: Optional[float] = None
    asymmetry_delta_db: Optional[float] = None
    reachability_state: Optional[ReachabilityState] = None


class MeshScoutError(BaseModel):
    """Standardized error contract for fallible spatial and RF calculations."""
    code: str = Field(..., min_length=1, description="Machine-readable error code")
    message: str = Field(..., min_length=1, description="Human-readable error description")
    details: Optional[Dict[str, Any]] = None


T = TypeVar("T")


class Result(BaseModel, Generic[T]):
    """Explicit functional Result union pattern."""
    ok: bool
    value: Optional[T] = None
    error: Optional[MeshScoutError] = None

    @classmethod
    def success(cls, value: T) -> Result[T]:
        return cls(ok=True, value=value, error=None)

    @classmethod
    def fail(cls, code: str, message: str, details: Optional[Dict[str, Any]] = None) -> Result[T]:
        err = MeshScoutError(code=code, message=message, details=details)
        return cls(ok=False, value=None, error=err)


class ViewshedEvalParams(BaseModel):
    """Immutable parameter bundle for point-to-multipoint and radial viewshed evaluation."""

    model_config = ConfigDict(frozen=True)

    radio: RadioConfig = Field(default_factory=RadioConfig)
    elevation_fn: Optional[Callable[[float, float], float]] = None
    num_samples: int = 25
    min_margin_db: float = 6.0
    require_los: bool = False
    client_radio: Optional[RadioConfig] = None
    client_rx_height_m: Optional[float] = None
    client_env_loss_db: float = 0.0
    site_noise_penalty_db: float = 0.0
    direction: str = "downlink"
    num_radials: int = 72
    max_range_km: float = 60.0
    distance_steps: int = 30


class CompositeViewshedParams(BaseModel):
    """Immutable parameter bundle for multi-origin composite viewshed evaluation."""

    model_config = ConfigDict(frozen=True)

    max_range_km: float = 60.0
    num_radials: int = 72
    elevation_fn: Optional[Callable[[float, float], float]] = None
    reference_towns: Optional[Dict[str, Dict[str, Any]]] = None
    radio_config: Optional[RadioConfig] = None
    client_radio: Optional[RadioConfig] = None
    client_rx_height_m: Optional[float] = None
    client_env_loss_db: float = 0.0
    direction: str = "downlink"
    site_profiles: Optional[Dict[str, SiteRadioProfile]] = None


class FabricSolveParams(BaseModel):
    """Immutable parameter bundle for two-tier fabric solving and multi-interface routing."""

    model_config = ConfigDict(frozen=True)

    target_coverage_fraction: float = 0.90
    target_weights: Optional[Dict[str, float]] = None
    trunk_radio: Optional[RadioConfig] = None
    infill_uplink_radio: Optional[RadioConfig] = None
    client_radio: Optional[RadioConfig] = None
    client_env_loss_db: float = 0.0
    elevation_fn: Optional[Callable[[float, float], float]] = None
    min_backhaul_margin_db: float = 6.0
    directional_trunk_gain_dbi: float = 9.0
    trunk_h_beamwidth_deg: float = 65.0
    site_profiles: Optional[Dict[str, MultiInterfaceSiteProfile]] = None
    max_rf_hops: int = 5
    min_margin_db: float = 3.0


class OfflineStageParams(BaseModel):
    """Immutable parameter bundle for offline regional field kit staging."""

    model_config = ConfigDict(frozen=True)

    state_code: str
    output_dir: Any
    buffer_km: float = 20.0
    min_zoom: int = 7
    max_zoom: int = 12
    include_dem: bool = True
    dry_run: bool = False
    tile_fetcher: Optional[Callable[[int, int, int], Optional[bytes]]] = None
    packs_dir: Optional[Any] = None


class FresnelAnalysisSummary(BaseModel):
    """Immutable Fresnel clearance summary emitted by link evaluation commands."""

    model_config = ConfigDict(frozen=True)

    total_distance_m: float
    frequency_mhz: float
    has_line_of_sight: bool
    fresnel_60pct_clear: bool
    min_clearance_m: float
    min_clearance_ratio: float
    max_knife_edge_nu: float


class LinkEvaluationEnvelope(BaseModel):
    """Frozen command payload envelope for `evaluate_link_budget`."""

    model_config = ConfigDict(frozen=True)

    ok: bool
    evaluation_mode: Optional[str] = None
    source_preset: Optional[str] = None
    target_preset: Optional[str] = None
    client_env: Optional[str] = None
    client_env_loss_db: Optional[float] = None
    protocol_profile: Optional[str] = None
    season_profile: Optional[str] = None
    link_budget: Optional[LinkBudgetResult] = None
    fresnel_analysis: Optional[FresnelAnalysisSummary] = None
    error: Optional[MeshScoutError] = None


class RepeaterSelectionSummary(BaseModel):
    """Immutable summary of a selected repeater step in `scout_repeater_sites`."""

    model_config = ConfigDict(frozen=True)

    step: int
    site_id: str
    name: str
    site_type: str
    elevation_m: float
    mast_height_m: float
    deployment_cost: float
    newly_covered_targets: int
    cumulative_coverage_fraction: float
    viability_score: Optional[float] = None
    desense_risk: Optional[str] = None
    requires_cavity_filter: Optional[bool] = None


class RankedSiteSummary(BaseModel):
    """Immutable top-ranked candidate summary in `scout_repeater_sites`."""

    model_config = ConfigDict(frozen=True)

    site_id: str
    name: str
    site_type: str
    composite_score: float
    access_and_ownership_score: float
    rf_cleanliness_score: float
    desense_risk: str
    requires_cavity_filter: bool
    coverage_fraction: float


class RepeaterScoutEnvelope(BaseModel):
    """Frozen command payload envelope for `scout_repeater_sites`."""

    model_config = ConfigDict(frozen=True)

    ok: bool
    region: Optional[str] = None
    no_delay: Optional[bool] = None
    total_candidates_evaluated: Optional[int] = None
    total_target_points: Optional[int] = None
    target_coverage_threshold: Optional[float] = None
    achieved_coverage_fraction: Optional[float] = None
    achieved_weighted_coverage_fraction: Optional[float] = None
    threshold_met: Optional[bool] = None
    total_deployment_cost: Optional[float] = None
    selected_repeaters: Optional[List[RepeaterSelectionSummary]] = None
    top_ranked_sites: Optional[List[RankedSiteSummary]] = None
    error: Optional[MeshScoutError] = None
