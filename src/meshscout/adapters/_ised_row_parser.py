"""Pure row and field parsing helpers for Canadian ISED SMS / TAFL records.

Provides cohesive, bounded-complexity helpers for:
- 61-column headerless TAFL_LTAF.csv, headered extract, and positional column mapping
- Coordinate, elevation, mast height, and RegionalBounds filtering
- 1-arcsecond (~30m) spatial station collapse and composite group merging
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Callable, Dict, List, Optional, Tuple

from meshscout.adapters._fcc_row_parser import FEET_TO_METERS, dms_to_decimal_core
from meshscout.core.contracts import (
    AccessDifficulty,
    Coordinate,
    RegionalBounds,
    SiteCandidate,
    SiteType,
)


@dataclass
class StationGroup:
    """Internal grouping accumulator for O(1) spatial station collapse."""

    prov: str
    lat: float
    lon: float
    elevation_m: float
    max_mast_height_m: float
    clean_id: str
    row_idx: int
    site_name: str
    struct_type_raw: str
    licensees: List[str]
    site_type: SiteType
    owner_cat: str


@dataclass
class IsedColumnMap:
    """Resolved column indices for ISED SMS CSV/TSV/pipe-delimited rows."""

    id_idx: Optional[int] = None
    licensee_idx: Optional[int] = None
    site_name_idx: Optional[int] = None
    lat_idx: Optional[int] = None
    lon_idx: Optional[int] = None
    height_idx: Optional[int] = None
    elev_idx: Optional[int] = None
    struct_type_idx: Optional[int] = None
    prov_idx: Optional[int] = None


def resolve_ised_columns(first_row: List[str]) -> Tuple[IsedColumnMap, bool]:
    """Detect TAFL 61-column, headered extract, or legacy positional format."""
    first_col_clean = first_row[0].strip().strip('"\'').upper()
    if len(first_row) >= 55 and first_col_clean in ("TX", "RX", "TXRX"):
        cols = IsedColumnMap(
            id_idx=2,
            site_name_idx=31,
            prov_idx=39,
            lat_idx=40,
            lon_idx=41,
            elev_idx=42,
            height_idx=43,
            licensee_idx=54,
        )
        return cols, False

    lowered = [c.lower().replace("_", " ").replace("-", " ") for c in first_row]
    is_header = any(
        any(k in cell for k in ("licensee", "titulaire", "site", "latitude", "lat", "ban", "hauteur", "height", "station"))
        for cell in lowered
    )
    if is_header:
        return _map_headered_columns(lowered), True
    return _map_positional_columns(len(first_row)), False


_HEADER_FIELD_RULES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("licensee_idx", ("licensee", "titulaire", "operator", "owner", "client", "compagnie", "company")),
    ("site_name_idx", ("site name", "location", "emplacement", "nom", "description", "address")),
    ("lat_idx", ("latitude", "lat")),
    ("lon_idx", ("longitude", "long", "lon")),
    ("height_idx", ("structure height", "height", "hauteur", "mast height")),
    ("elev_idx", ("elevation", "elev", "altitude", "amsl", "asml", "ground elev")),
    ("prov_idx", ("province", "prov", "territory", "territoire", "jurisdiction", "state", "region")),
)

_ID_KEYWORDS: Tuple[str, ...] = (
    "site id", "station id", "identifiant", "numero", "numéro", "record id", "ban",
)


def _map_headered_columns(lowered: List[str]) -> IsedColumnMap:
    """Map column indices from a header row."""
    cols = IsedColumnMap()
    for idx, cell in enumerate(lowered):
        if cols.id_idx is None and (cell in ("id", "ban") or any(k in cell for k in _ID_KEYWORDS)):
            cols.id_idx = idx
            continue
        for attr, keywords in _HEADER_FIELD_RULES:
            if getattr(cols, attr) is None and any(k in cell for k in keywords):
                setattr(cols, attr, idx)
                break

    cols.struct_type_idx = _find_struct_type_col(lowered)
    if cols.licensee_idx is None:
        cols.licensee_idx = next((i for i, c in enumerate(lowered) if "ban" in c), None)
    return cols


def _find_struct_type_col(lowered: List[str]) -> Optional[int]:
    """Disambiguate structure type from station type / site type."""
    for idx, cell in enumerate(lowered):
        if any(k in cell for k in ("structure type", "type de structure", "struct type")):
            return idx
    for idx, cell in enumerate(lowered):
        if ("structure" in cell and "station" not in cell) or cell == "type":
            return idx
    return None


def _map_positional_columns(num_cols: int) -> IsedColumnMap:
    """Map column indices for headerless legacy positional formats."""
    if num_cols >= 7:
        return IsedColumnMap(id_idx=0, licensee_idx=1, site_name_idx=2, lat_idx=3, lon_idx=4, height_idx=5, struct_type_idx=6)
    if num_cols == 6:
        return IsedColumnMap(licensee_idx=0, site_name_idx=1, lat_idx=2, lon_idx=3, height_idx=4, struct_type_idx=5)
    return IsedColumnMap(
        licensee_idx=0,
        site_name_idx=1,
        lat_idx=2,
        lon_idx=3,
        height_idx=4 if num_cols > 4 else None,
    )


def _opt_cell(row: List[str], idx: Optional[int], default: str = "") -> str:
    """Safely return stripped cell value at idx, or default."""
    return row[idx].strip() if idx is not None and idx < len(row) else default


def parse_ised_row_fields(
    row: List[str],
    cols: IsedColumnMap,
    row_idx: int,
    bounds: Optional[RegionalBounds],
) -> Optional[Dict[str, object]]:
    """Parse and bounds-filter a single ISED SMS row into normalized field values."""
    if not row or not any(cell.strip() for cell in row) or row[0].strip().startswith("#"):
        return None
    if (cols.lat_idx is not None and cols.lat_idx >= len(row)) or (cols.lon_idx is not None and cols.lon_idx >= len(row)):
        return None

    lat_lon = _parse_ised_lat_lon(row, cols.lat_idx, cols.lon_idx)
    if lat_lon is None:
        return None
    lat, lon = lat_lon
    elev_m = _parse_ised_elevation(row, cols.elev_idx)
    if bounds is not None and not bounds.contains(Coordinate(lat=lat, lon=lon, elevation_m=elev_m)):
        return None

    licensee = _clean_cell(row, cols.licensee_idx)
    return {
        "lat": lat,
        "lon": lon,
        "elev_m": elev_m,
        "mast_height_m": _parse_ised_height(row, cols.height_idx),
        "licensee": licensee,
        "site_name": _clean_cell(row, cols.site_name_idx),
        "struct_type_raw": _opt_cell(row, cols.struct_type_idx, "Tower"),
        "prov": _opt_cell(row, cols.prov_idx).upper(),
        "clean_id": _extract_ised_clean_id(row, cols.id_idx, licensee, row_idx),
        "row_idx": row_idx,
    }


def _parse_ised_lat_lon(
    row: List[str],
    lat_idx: Optional[int],
    lon_idx: Optional[int],
) -> Optional[Tuple[float, float]]:
    """Parse WGS84 lat/lon from ISED row, enforcing Canadian West longitude sign."""
    raw_lat = row[lat_idx].strip() if lat_idx is not None and lat_idx < len(row) else ""
    raw_lon = row[lon_idx].strip() if lon_idx is not None and lon_idx < len(row) else ""
    if not raw_lat or not raw_lon:
        return None
    try:
        lat = dms_to_decimal_core(raw_lat)
        lon = dms_to_decimal_core(raw_lon)
    except (ValueError, TypeError):
        return None
    if lon > 0 and 40.0 <= lat <= 85.0:
        lon = -abs(lon)
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return lat, lon


def _parse_ised_elevation(row: List[str], elev_idx: Optional[int]) -> float:
    """Parse ground elevation AMSL in meters."""
    if elev_idx is None or elev_idx >= len(row):
        return 0.0
    elev_raw = row[elev_idx].strip()
    if not elev_raw:
        return 0.0
    try:
        cleaned = re.sub(r"[^\d\.\-]", "", elev_raw)
        return round(float(cleaned), 2) if cleaned else 0.0
    except ValueError:
        return 0.0


def _parse_ised_height(row: List[str], height_idx: Optional[int]) -> float:
    """Parse mast height AGL in meters (converting explicit ft/feet inputs)."""
    height_raw = row[height_idx].strip() if height_idx is not None and height_idx < len(row) else "5.0"
    try:
        cleaned = re.sub(r"[^\d\.\-]", "", height_raw)
        val = float(cleaned) if cleaned else 5.0
        if "ft" in height_raw.lower() or "feet" in height_raw.lower():
            mast_m = max(0.0, round(val * FEET_TO_METERS, 2))
        else:
            mast_m = max(0.0, round(val, 2))
        return mast_m if mast_m != 0.0 else 5.0
    except ValueError:
        return 5.0


def _clean_cell(row: List[str], idx: Optional[int]) -> str:
    """Strip quotes and collapse whitespace for an optional cell index."""
    if idx is None or idx >= len(row):
        return ""
    val = row[idx].strip()
    return re.sub(r"\s+", " ", val.strip('"\'')) if val else ""


def _extract_ised_clean_id(
    row: List[str],
    id_idx: Optional[int],
    licensee: str,
    row_idx: int,
) -> str:
    """Extract and sanitize ISED station identifier."""
    raw_id = row[id_idx].strip() if id_idx is not None and id_idx < len(row) else ""
    if not raw_id:
        if licensee and (licensee.isdigit() or (len(licensee) <= 10 and "-" in licensee)):
            raw_id = licensee
        else:
            raw_id = f"{row_idx:05d}"
    clean_id = re.sub(r"[^A-Za-z0-9_-]", "", raw_id)
    if clean_id.upper().startswith("ISED_"):
        clean_id = clean_id[5:]
    return clean_id or f"{row_idx:05d}"


def merge_station_group(
    collapsed_groups: Dict[Tuple[str, int, int], StationGroup],
    parsed: Dict[str, object],
    classify_struct: Callable[[str], SiteType],
    classify_owner: Callable[[str, str], str],
) -> None:
    """Collapse a parsed ISED row into its 1-arcsecond (~30m) spatial grid group."""
    prov = str(parsed["prov"])
    lat = float(parsed["lat"])  # type: ignore[arg-type]
    lon = float(parsed["lon"])  # type: ignore[arg-type]
    elev_m = float(parsed["elev_m"])  # type: ignore[arg-type]
    mast_height_m = float(parsed["mast_height_m"])  # type: ignore[arg-type]
    licensee = str(parsed["licensee"])
    site_name = str(parsed["site_name"])
    struct_raw = str(parsed["struct_type_raw"])

    grid_key = (prov, round(lat * 3600), round(lon * 3600))
    if grid_key not in collapsed_groups:
        collapsed_groups[grid_key] = StationGroup(
            prov=prov,
            lat=lat,
            lon=lon,
            elevation_m=elev_m,
            max_mast_height_m=mast_height_m,
            clean_id=str(parsed["clean_id"]),
            row_idx=int(parsed["row_idx"]),  # type: ignore[arg-type]
            site_name=site_name,
            struct_type_raw=struct_raw,
            licensees=[licensee] if licensee else [],
            site_type=classify_struct(struct_raw),
            owner_cat=classify_owner(licensee, f"{struct_raw} {site_name}"),
        )
        return

    group = collapsed_groups[grid_key]
    group.max_mast_height_m = max(group.max_mast_height_m, mast_height_m)
    group.elevation_m = max(group.elevation_m, elev_m)
    if licensee and licensee not in group.licensees and len(group.licensees) < 5:
        group.licensees.append(licensee)
    if not group.site_name and site_name:
        group.site_name = site_name
    if group.struct_type_raw in ("Tower", "") and struct_raw not in ("Tower", ""):
        group.struct_type_raw = struct_raw
        group.site_type = classify_struct(struct_raw)
    if licensee:
        group.owner_cat = classify_owner(", ".join(group.licensees), f"{group.struct_type_raw} {group.site_name}")


def build_ised_candidate(
    group: StationGroup,
    seen_ids: set[str],
) -> Tuple[SiteCandidate, Dict[str, str]]:
    """Construct a SiteCandidate and metadata dict from a collapsed StationGroup."""
    coord = Coordinate(lat=group.lat, lon=group.lon, elevation_m=group.elevation_m)
    site_id = f"ISED_{group.clean_id}"
    if site_id in seen_ids:
        site_id = f"{site_id}_{group.row_idx}"
    seen_ids.add(site_id)

    primary = group.licensees[0] if group.licensees else ""
    if primary and group.site_name:
        name = f"{primary} - {group.site_name}"
    elif group.site_name:
        name = f"{group.site_name} (ISED {group.clean_id})"
    elif primary:
        name = f"{primary} (ISED {group.clean_id})"
    else:
        name = f"ISED Tower {group.clean_id}"

    notes = _format_ised_notes(group)
    candidate = SiteCandidate(
        site_id=site_id,
        name=name,
        location=coord,
        site_type=group.site_type,
        mast_height_m=group.max_mast_height_m,
        has_grid_power=True,
        solar_exposure_pct=95.0,
        access_difficulty=AccessDifficulty.DRIVE_UP,
        notes=notes,
    )
    meta: Dict[str, str] = {
        "jurisdiction": group.prov,
        "owner": ", ".join(group.licensees) if group.licensees else "",
        "owner_category": group.owner_cat,
        "source_record_id": group.clean_id,
    }
    return candidate, meta


def _format_ised_notes(group: StationGroup) -> str:
    """Format notes string for an ISED SiteCandidate."""
    parts = [f"ISED SMS: {group.clean_id}"]
    if group.licensees:
        label = "Licensee" if len(group.licensees) == 1 else "Licensees"
        parts.append(f"{label}: {', '.join(group.licensees)}")
    parts.append(f"Owner Category: {group.owner_cat}")
    parts.append(f"Structure: {group.struct_type_raw}")
    parts.append(f"Height: {group.max_mast_height_m:.1f} m")
    if group.elevation_m > 0:
        parts.append(f"Elevation: {group.elevation_m:.1f} m")
    if group.site_name:
        parts.append(f"Location: {group.site_name}")
    return " | ".join(parts)
