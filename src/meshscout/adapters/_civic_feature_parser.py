"""Pure GeoJSON, Overpass, ODbL attribution, and spatial suppression helpers.

Zero disk or network I/O; validates coordinates, classifies civic high-sites,
preserves ODbL 1.0 attribution metadata, and enforces 50m spatial suppression math.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

from meshscout.core.contracts import (
    AccessDifficulty,
    Coordinate,
    RegionalBounds,
    SiteCandidate,
    SiteType,
)

DEFAULT_CIVIC_SUPPRESSION_RADIUS_M: float = 50.0
ODBL_SOURCE_DATASET: str = "civic_osm"
ODBL_LICENSE: str = "ODbL 1.0"
ODBL_ATTRIBUTION: str = "© OpenStreetMap contributors (ODbL 1.0)"

_NAME_KEYS: Tuple[str, ...] = (
    "NAME", "name", "SITE_NAME", "site_name", "TOWER_NAME", "tower_name",
    "FACILITY_NAME", "facility_name", "FACNAME", "LABEL", "label",
    "TITLE", "title", "DESCRIPTION", "description",
)
_ELEV_M_KEYS: Tuple[str, ...] = (
    "ELEVATION", "elevation", "ELEV_M", "elev_m", "ELEVATION_M",
    "elevation_m", "ELEV", "elev", "Z", "z", "ele", "ELE",
)
_MAST_KEYS: Tuple[str, ...] = (
    "MAST_HEIGHT_M", "mast_height_m", "MAST_HEIGHT", "mast_height",
    "HEIGHT_M", "height_m", "HEIGHT", "height", "tower:height",
    "TOWER_HT", "tower_ht", "AGL", "agl", "AGL_M", "agl_m",
)
_ACCESS_MAP: Dict[str, AccessDifficulty] = {
    "drive_up": AccessDifficulty.DRIVE_UP,
    "drive": AccessDifficulty.DRIVE_UP,
    "road": AccessDifficulty.DRIVE_UP,
    "paved": AccessDifficulty.DRIVE_UP,
    "moderate": AccessDifficulty.MODERATE,
    "footpath": AccessDifficulty.MODERATE,
    "gravel": AccessDifficulty.MODERATE,
    "atv": AccessDifficulty.MODERATE,
    "hike_in": AccessDifficulty.HIKE_IN,
    "hike": AccessDifficulty.HIKE_IN,
    "trail": AccessDifficulty.HIKE_IN,
    "walk": AccessDifficulty.HIKE_IN,
    "helicopter": AccessDifficulty.HELICOPTER,
    "heli": AccessDifficulty.HELICOPTER,
    "air": AccessDifficulty.HELICOPTER,
}


def parse_height_value(val: Any, default_m: float) -> float:
    """Parse height representations (feet or meters) into float meters."""
    if val is None:
        return default_m
    try:
        val_str = str(val).strip().lower()
        if val_str.endswith("ft") or val_str.endswith("feet") or val_str.endswith("'"):
            num_str = re.sub(r"[^0-9.]", "", val_str)
            return round(float(num_str) * 0.3048, 2)
        if val_str.endswith("m") or val_str.endswith("meters"):
            num_str = re.sub(r"[^0-9.]", "", val_str)
            return round(float(num_str), 2)
        parsed = float(val_str)
        if parsed >= 0.0:
            return round(parsed, 2)
    except (ValueError, TypeError):
        pass
    return default_m


def extract_catalog_items(raw_data: Any) -> List[Dict[str, Any]]:
    """Extract candidate dictionary records from parsed civic catalog JSON."""
    if isinstance(raw_data, list):
        return raw_data
    if isinstance(raw_data, dict):
        if "sites" in raw_data and isinstance(raw_data["sites"], list):
            return raw_data["sites"]
        if "site_id" in raw_data and "location" in raw_data:
            return [raw_data]
    return []


def filter_site_candidates(
    items: Sequence[Dict[str, Any]],
    bounds: Optional[RegionalBounds] = None,
    site_types: Optional[Sequence[Union[SiteType, str]]] = None,
) -> List[SiteCandidate]:
    """Validate catalog items and filter by regional bounds and site types."""
    allowed_types: Optional[Set[SiteType]] = (
        {st if isinstance(st, SiteType) else SiteType(str(st)) for st in site_types}
        if site_types is not None
        else None
    )
    candidates: List[SiteCandidate] = []
    for item in items:
        try:
            candidate = SiteCandidate.model_validate(item)
        except Exception:
            continue
        if allowed_types is not None and candidate.site_type not in allowed_types:
            continue
        if bounds is not None and not bounds.contains(candidate.location):
            continue
        candidates.append(candidate)
    return candidates


def extract_geojson_features(raw_geojson: Any) -> List[Dict[str, Any]]:
    """Normalize GeoJSON dict or list into a list of feature dictionaries."""
    if isinstance(raw_geojson, dict):
        gtype = raw_geojson.get("type")
        if gtype == "FeatureCollection":
            return list(raw_geojson.get("features", []))
        if gtype == "Feature":
            return [raw_geojson]
        if "features" in raw_geojson and isinstance(raw_geojson["features"], list):
            return list(raw_geojson["features"])
        return [raw_geojson]
    if isinstance(raw_geojson, list):
        return list(raw_geojson)
    return []


def validate_wgs84_coords(lat: Optional[float], lon: Optional[float]) -> bool:
    """Return True when coordinates are valid WGS84 latitude/longitude."""
    return lat is not None and lon is not None and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0


def extract_feature_coordinates(geom: Dict[str, Any]) -> Optional[Tuple[float, float, float]]:
    """Extract `(lat, lon, elev_m)` from Point, MultiPoint, or Polygon geometry."""
    coords = geom.get("coordinates")
    if not coords or not isinstance(coords, (list, tuple)):
        return None
    geom_type = geom.get("type", "")
    elev_m = 0.0
    lat: Optional[float] = None
    lon: Optional[float] = None
    if geom_type == "Point" and len(coords) >= 2:
        lon, lat = float(coords[0]), float(coords[1])
        elev_m = float(coords[2]) if len(coords) >= 3 else 0.0
    elif geom_type == "MultiPoint" and len(coords) > 0 and len(coords[0]) >= 2:
        lon, lat = float(coords[0][0]), float(coords[0][1])
        elev_m = float(coords[0][2]) if len(coords[0]) >= 3 else 0.0
    elif geom_type == "Polygon" and len(coords) > 0 and len(coords[0]) > 0:
        ring = coords[0]
        lon = sum(float(pt[0]) for pt in ring) / len(ring)
        lat = sum(float(pt[1]) for pt in ring) / len(ring)
        elev_m = float(ring[0][2]) if len(ring[0]) >= 3 else 0.0
    else:
        return None
    if not validate_wgs84_coords(lat, lon):
        return None
    return float(lat), float(lon), elev_m


def classify_civic_site_type(props: Dict[str, Any], default_type: SiteType) -> SiteType:
    """Classify a GeoJSON feature's properties into a SiteType enum."""
    props_type = props.get("site_type") or props.get("SITE_TYPE")
    if props_type:
        try:
            return SiteType(str(props_type).lower())
        except ValueError:
            pass
    man_made = str(props.get("man_made", "")).lower()
    emergency = str(props.get("emergency", "")).lower()
    tower_type = str(props.get("tower:type", "")).lower()
    if man_made == "water_tower":
        return SiteType.WATER_TOWER
    if man_made == "silo":
        return SiteType.SILO
    if emergency == "fire_lookout" or "observation" in tower_type:
        return SiteType.FIRE_LOOKOUT
    if man_made in ("communications_tower", "mast") or "communication" in tower_type:
        return SiteType.COMMUNICATIONS_TOWER
    return default_type


