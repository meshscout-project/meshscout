"""Civic and Public-Safety High-Sites Adapter for MeshScout.

Ingests and filters authentic municipal water towers, fire lookouts,
research towers, and agricultural high structures across Northern New England,
the Adirondacks, and Southern Quebec.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from meshscout.adapters._civic_feature_parser import (
    extract_catalog_items,
    extract_geojson_features,
    feature_to_site_candidate,
    filter_site_candidates,
    overpass_element_to_feature,
    parse_height_value as _parse_height_value,
)
from meshscout.core.contracts import (
    RegionalBounds,
    SiteCandidate,
    SiteType,
)

DEFAULT_CIVIC_HIGHSITES_CATALOG = (
    Path(__file__).resolve().parent.parent.parent.parent
    / "fixtures"
    / "civic_highsites_catalog.json"
)


def load_civic_highsites(
    catalog_path: Optional[Union[str, Path]] = None,
    bounds: Optional[RegionalBounds] = None,
    site_types: Optional[Sequence[Union[SiteType, str]]] = None,
) -> List[SiteCandidate]:
    """Load authentic civic high-sites from catalog JSON and filter by bounds and site types."""
    target_path = Path(catalog_path) if catalog_path is not None else DEFAULT_CIVIC_HIGHSITES_CATALOG
    if not target_path.exists():
        return []
    raw_data = json.loads(target_path.read_text(encoding="utf-8"))
    items = extract_catalog_items(raw_data)
    return filter_site_candidates(items, bounds=bounds, site_types=site_types)


def _load_geojson_payload(geojson_content_or_path: Union[str, Path, Dict[str, Any]]) -> Any:
    """Load raw GeoJSON content from a dict, Path, JSON string, or file path string."""
    if isinstance(geojson_content_or_path, dict):
        return geojson_content_or_path
    if isinstance(geojson_content_or_path, Path):
        return json.loads(geojson_content_or_path.read_text(encoding="utf-8"))
    if isinstance(geojson_content_or_path, str):
        cleaned = geojson_content_or_path.strip()
        if cleaned.startswith("{") or cleaned.startswith("["):
            return json.loads(cleaned)
        file_path = Path(cleaned)
        if file_path.is_file():
            return json.loads(file_path.read_text(encoding="utf-8"))
        return json.loads(cleaned)
    raise ValueError(f"Unsupported GeoJSON input type: {type(geojson_content_or_path)}")


def harvest_civic_features_from_geojson(
    geojson_content_or_path: Union[str, Path, Dict[str, Any]],
    site_type: Optional[Union[SiteType, str]] = None,
    default_mast_m: float = 20.0,
    owner_label: str = "Civic / Public Safety",
) -> List[SiteCandidate]:
    """Parse FeatureCollection GeoJSON and synthesize validated SiteCandidate models."""
    default_type = (
        (site_type if isinstance(site_type, SiteType) else SiteType(str(site_type)))
        if site_type is not None
        else SiteType.COMMUNICATIONS_TOWER
    )
    raw_geojson = _load_geojson_payload(geojson_content_or_path)
    features = extract_geojson_features(raw_geojson)

    candidates: List[SiteCandidate] = []
    for idx, feat in enumerate(features):
        cand = feature_to_site_candidate(feat, idx, default_type, default_mast_m, owner_label)
        if cand is not None:
            candidates.append(cand)
    return candidates


def subdivide_bounding_box(
    bounds: Union[RegionalBounds, Tuple[float, float, float, float]],
    max_tile_deg: float = 2.0,
) -> List[Tuple[float, float, float, float]]:
    """Subdivide a regional bounding box into tiles of <= max_tile_deg x max_tile_deg."""
    if isinstance(bounds, RegionalBounds):
        min_lat, max_lat = bounds.min_lat, bounds.max_lat
        min_lon, max_lon = bounds.min_lon, bounds.max_lon
    else:
        min_lat, min_lon, max_lat, max_lon = bounds

    lat_span = max_lat - min_lat
    lon_span = max_lon - min_lon

    if lat_span <= 0.0 or lon_span <= 0.0:
        raise ValueError(f"Invalid bounding box spans: lat_span={lat_span}, lon_span={lon_span}")

    n_lat = max(1, math.ceil(lat_span / max_tile_deg))
    n_lon = max(1, math.ceil(lon_span / max_tile_deg))
    lat_step = lat_span / n_lat
    lon_step = lon_span / n_lon

    tiles: List[Tuple[float, float, float, float]] = []
    for i in range(n_lat):
        t_min_lat = min_lat + i * lat_step
        t_max_lat = min_lat + (i + 1) * lat_step if i < n_lat - 1 else max_lat
        for j in range(n_lon):
            t_min_lon = min_lon + j * lon_step
            t_max_lon = min_lon + (j + 1) * lon_step if j < n_lon - 1 else max_lon
            tiles.append(
                (
                    round(t_min_lat, 6),
                    round(t_min_lon, 6),
                    round(t_max_lat, 6),
                    round(t_max_lon, 6),
                )
            )
    return tiles


def build_overpass_query(
    min_lat: float,
    min_lon: float,
    max_lat: float,
    max_lon: float,
    timeout_s: int = 90,
) -> str:
    """Construct Overpass QL query retrieving civic infrastructure within a bounding box."""
    s, w, n, e = min_lat, min_lon, max_lat, max_lon
    return (
        f"[out:json][timeout:{timeout_s}];\n"
        f"(\n"
        f'  node["man_made"="water_tower"]({s},{w},{n},{e});\n'
        f'  way["man_made"="water_tower"]({s},{w},{n},{e});\n'
        f'  node["man_made"="communications_tower"]({s},{w},{n},{e});\n'
        f'  way["man_made"="communications_tower"]({s},{w},{n},{e});\n'
        f'  node["man_made"="mast"]({s},{w},{n},{e});\n'
        f'  way["man_made"="mast"]({s},{w},{n},{e});\n'
        f'  node["man_made"="silo"]({s},{w},{n},{e});\n'
        f'  way["man_made"="silo"]({s},{w},{n},{e});\n'
        f'  node["emergency"="fire_lookout"]({s},{w},{n},{e});\n'
        f'  way["emergency"="fire_lookout"]({s},{w},{n},{e});\n'
        f'  node["man_made"="tower"]["tower:type"~"communication|observation"]({s},{w},{n},{e});\n'
        f'  way["man_made"="tower"]["tower:type"~"communication|observation"]({s},{w},{n},{e});\n'
        f");\n"
        f"out center tags;"
    )


def overpass_json_to_geojson(
    overpass_data: Dict[str, Any],
    region_code: str = "",
) -> Dict[str, Any]:
    """Convert raw Overpass API JSON response elements into a standard GeoJSON FeatureCollection."""
    features = [
        feat
        for elem in overpass_data.get("elements", [])
        if (feat := overpass_element_to_feature(elem, region_code=region_code)) is not None
    ]
    return {
        "type": "FeatureCollection",
        "region_code": region_code,
        "features": features,
    }
