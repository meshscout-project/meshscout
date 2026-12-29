"""Pure row and field parsing helpers for FCC ASR pipe-delimited records.

Provides cohesive, bounded-complexity helpers for:
- DMS coordinate tokenization, validation, and WGS84 decimal conversion
- CO.dat, EN.dat, and RA.dat streaming table parsing (RA.dat native meters)
- ANT/OWN and bulk record parsing, status filtering, and SiteCandidate construction
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from meshscout.core.contracts import (
    AccessDifficulty,
    Coordinate,
    RegionalBounds,
    SiteCandidate,
    SiteType,
)

FEET_TO_METERS = 0.3048

DISMANTLED_STATUS_TOKENS: Tuple[str, ...] = (
    "DISMANTLED",
    "DISMANTLE",
    "CANCELLED",
    "TERMINATED",
    "EXPIRED",
    "CANCEL",
)

CONSTRUCTED_STATUS_TOKENS: Tuple[str, ...] = ("C", "G", "CONSTRUCTED")


def extract_hemisphere(
    raw: str,
    hemisphere: Optional[str],
) -> Tuple[str, Optional[str]]:
    """Strip leading or trailing hemisphere indicator from a DMS string."""
    match_end = re.search(r"([NSEWnsew])$", raw)
    if match_end:
        found = match_end.group(1).upper()
        if hemisphere and hemisphere != found:
            raise ValueError(f"Conflicting hemisphere indicators: '{hemisphere}' and '{found}'")
        return raw[:-1].strip(), found

    match_start = re.match(r"^([NSEWnsew])\s*", raw)
    if match_start:
        found = match_start.group(1).upper()
        if hemisphere and hemisphere != found:
            raise ValueError(f"Conflicting hemisphere indicators: '{hemisphere}' and '{found}'")
        return raw[match_start.end():].strip(), found

    return raw, hemisphere


def tokenize_dms_components(raw: str, original_dms: Any) -> Tuple[float, float, float]:
    """Tokenize a cleaned DMS string into (degrees, minutes, seconds)."""
    tokens = [t for t in re.split(r"[\s\-:°\'\"dmsDMS]+", raw) if t]
    if not tokens:
        raise ValueError(f"Cannot parse DMS tokens from '{original_dms}'")
    if len(tokens) > 3:
        raise ValueError(f"Too many tokens in DMS string '{original_dms}': {tokens}")
    try:
        vals = [float(t) for t in tokens]
    except ValueError:
        if len(tokens) == 1:
            raise ValueError(f"Invalid DMS token: '{tokens[0]}'")
        raise ValueError(f"Invalid DMS tokens: {tokens}")
    deg = vals[0]
    minutes_val = vals[1] if len(vals) > 1 else 0.0
    seconds_val = vals[2] if len(vals) > 2 else 0.0
    return deg, minutes_val, seconds_val


def parse_dms_string(
    dms: Any,
    hemisphere: Optional[str],
) -> Tuple[Optional[float], float, float, float, Optional[str]]:
    """Parse a string DMS or signed decimal coordinate."""
    raw = str(dms).strip()
    if not raw:
        raise ValueError("Empty DMS coordinate string")

    is_negative_sign = False
    if raw.startswith("+"):
        raw = raw[1:].strip()
    elif raw.startswith("-"):
        rest = raw[1:].strip()
        if not any(ch in rest for ch in "-: '\"°"):
            val = _try_plain_negative_decimal(raw, hemisphere)
            if val is not None:
                return val, 0.0, 0.0, 0.0, hemisphere
        is_negative_sign = True
        raw = rest

    raw, hemisphere = extract_hemisphere(raw, hemisphere)
    deg, minutes_val, seconds_val = tokenize_dms_components(raw, dms)

    if is_negative_sign:
        if hemisphere in ("N", "E"):
            raise ValueError("Negative sign cannot be combined with North/East hemisphere indicator")
        if hemisphere is None:
            hemisphere = "W"

    return None, deg, minutes_val, seconds_val, hemisphere


def _try_plain_negative_decimal(raw: str, hemisphere: Optional[str]) -> Optional[float]:
    """Return float if raw is a plain negative decimal; raise if out of bounds."""
    try:
        val = float(raw)
    except ValueError:
        return None
    if hemisphere in ("N", "S") and not (-90.0 <= val <= 90.0):
        raise ValueError(f"Latitude {val} out of bounds [-90, 90]")
    if not (-180.0 <= val <= 180.0):
        raise ValueError(f"Coordinate {val} out of bounds [-180, 180]")
    return val


def validate_and_compute_decimal(
    deg: float,
    minutes_val: float,
    seconds_val: float,
    hemisphere: Optional[str],
) -> float:
    """Validate DMS component bounds, apply hemisphere sign, and enforce geodetic limits."""
    if deg < 0.0:
        raise ValueError(f"Degrees component must be non-negative, got {deg}")
    if minutes_val < 0.0 or minutes_val >= 60.0:
        raise ValueError(f"Minutes component must be in range [0, 60), got {minutes_val}")
    if seconds_val < 0.0 or seconds_val >= 60.0:
        raise ValueError(f"Seconds component must be in range [0, 60), got {seconds_val}")

    total = deg + (minutes_val / 60.0) + (seconds_val / 3600.0)
    if hemisphere in ("S", "W"):
        total = -total
    elif hemisphere is not None and hemisphere not in ("N", "E"):
        raise ValueError(f"Invalid hemisphere indicator: '{hemisphere}'. Expected N, S, E, or W.")

    if hemisphere in ("N", "S") and not (-90.0 <= total <= 90.0):
        raise ValueError(f"Latitude {total} out of bounds [-90, 90]")
    if not (-180.0 <= total <= 180.0):
        label = "Longitude" if hemisphere in ("E", "W") else "Coordinate"
        raise ValueError(f"{label} {total} out of bounds [-180, 180]")
    return total


def dms_to_decimal_core(
    dms: Any,
    direction_or_minutes: Any = None,
    seconds: Any = None,
    direction: Optional[str] = None,
) -> float:
    """Convert DMS or multi-arg coordinate to WGS84 decimal degrees."""
    if dms is None:
        raise ValueError("Coordinate cannot be None")

    hemisphere: Optional[str] = str(direction).strip().upper() if direction is not None else None
    if seconds is not None:
        deg = float(dms)
        minutes_val = float(direction_or_minutes) if direction_or_minutes is not None else 0.0
        seconds_val = float(seconds)
    elif isinstance(direction_or_minutes, str) and direction_or_minutes.strip().upper() in ("N", "S", "E", "W"):
        direct, deg, minutes_val, seconds_val, hemisphere = parse_dms_string(
            dms, direction_or_minutes.strip().upper()
        )
        if direct is not None:
            return direct
    elif direction_or_minutes is not None and not isinstance(direction_or_minutes, str):
        deg = float(dms)
        minutes_val = float(direction_or_minutes)
        seconds_val = 0.0
    else:
        direct, deg, minutes_val, seconds_val, hemisphere = parse_dms_string(dms, hemisphere)
        if direct is not None:
            return direct

    return validate_and_compute_decimal(deg, minutes_val, seconds_val, hemisphere)


def _col(parts: Sequence[str], idx: Optional[int], default: str = "") -> str:
    """Safely return stripped column value at idx, or default."""
    if idx is None or idx >= len(parts):
        return default
    return parts[idx].strip()


def parse_ant_parts(parts: List[str]) -> Optional[Dict[str, Any]]:
    """Parse an ANT pipe-delimited row into an intermediate record dict."""
    if len(parts) < 4:
        return None
    field_2 = parts[2]
    is_lat_2 = bool(re.search(r"\d+[\-:\s°]\d+", field_2) or any(h in field_2.upper() for h in ("N", "S")))
    idx = 4 if is_lat_2 else 5
    return {
        "reg_num": parts[1],
        "file_num": "" if is_lat_2 else parts[2],
        "lat_dms": parts[2] if is_lat_2 else parts[3],
        "lon_dms": parts[3] if is_lat_2 else _col(parts, 4),
        "struct_type": _col(parts, idx, "TOWER"),
        "height_agl": _col(parts, idx + 1, "0.0"),
        "elev_amsl": _col(parts, idx + 2, "0.0"),
        "height_amsl": _col(parts, idx + 3, "0.0"),
        "city": _col(parts, idx + 4),
        "state": _col(parts, idx + 5),
        "county": _col(parts, idx + 6),
        "status": _col(parts, idx + 7, "CONSTRUCTED"),
    }


def parse_own_parts(parts: List[str], owners: Dict[str, Dict[str, str]]) -> None:
    """Parse an OWN pipe-delimited row into the owners dictionary."""
    if len(parts) < 3:
        return
    owners[parts[1]] = {
        "owner_name": parts[2],
        "address": parts[3] if len(parts) > 3 else "",
        "city": parts[4] if len(parts) > 4 else "",
        "state": parts[5] if len(parts) > 5 else "",
        "zip": parts[6] if len(parts) > 6 else "",
        "phone": parts[7] if len(parts) > 7 else "",
        "frn": parts[8] if len(parts) > 8 else "",
    }


def build_asr_buffer_candidate(
    ant: Dict[str, Any],
    owners: Dict[str, Dict[str, str]],
    bounds: Optional[RegionalBounds],
) -> Optional[SiteCandidate]:
    """Convert a parsed ANT record + owner info into a SiteCandidate, or None if filtered."""
    if (ant.get("status") or "").strip().upper() in DISMANTLED_STATUS_TOKENS:
        return None
    try:
        lat = dms_to_decimal_core(ant["lat_dms"])
        lon = dms_to_decimal_core(ant["lon_dms"])
    except ValueError:
        return None

    elev_m = _safe_feet_to_meters(ant["elev_amsl"], digits=1, default=0.0)
    coord = Coordinate(lat=lat, lon=lon, elevation_m=elev_m)
    if bounds is not None and not bounds.contains(coord):
        return None

    mast_height_m = _safe_feet_to_meters(ant["height_agl"], digits=2, default=5.0)
    if mast_height_m <= 0.0:
        mast_height_m = 5.0

    reg_num = ant["reg_num"]
    owner_name = owners.get(reg_num, {}).get("owner_name", "").strip()
    city, state, county = ant["city"], ant["state"], ant["county"]
    name = format_asr_site_name(owner_name, city, reg_num)
    notes_parts = [f"FCC ASR: {reg_num}"]
    if owner_name:
        notes_parts.append(f"Owner: {owner_name}")
    notes_parts.append(f"Height AGL: {ant['height_agl']} ft ({mast_height_m:.1f} m)")
    notes_parts.append(f"Structure: {ant['struct_type']}")
    if city or county or state:
        loc_str = ", ".join(filter(None, [city, f"{county} Co." if county else "", state]))
        notes_parts.append(f"Location: {loc_str}")

    return SiteCandidate(
        site_id=f"ASR_{reg_num}",
        name=name,
        location=coord,
        site_type=SiteType.COMMUNICATIONS_TOWER,
        mast_height_m=mast_height_m,
        has_grid_power=True,
        solar_exposure_pct=95.0,
        access_difficulty=AccessDifficulty.DRIVE_UP,
        notes=" | ".join(notes_parts),
    )


def _safe_feet_to_meters(raw_val: Optional[str], digits: int, default: float) -> float:
    """Convert a string value in feet to meters, returning default on error."""
    try:
        return max(0.0, round(float(raw_val) * FEET_TO_METERS, digits)) if raw_val else default
    except (ValueError, TypeError):
        return default


def format_asr_site_name(
    owner_name: str,
    city: str,
    reg_num: str,
    struct_label: Optional[str] = None,
) -> str:
    """Format human-readable ASR site name."""
    if owner_name and city:
        return f"{owner_name} - {city}"
    if owner_name:
        return f"{owner_name} (ASR {reg_num})"
    prefix = f"ASR {struct_label}" if struct_label else "ASR Tower"
    return f"{prefix} {reg_num} - {city}" if city else f"{prefix} {reg_num}"


def extract_dismantled_id_from_parts(parts: List[str]) -> Optional[str]:
    """Return formatted ASR site_id if row parts indicate a dismantled/cancelled structure."""
    if not parts:
        return None
    rec_type = parts[0].upper()
    if rec_type == "ANT":
        if len(parts) < 4:
            return None
        field_2 = parts[2]
        is_lat_2 = bool(re.search(r"\d+[\-:\s°]\d+", field_2) or any(h in field_2.upper() for h in ("N", "S")))
        idx = 4 if is_lat_2 else 5
        status = parts[idx + 7] if len(parts) > idx + 7 else "CONSTRUCTED"
        if status.strip().upper() in DISMANTLED_STATUS_TOKENS:
            return f"ASR_{parts[1]}"
        return None

    if len(parts) >= 4 and parts[0].isdigit():
        if any(field.strip().upper() in DISMANTLED_STATUS_TOKENS for field in parts[1:]):
            return f"ASR_{parts[0]}"
    return None


def parse_coordinates_sequence(fields: Sequence[str]) -> Tuple[Optional[float], Optional[float]]:
    """Attempt to parse latitude and longitude from a sequence of raw tokens."""
    for i in range(len(fields) - 1):
        f1, f2 = fields[i].strip(), fields[i + 1].strip()
        if any(h in f1.upper() for h in ("N", "S")) and any(h in f2.upper() for h in ("E", "W")):
            try:
                return dms_to_decimal_core(f1), dms_to_decimal_core(f2)
            except ValueError:
                pass

    lat_lon = _parse_discrete_dms_sequence(fields)
    if lat_lon is not None:
        return lat_lon

    for i in range(len(fields) - 1):
        try:
            v1, v2 = float(fields[i]), float(fields[i + 1])
            if -90.0 <= v1 <= 90.0 and -180.0 <= v2 <= 180.0:
                return v1, v2
        except ValueError:
            pass
    return None, None


def _parse_discrete_dms_sequence(fields: Sequence[str]) -> Optional[Tuple[float, float]]:
    """Parse discrete (deg, min, sec, dir) tokens for lat and lon."""
    for i in range(len(fields) - 4):
        if fields[i + 3].strip().upper() not in ("N", "S"):
            continue
        for j in range(i + 4, len(fields) - 3):
            if fields[j + 3].strip().upper() in ("E", "W"):
                try:
                    lat = dms_to_decimal_core(fields[i], fields[i + 1], fields[i + 2], fields[i + 3])
                    lon = dms_to_decimal_core(fields[j], fields[j + 1], fields[j + 2], fields[j + 3])
                    return lat, lon
                except (ValueError, TypeError):
                    pass
    return None


def _parse_co_dms_component(
    deg_s: str,
    min_s: str,
    sec_s: str,
    dir_s: str,
    is_lon: bool,
) -> Optional[float]:
    """Parse a CO.dat DMS component with fallback to dms_to_decimal_core."""
    try:
        val = (float(deg_s) if deg_s else 0.0) + (float(min_s) if min_s else 0.0) / 60.0 + (
            float(sec_s) if sec_s else 0.0
        ) / 3600.0
        if is_lon:
            if dir_s == "E":
                return abs(val)
            if dir_s in ("W", "S", ""):
                return -abs(val)
            return val
        return -val if dir_s == "S" else val
    except (ValueError, TypeError):
        try:
            return dms_to_decimal_core(deg_s, min_s, sec_s, dir_s or ("W" if is_lon else "N"))
        except Exception:
            return None


def parse_co_dat_row(line: str) -> Optional[Tuple[str, str, float, float]]:
    """Parse a single CO.dat line into (reg_col3, reg_col4, lat, lon)."""
    parts = line.split("|")
    if not parts or parts[0].strip().upper() != "CO":
        return None
    reg_col3 = parts[3].strip() if len(parts) > 3 else ""
    reg_col4 = parts[4].strip() if len(parts) > 4 else ""
    if not reg_col3 and not reg_col4:
        return None

    lat: Optional[float] = None
    lon: Optional[float] = None
    lon_dir = parts[14].strip().upper() if len(parts) > 14 else ""

    if len(parts) > 14:
        lat = _parse_co_dms_component(
            parts[6].strip(), parts[7].strip(), parts[8].strip(), parts[9].strip().upper(), is_lon=False
        )
        lon = _parse_co_dms_component(
            parts[11].strip(), parts[12].strip(), parts[13].strip(), lon_dir, is_lon=True
        )

    lat = _fallback_co_lat(parts, lat)
    lon = _fallback_co_lon(parts, lon, lon_dir)
    if lat is None or lon is None or (lat == 0.0 and lon == 0.0):
        return None
    return reg_col3, reg_col4, lat, lon


def _fallback_co_lat(parts: List[str], lat: Optional[float]) -> Optional[float]:
    """Fallback to Col 10 decimal latitude if DMS parsing failed."""
    if lat is None and len(parts) > 10 and parts[10].strip():
        try:
            return float(parts[10].strip())
        except ValueError:
            pass
    return lat


def _fallback_co_lon(parts: List[str], lon: Optional[float], lon_dir: str) -> Optional[float]:
    """Fallback to Col 15 decimal longitude if DMS parsing failed."""
    if lon is None and len(parts) > 15 and parts[15].strip():
        try:
            val = float(parts[15].strip())
            if lon_dir == "E":
                return abs(val)
            if lon_dir in ("W", "S") or not lon_dir:
                return -abs(val) if val > 0 else val
            return val
        except ValueError:
            pass
    return lon


def stream_co_coords(co_path: Path) -> Dict[str, Tuple[float, float]]:
    """Stream CO.dat line-by-line into a bounded reg/sys_id -> (lat, lon) map."""
    coords: Dict[str, Tuple[float, float]] = {}
    with open(co_path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parsed = parse_co_dat_row(line)
            if parsed is None:
                continue
            reg_col3, reg_col4, lat, lon = parsed
            if reg_col4:
                coords[reg_col4] = (lat, lon)
            if reg_col3 and reg_col3 not in coords:
                coords[reg_col3] = (lat, lon)
    return coords


def stream_en_owners(en_path: Optional[Path]) -> Dict[str, Tuple[str, str, str]]:
    """Stream EN.dat line-by-line, preferring entity type 'O' (Owner) over 'R'."""
    owners: Dict[str, Tuple[str, str, str]] = {}
    owner_types: Dict[str, str] = {}
    if en_path is None or not en_path.exists():
        return owners

    with open(en_path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("|")
            if _col(parts, 0).upper() != "EN":
                continue
            reg_col3, reg_col4 = _col(parts, 3), _col(parts, 4)
            if not reg_col3 and not reg_col4:
                continue
            entity_type = _col(parts, 5).upper()
            info = (_col(parts, 9), _col(parts, 20), _col(parts, 21))
            _update_en_owner_preference(owners, owner_types, (reg_col3, reg_col4), entity_type, info)
    return owners


def _update_en_owner_preference(
    owners: Dict[str, Tuple[str, str, str]],
    owner_types: Dict[str, str],
    regs: Tuple[str, str],
    entity_type: str,
    info: Tuple[str, str, str],
) -> None:
    """Record EN.dat owner info, preferring entity code 'O' over other types."""
    is_owner = entity_type == "O"
    for reg in regs:
        if not reg:
            continue
        if reg not in owners or is_owner or owner_types.get(reg) != "O":
            owners[reg] = info
            owner_types[reg] = "O" if is_owner else entity_type


def parse_ra_dat_row(
    line: str,
    coords: Dict[str, Tuple[float, float]],
    seen_ids: Set[str],
    bounds: Optional[RegionalBounds],
) -> Optional[Dict[str, Any]]:
    """Parse an RA.dat row using native METERS (Cols 28, 29, 30) and >=15m AGL filter."""
    parts = line.split("|")
    if _col(parts, 0).upper() != "RA" or _col(parts, 8).upper() not in CONSTRUCTED_STATUS_TOKENS:
        return None

    reg_num, sys_id = _col(parts, 3), _col(parts, 4)
    target_key = reg_num or sys_id
    coord_tuple = coords.get(sys_id) or coords.get(reg_num) if target_key else None
    mast_height_m = _parse_ra_native_height_m(parts) if coord_tuple is not None else None
    if coord_tuple is None or mast_height_m is None:
        return None

    coord = Coordinate(lat=coord_tuple[0], lon=coord_tuple[1], elevation_m=_parse_ra_native_elev_m(parts))
    if bounds is not None and not bounds.contains(coord):
        return None

    site_id = resolve_asr_site_id(target_key, reg_num, sys_id, seen_ids)
    if site_id is None:
        return None
    seen_ids.add(site_id)

    return {
        "site_id": site_id,
        "target_key": target_key,
        "reg_num": reg_num,
        "sys_id": sys_id,
        "coord": coord,
        "mast_height_m": mast_height_m,
        "struct_type_str": _col(parts, 32) or "TOWER",
        "city": _col(parts, 24),
        "state": _col(parts, 25),
    }


def _parse_ra_native_height_m(parts: List[str]) -> Optional[float]:
    """Parse RA.dat native meter heights (Cols 30, 28) and enforce >= 15.0 m."""
    p30 = parts[30].strip() if len(parts) > 30 else ""
    p28 = parts[28].strip() if len(parts) > 28 else ""
    try:
        h30 = float(p30) if p30 else 0.0
    except (ValueError, TypeError):
        h30 = 0.0
    try:
        h28 = float(p28) if p28 else 0.0
    except (ValueError, TypeError):
        h28 = 0.0
    mast_height_m = h30 if h30 > 0.0 else h28
    return round(mast_height_m, 2) if mast_height_m >= 15.0 else None


def _parse_ra_native_elev_m(parts: List[str]) -> float:
    """Parse RA.dat native meter ground elevation AMSL (Col 29)."""
    p29 = parts[29].strip() if len(parts) > 29 else ""
    try:
        return round(float(p29), 1) if p29 else 0.0
    except (ValueError, TypeError):
        return 0.0


def resolve_asr_site_id(
    target_key: str,
    reg_num: str,
    sys_id: str,
    seen_ids: Set[str],
) -> Optional[str]:
    """Resolve a unique ASR site_id against seen_ids, or None if duplicate."""
    site_id = f"ASR_{target_key}"
    if site_id not in seen_ids:
        return site_id
    if sys_id and f"ASR_{reg_num}_{sys_id}" not in seen_ids:
        return f"ASR_{reg_num}_{sys_id}"
    if sys_id and f"ASR_{sys_id}" not in seen_ids:
        return f"ASR_{sys_id}"
    return None


def parse_bulk_owner_parts(parts: List[str], owners: Dict[str, Dict[str, str]]) -> None:
    """Parse OWN or EN pipe-delimited parts into the bulk owners dict."""
    rec_type = parts[0].upper()
    if rec_type == "OWN" and len(parts) >= 3:
        owners[parts[1]] = {
            "owner_name": parts[2],
            "address": parts[3] if len(parts) > 3 else "",
            "city": parts[4] if len(parts) > 4 else "",
            "state": parts[5] if len(parts) > 5 else "",
        }
    elif rec_type == "EN" and len(parts) >= 3:
        if len(parts) > 6 and parts[3].isdigit():
            reg_num, owner_name = parts[3], parts[6]
            city = parts[15] if len(parts) > 15 else ""
            state = parts[16] if len(parts) > 16 else ""
        else:
            reg_num, owner_name = parts[1], parts[2]
            city = parts[4] if len(parts) > 4 else ""
            state = parts[5] if len(parts) > 5 else ""
        owners[reg_num] = {"owner_name": owner_name, "address": "", "city": city, "state": state}


def parse_bulk_ra_parts(parts: List[str], struct_dict: Dict[str, Dict[str, Any]]) -> None:
    """Parse RA pipe-delimited parts into struct_dict (native meters)."""
    sys_id = ""
    if len(parts) >= 30:
        reg_num, sys_id = _col(parts, 3), _col(parts, 4)
        height_agl = _col(parts, 30) or _col(parts, 28)
        elev_amsl = _col(parts, 29)
        struct_type = _col(parts, 32) or "TOWER"
        city, state, county = _col(parts, 24), _col(parts, 25), ""
    elif len(parts) > 4 and parts[3].isdigit():
        reg_num, struct_type = parts[3], parts[4]
        height_agl, elev_amsl = _col(parts, 5, "0.0"), _col(parts, 6, "0.0")
        city, state, county = _col(parts, 8), _col(parts, 9), _col(parts, 10)
    elif len(parts) > 3:
        reg_num, struct_type = parts[1], parts[2]
        height_agl, elev_amsl = parts[3], _col(parts, 4, "0.0")
        city, state, county = _col(parts, 5), _col(parts, 6), _col(parts, 7)
    else:
        return

    entry = {
        "struct_type": struct_type, "height_agl": height_agl, "elev_amsl": elev_amsl,
        "city": city, "state": state, "county": county, "is_meters": True, "sys_id": sys_id,
    }
    if reg_num:
        struct_dict[reg_num] = entry
    if sys_id:
        struct_dict[sys_id] = entry


def parse_bulk_coord_record(parts: List[str]) -> Optional[Dict[str, Any]]:
    """Parse a CO, ANT, or numeric fallback row into a bulk raw record."""
    rec_type = parts[0].upper()
    if rec_type == "CO" and len(parts) >= 4:
        return _parse_bulk_co_parts(parts)
    if rec_type == "ANT":
        ant = parse_ant_parts(parts)
        if ant is None:
            return None
        try:
            lat = dms_to_decimal_core(ant["lat_dms"])
            lon = dms_to_decimal_core(ant["lon_dms"])
        except ValueError:
            return None
        return {
            "reg_num": ant["reg_num"], "lat": lat, "lon": lon,
            "struct_type": ant["struct_type"], "height_agl": ant["height_agl"],
            "elev_amsl": ant["elev_amsl"], "city": ant["city"],
            "state": ant["state"], "county": ant["county"], "status": ant["status"],
        }
    if len(parts) >= 4 and parts[0].isdigit():
        try:
            lat, lon = dms_to_decimal_core(parts[1]), dms_to_decimal_core(parts[2])
        except ValueError:
            return None
        return {
            "reg_num": parts[0], "lat": lat, "lon": lon,
            "struct_type": parts[4] if len(parts) > 4 else "TOWER",
            "height_agl": parts[3], "elev_amsl": "0.0",
            "city": "", "state": "", "county": "", "status": "CONSTRUCTED",
        }
    return None


def _parse_bulk_co_parts(parts: List[str]) -> Optional[Dict[str, Any]]:
    """Parse CO parts into a raw coordinate record."""
    if parts[1].isdigit() and len(parts[1]) >= 6:
        reg_num, coord_parts = parts[1], parts[2:]
    elif len(parts) > 3 and parts[3].isdigit():
        reg_num, coord_parts = parts[3], parts[4:]
    elif parts[2].isdigit():
        reg_num, coord_parts = parts[2], parts[3:]
    else:
        reg_num, coord_parts = parts[1], parts[2:]

    lat, lon = parse_coordinates_sequence(coord_parts)
    if lat is None or lon is None:
        return None
    return {
        "reg_num": reg_num, "lat": lat, "lon": lon, "struct_type": None,
        "height_agl": None, "elev_amsl": None, "city": "", "state": "",
        "county": "", "status": "CONSTRUCTED",
    }


def merge_ra_structure_info(rec: Dict[str, Any], struct_dict: Dict[str, Dict[str, Any]]) -> None:
    """Merge RA structure metadata into a CO raw record in place."""
    s_info = struct_dict.get(rec["reg_num"])
    if not s_info:
        return
    for key in ("struct_type", "height_agl", "elev_amsl", "city", "state", "county"):
        if not rec.get(key):
            rec[key] = s_info.get(key, "" if key in ("city", "state", "county") else None)
    if s_info.get("is_meters"):
        rec["is_meters"] = True
    if s_info.get("sys_id"):
        rec["sys_id"] = s_info["sys_id"]


def build_bulk_candidate(
    rec: Dict[str, Any],
    owners: Dict[str, Dict[str, str]],
    seen_ids: Set[str],
    bounds: Optional[RegionalBounds],
    classifiers: Tuple[Callable[[str], SiteType], Callable[[str, str], str]],
) -> Optional[Tuple[SiteCandidate, Dict[str, str]]]:
    """Build a (SiteCandidate, metadata) pair from a merged bulk record."""
    if (rec.get("status") or "").strip().upper() in DISMANTLED_STATUS_TOKENS:
        return None
    coord, mast_height_m = _compute_bulk_geometry(rec)
    if bounds is not None and not bounds.contains(coord):
        return None

    reg_num = rec["reg_num"]
    site_id = resolve_asr_site_id(reg_num, reg_num, rec.get("sys_id", ""), seen_ids)
    if site_id is None:
        return None
    seen_ids.add(site_id)

    classify_struct, classify_owner = classifiers
    owner_info = owners.get(reg_num, {})
    owner_name = owner_info.get("owner_name", "").strip()
    struct_str = rec.get("struct_type") or "TOWER"
    city = rec.get("city") or owner_info.get("city", "")
    state = rec.get("state") or owner_info.get("state", "")
    county = rec.get("county", "")
    owner_cat = classify_owner(owner_name, f"{struct_str} {city} {state}")

    notes = _format_bulk_notes(
        reg_num, owner_name, owner_cat, struct_str,
        (rec.get("height_agl"), mast_height_m), (city, county, state),
    )
    candidate = SiteCandidate(
        site_id=site_id,
        name=format_asr_site_name(owner_name, city, reg_num, struct_label=struct_str),
        location=coord,
        site_type=classify_struct(struct_str),
        mast_height_m=mast_height_m,
        has_grid_power=True,
        solar_exposure_pct=95.0,
        access_difficulty=AccessDifficulty.DRIVE_UP,
        notes=notes,
    )
    meta = {"jurisdiction": state or "", "owner": owner_name or "", "owner_category": owner_cat or "", "source_record_id": str(reg_num)}
    return candidate, meta


def _compute_bulk_geometry(rec: Dict[str, Any]) -> Tuple[Coordinate, float]:
    """Compute Coordinate and mast_height_m respecting native meters vs feet."""
    is_meters = bool(rec.get("is_meters"))
    elev_raw = rec.get("elev_amsl")
    try:
        elev_m = round(float(elev_raw) * (1.0 if is_meters else FEET_TO_METERS), 1) if elev_raw else 0.0
    except ValueError:
        elev_m = 0.0

    height_raw = rec.get("height_agl")
    try:
        if is_meters:
            mast_height_m = max(0.0, round(float(height_raw), 2)) if height_raw else 5.0
        else:
            mast_height_m = max(0.0, round(float(height_raw or 0.0) * FEET_TO_METERS, 2)) or 5.0
    except ValueError:
        mast_height_m = 5.0
    return Coordinate(lat=rec["lat"], lon=rec["lon"], elevation_m=elev_m), mast_height_m


def _format_bulk_notes(
    reg_num: str,
    owner_name: str,
    owner_cat: str,
    struct_str: str,
    heights: Tuple[Any, float],
    location: Tuple[str, str, str],
) -> str:
    """Format notes string for bulk ASR SiteCandidate."""
    height_raw, mast_height_m = heights
    city, county, state = location
    parts = [f"FCC ASR: {reg_num}"]
    if owner_name:
        parts.append(f"Owner: {owner_name}")
    parts.append(f"Owner Category: {owner_cat}")
    parts.append(f"Structure: {struct_str}")
    parts.append(f"Height AGL: {height_raw or '0.0'} ft ({mast_height_m:.1f} m)")
    if city or county or state:
        loc_str = ", ".join(filter(None, [city, f"{county} Co." if county else "", state]))
        parts.append(f"Location: {loc_str}")
    return " | ".join(parts)