def _extract_feature_name(props: Dict[str, Any], target_type: SiteType, idx: int) -> str:
    """Extract human-readable site name or synthesize a deterministic fallback."""
    for key in _NAME_KEYS:
        val = props.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return f"{target_type.value.replace('_', ' ').title()} - {idx + 1}"


def _extract_feature_elevation(props: Dict[str, Any], initial_elev_m: float) -> float:
    """Extract elevation in meters from geometry Z or property fields (meters/feet)."""
    if initial_elev_m != 0.0:
        return initial_elev_m
    for key in _ELEV_M_KEYS:
        val = props.get(key)
        if val is not None:
            try:
                return float(val)
            except (ValueError, TypeError):
                pass
    for key in ("ELEV_FT", "elev_ft", "ELEVATION_FT", "elevation_ft"):
        val = props.get(key)
        if val is not None:
            try:
                return float(val) * 0.3048
            except (ValueError, TypeError):
                pass
    return 0.0


def _extract_grid_power_flag(props: Dict[str, Any], target_type: SiteType) -> bool:
    """Infer commercial grid power availability from feature properties or site type."""
    for key in ("has_grid_power", "has_power", "grid_power", "GRID_POWER", "power", "POWER"):
        pv = props.get(key)
        if pv is None:
            continue
        if isinstance(pv, bool):
            return pv
        sval = str(pv).strip().lower()
        if sval in ("true", "yes", "1", "y", "grid", "commercial"):
            return True
        if sval in ("false", "no", "0", "n", "solar", "off-grid", "battery"):
            return False
    return target_type in (SiteType.WATER_TOWER, SiteType.BUILDING_ROOFTOP, SiteType.COMMUNICATIONS_TOWER)


def _extract_access_difficulty(props: Dict[str, Any]) -> AccessDifficulty:
    """Extract normalized AccessDifficulty from feature properties."""
    for key in ("access_difficulty", "access", "ACCESS", "access_type"):
        val = props.get(key)
        if val is not None:
            sval = str(val).strip().lower().replace(" ", "_").replace("-", "_")
            if sval in _ACCESS_MAP:
                return _ACCESS_MAP[sval]
    return AccessDifficulty.DRIVE_UP


def _extract_solar_and_links(props: Dict[str, Any], owner_label: str) -> Tuple[float, Optional[str], Optional[str]]:
    """Extract `(solar_exposure_pct, source_url, notes)` from feature properties."""
    solar_pct = 100.0
    for key in ("solar_exposure_pct", "solar_exposure", "solar_pct", "SOLAR"):
        if props.get(key) is not None:
            try:
                solar_pct = max(0.0, min(100.0, float(props[key])))
                break
            except (ValueError, TypeError):
                pass
    source_url = next(
        (str(props[k]).strip() for k in ("source_url", "url", "URL", "link", "LINK", "website", "WEBSITE") if props.get(k)),
        None,
    )
    notes_parts = [owner_label] if owner_label else []
    extra_note = next(
        (str(props[k]).strip() for k in ("notes", "NOTES", "description", "DESC", "comment", "COMMENTS") if props.get(k)),
        None,
    )
    if extra_note:
        notes_parts.append(extra_note)
    return solar_pct, source_url, (" | ".join(notes_parts) if notes_parts else None)


def feature_to_site_candidate(
    feat: Dict[str, Any],
    idx: int,
    default_type: SiteType,
    default_mast_m: float,
    owner_label: str,
) -> Optional[SiteCandidate]:
    """Convert one GeoJSON feature dict into a validated SiteCandidate or None."""
    if not isinstance(feat, dict):
        return None
    coords = extract_feature_coordinates(feat.get("geometry") or {})
    if coords is None:
        return None
    lat, lon, initial_elev = coords
    props: Dict[str, Any] = feat.get("properties") or {}
    target_type = classify_civic_site_type(props, default_type)
    elev_m = _extract_feature_elevation(props, initial_elev)
    mast_height_m = next(
        (parse_height_value(props[k], default_mast_m) for k in _MAST_KEYS if props.get(k) is not None),
        default_mast_m,
    )
    site_id = next(
        (
            str(val).strip()
            for k in ("SITE_ID", "site_id", "ID", "id", "OBJECTID", "objectid", "FID", "fid")
            if (val := (props.get(k) or feat.get("id"))) is not None and str(val).strip()
        ),
        f"CIVIC-{target_type.value.upper()[:4]}-{idx + 1:04d}",
    )
    solar_pct, source_url, notes = _extract_solar_and_links(props, owner_label)
    return SiteCandidate(
        site_id=site_id,
        name=_extract_feature_name(props, target_type, idx),
        location=Coordinate(lat=round(lat, 6), lon=round(lon, 6), elevation_m=round(elev_m, 2)),
        site_type=target_type,
        mast_height_m=round(mast_height_m, 2),
        has_grid_power=_extract_grid_power_flag(props, target_type),
        solar_exposure_pct=round(solar_pct, 2),
        access_difficulty=_extract_access_difficulty(props),
        source_url=source_url,
        notes=notes,
    )


def extract_overpass_coordinates(elem: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    """Extract and validate `(lat, lon)` from an Overpass node or way/center element."""
    lat: Optional[float] = None
    lon: Optional[float] = None
    if "lat" in elem and "lon" in elem:
        try:
            lat, lon = float(elem["lat"]), float(elem["lon"])
        except (ValueError, TypeError):
            return None
    elif "center" in elem and isinstance(elem["center"], dict):
        try:
            lat = float(elem["center"].get("lat", 0.0))
            lon = float(elem["center"].get("lon", 0.0))
        except (ValueError, TypeError):
            return None
    if not validate_wgs84_coords(lat, lon):
        return None
    return float(lat), float(lon)


def preserve_odbl_attribution(props: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure strict ODbL 1.0 source and attribution metadata on civic OSM records."""
    enriched = dict(props)
    enriched["source_dataset"] = ODBL_SOURCE_DATASET
    enriched["license"] = ODBL_LICENSE
    enriched["attribution"] = ODBL_ATTRIBUTION
    return enriched


def _parse_overpass_elevation_m(tags: Dict[str, Any]) -> Optional[float]:
    """Parse optional elevation in meters from Overpass element tags."""
    ele_val = tags.get("ele") or tags.get("elevation") or tags.get("elev_m")
    if ele_val is None:
        return None
    try:
        return round(float(str(ele_val).strip().split()[0]), 2)
    except (ValueError, TypeError, IndexError):
        return None


def overpass_element_to_feature(
    elem: Dict[str, Any],
    region_code: str = "",
) -> Optional[Dict[str, Any]]:
    """Convert one Overpass API element dict into a GeoJSON Feature dict with ODbL metadata."""
    if not isinstance(elem, dict):
        return None
    coords_pair = extract_overpass_coordinates(elem)
    if coords_pair is None:
        return None
    lat, lon = coords_pair
    elem_type = elem.get("type", "node")
    elem_id = elem.get("id", "")
    tags: Dict[str, Any] = elem.get("tags") or {}
    site_type_val = classify_civic_site_type(tags, SiteType.COMMUNICATIONS_TOWER).value
    ele_m = _parse_overpass_elevation_m(tags)
    height_val = tags.get("height") or tags.get("tower:height") or tags.get("mast_height_m")
    height_m = parse_height_value(height_val, 20.0) if height_val is not None else None
    type_code = elem_type[0].upper() if elem_type else "N"
    reg_prefix = f"-{region_code.upper()}" if region_code else ""
    site_id = f"CIVIC-OSM{reg_prefix}-{type_code}{elem_id}"
    default_name = f"Civic {site_type_val.replace('_', ' ').title()} - {type_code}{elem_id}"
    props = preserve_odbl_attribution({
        "site_id": site_id,
        "name": tags.get("name") or tags.get("description") or default_name,
        "site_type": site_type_val,
        "osm_id": elem_id,
        "osm_type": elem_type,
        **tags,
    })
    if ele_m is not None:
        props["elevation_m"] = ele_m
    if height_m is not None:
        props["mast_height_m"] = height_m
    coords = [round(lon, 6), round(lat, 6)] + ([ele_m] if ele_m is not None else [])
    return {"type": "Feature", "id": site_id, "geometry": {"type": "Point", "coordinates": coords}, "properties": props}


def haversine_distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle Haversine distance in meters between two WGS84 points."""
    earth_radius_m = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    return earth_radius_m * (2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a)))


def is_within_suppression_radius(
    lat: float,
    lon: float,
    existing_coords: Sequence[Tuple[float, float]],
    radius_m: float = DEFAULT_CIVIC_SUPPRESSION_RADIUS_M,
) -> bool:
    """Return True if `(lat, lon)` lies within `radius_m` (default 50m) of any existing tower."""
    return any(haversine_distance_m(lat, lon, ex_lat, ex_lon) <= radius_m for ex_lat, ex_lon in existing_coords)
