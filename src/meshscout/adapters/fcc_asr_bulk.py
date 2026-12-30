"""FCC Antenna Structure Registration (ASR) Bulk Adapter.

Parses FCC ASR bulk database files and exports (ANT.dat, OWN.dat, CO.dat, EN.dat, RA.dat),
classifies tower ownership categories and structure types, converts coordinates to WGS84,
and produces SiteCandidate records for regional mesh network planning.
"""

from __future__ import annotations

from enum import Enum
import functools
from pathlib import Path
import re
from typing import Any, Dict, Iterator, List, Optional, Sequence, Set, Tuple, Union

from meshscout.adapters._fcc_row_parser import (
    build_bulk_candidate,
    format_asr_site_name,
    merge_ra_structure_info,
    parse_bulk_coord_record,
    parse_bulk_owner_parts,
    parse_bulk_ra_parts,
    parse_coordinates_sequence,
    parse_ra_dat_row,
    stream_co_coords,
    stream_en_owners,
)
from meshscout.adapters.fcc_asr import FEET_TO_METERS, dms_to_decimal
from meshscout.core.contracts import (
    AccessDifficulty,
    RegionalBounds,
    SiteCandidate,
    SiteType,
)


class OwnerCategory(str, Enum):
    """Categorization of tower infrastructure ownership."""

    CIVIC_PUBLIC_SAFETY = "civic_public_safety"
    COOP_UTILITY_AG = "coop_utility_ag"
    COMMERCIAL_CARRIER = "commercial_carrier"
    UNKNOWN = "unknown"


_CIVIC_PATTERNS = [
    r"\bpolice\b", r"\bfire\b", r"\bsheriff\b", r"\btown of\b", r"\bcity of\b",
    r"\bvillage of\b", r"\bcounty of\b", r"\bdepartment\b", r"\bdept\b",
    r"\bpublic safety\b", r"\bstate of\b", r"\buniversity\b", r"\bcollege\b",
    r"\bschool\b", r"\bwater district\b", r"\bemergency\b", r"\bems\b",
    r"\bdnr\b", r"\bdec\b", r"\busfs\b", r"\bdot\b", r"\bville de\b",
    r"\bmunicipal", r"\bs[eé]curit[eé] publique\b",
    r"\bs[uû]ret[eé] du qu[eé]bec\b", r"\brcmp\b", r"\bgrc\b",
    r"\bgovernment\b", r"\bgouvernement\b",
]

_COOP_UTILITY_AG_PATTERNS = [
    r"\belectric\b", r"\bpower\b", r"\benergy\b", r"\blight\b", r"\bcoop\b",
    r"\bco-op\b", r"\bcooperative\b", r"\bwater authority\b", r"\bfarm\b",
    r"\bgrain\b", r"\bsilo\b", r"\birrigation\b", r"\bdairy\b", r"\bhydro\b",
    r"\bagricultur",
]

_COMMERCIAL_PATTERNS = [
    r"\bamerican tower\b", r"\bcrown castle\b", r"\bsba\b", r"\bverizon\b",
    r"\bat&t\b", r"\batt\b", r"\bt-mobile\b", r"\btmobile\b", r"\bsprint\b",
    r"\bcellular\b", r"\btelecom\b", r"\btower llc\b", r"\bwireless\b",
    r"\bbell\b", r"\btelus\b", r"\brogers\b", r"\bvid[eé]otron\b",
    r"\bvertical bridge\b", r"\btowerco\b",
]

_COMMERCIAL_FALLBACK_PATTERNS = [
    r"\btower\b", r"\bcell\b", r"\bbroadcast\b", r"\brepeater\b", r"\bmast\b",
    r"\bpole\b", r"\bmonopole\b", r"\bguyed\b", r"\blattice\b", r"\bantenna\b",
    r"\bllc\b", r"\binc\b", r"\bcorp\b", r"\bcorporation\b", r"\bltd\b",
    r"\bholdings\b", r"\bcommunications\b", r"\bbroadcasting\b", r"\bnetwork\b",
    r"\bmedia\b", r"\bproperties\b",
]

_CIVIC_REGEX = re.compile("|".join(_CIVIC_PATTERNS), re.IGNORECASE)
_COOP_UTILITY_AG_REGEX = re.compile("|".join(_COOP_UTILITY_AG_PATTERNS), re.IGNORECASE)
_COMMERCIAL_REGEX = re.compile("|".join(_COMMERCIAL_PATTERNS), re.IGNORECASE)
_COMMERCIAL_FALLBACK_REGEX = re.compile("|".join(_COMMERCIAL_FALLBACK_PATTERNS), re.IGNORECASE)


@functools.lru_cache(maxsize=16384)
def classify_tower_ownership(owner_name: str, notes: str = "") -> str:
    """Classify tower ownership into civic_public_safety, coop_utility_ag, or commercial_carrier."""
    text = f"{owner_name or ''} {notes or ''}".lower()
    if _CIVIC_REGEX.search(text):
        return OwnerCategory.CIVIC_PUBLIC_SAFETY.value
    if _COOP_UTILITY_AG_REGEX.search(text):
        return OwnerCategory.COOP_UTILITY_AG.value
    if _COMMERCIAL_REGEX.search(text) or _COMMERCIAL_FALLBACK_REGEX.search(text):
        return OwnerCategory.COMMERCIAL_CARRIER.value
    return OwnerCategory.UNKNOWN.value


@functools.lru_cache(maxsize=512)
def classify_fcc_structure_type(struct_code_or_desc: str) -> SiteType:
    """Classify FCC structure code or description into a typed SiteType."""
    if not struct_code_or_desc:
        return SiteType.COMMUNICATIONS_TOWER
    token = struct_code_or_desc.strip().upper().replace("-", " ").replace("_", " ")
    if "WATER TANK" in token or "WATER TOWER" in token or re.search(r"\b(TANK|WT|TK)\b", token):
        return SiteType.WATER_TOWER
    if "SILO" in token:
        return SiteType.SILO
    if any(k in token for k in ("LOOKOUT", "FIRE TOWER", "FIRE WATCH", "FIRE LOOKOUT")) or token == "FIRE":
        return SiteType.FIRE_LOOKOUT
    if any(k in token for k in ("BLDG", "ROOF", "BUILDING", "ROOFTOP")):
        return SiteType.BUILDING_ROOFTOP
    if any(k in token for k in ("RESEARCH", "OBS", "OBSERVATORY", "FLUX")):
        return SiteType.RESEARCH_TOWER
    return SiteType.COMMUNICATIONS_TOWER


def _is_existing_dir(input_val: Union[str, Path]) -> bool:
    """Return True when input_val points to an existing directory without raising on raw content."""
    if isinstance(input_val, str) and ("\n" in input_val or "\r" in input_val or "\x00" in input_val):
        return False
    try:
        return Path(input_val).is_dir()
    except OSError:
        return False


def _read_content_or_path(input_val: Union[str, Path]) -> str:
    """Read file content if Path or existing file path, otherwise return string."""
    if isinstance(input_val, Path):
        return input_val.read_text(encoding="utf-8", errors="replace")
    if isinstance(input_val, str):
        try:
            p = Path(input_val)
            if p.is_file():
                return p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
        return input_val
    return str(input_val)


def _parse_coordinates(fields: Sequence[str]) -> Tuple[Optional[float], Optional[float]]:
    """Attempt to parse latitude and longitude from a sequence of raw tokens."""
    return parse_coordinates_sequence(fields)


def _find_table_file(dir_path: Path, table_name: str) -> Optional[Path]:
    """Find a table file in dir_path case-insensitively."""
    target = table_name.lower()
    try:
        for p in dir_path.iterdir():
            if p.name.lower() == target:
                return p
    except (OSError, NotADirectoryError):
        pass
    return None


def _build_directory_candidate(
    row_data: Dict[str, Any],
    owners: Dict[str, Tuple[str, str, str]],
) -> Tuple[SiteCandidate, Dict[str, str]]:
    """Construct a SiteCandidate and metadata dict from a parsed RA.dat row."""
    struct_type_str = row_data["struct_type_str"]
    site_type = classify_fcc_structure_type(struct_type_str)
    reg_num, sys_id = row_data["reg_num"], row_data["sys_id"]
    owner_name, en_city, en_state = owners.get(reg_num) or (owners.get(sys_id) if sys_id else None) or ("", "", "")
    city = row_data["city"] or en_city
    state = row_data["state"] or en_state
    target_key = row_data["target_key"]
    mast_height_m = row_data["mast_height_m"]
    owner_cat = classify_tower_ownership(owner_name, f"{struct_type_str} {city} {state}")

    notes_parts = [f"FCC ASR: {target_key}"]
    if owner_name:
        notes_parts.append(f"Owner: {owner_name}")
    notes_parts.extend([f"Owner Category: {owner_cat}", f"Structure: {struct_type_str}", f"Height AGL: {mast_height_m:.1f} m"])
    if city or state:
        notes_parts.append(f"Location: {', '.join(filter(None, [city, state]))}")

    candidate = SiteCandidate(
        site_id=row_data["site_id"],
        name=format_asr_site_name(owner_name, city, target_key, struct_label=struct_type_str),
        location=row_data["coord"],
        site_type=site_type,
        mast_height_m=mast_height_m,
        has_grid_power=True,
        solar_exposure_pct=95.0,
        access_difficulty=AccessDifficulty.DRIVE_UP,
        notes=" | ".join(notes_parts),
    )
    meta = {"jurisdiction": state or "", "owner": owner_name or "", "owner_category": owner_cat or "", "source_record_id": str(target_key)}
    return candidate, meta


def parse_fcc_asr_directory(
    dir_path: Union[str, Path],
    bounds: Optional[RegionalBounds] = None,
    return_metadata: bool = False,
) -> Iterator[Any]:
    """Stream and join FCC ASR multi-table bulk database files (CO.dat, EN.dat, RA.dat)."""
    path = Path(dir_path)
    if not path.exists():
        raise FileNotFoundError(f"FCC ASR directory not found: {path}")
    target_dir = path.parent if path.is_file() else path

    co_path = _find_table_file(target_dir, "CO.dat")
    ra_path = _find_table_file(target_dir, "RA.dat")
    en_path = _find_table_file(target_dir, "EN.dat")
    if co_path is None or not co_path.exists():
        raise FileNotFoundError(f"Missing required FCC ASR table CO.dat in {target_dir}")
    if ra_path is None or not ra_path.exists():
        raise FileNotFoundError(f"Missing required FCC ASR table RA.dat in {target_dir}")

    coords = stream_co_coords(co_path)
    owners = stream_en_owners(en_path)
    seen_ids: Set[str] = set()

    with open(ra_path, "r", encoding="utf-8", errors="replace") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            row_data = parse_ra_dat_row(line, coords, seen_ids, bounds)
            if row_data is None:
                continue
            candidate, meta = _build_directory_candidate(row_data, owners)
            yield (candidate, meta) if return_metadata else candidate


def _ingest_bulk_text(
    text: str,
    owners: Dict[str, Dict[str, str]],
    struct_dict: Dict[str, Dict[str, Any]],
    raw_records: List[Dict[str, Any]],
) -> None:
    """Route bulk FCC ASR lines into owners, struct_dict, and raw_records."""
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = [p.strip() for p in s.split("|")]
        rec_type = parts[0].upper() if parts else ""
        if rec_type in ("OWN", "EN"):
            parse_bulk_owner_parts(parts, owners)
        elif rec_type == "RA":
            parse_bulk_ra_parts(parts, struct_dict)
        else:
            rec = parse_bulk_coord_record(parts)
            if rec is not None:
                raw_records.append(rec)


def parse_fcc_asr_bulk(
    ant_path_or_content: Union[str, Path],
    own_path_or_content: Optional[Union[str, Path]] = None,
    bounds: Optional[RegionalBounds] = None,
    return_metadata: bool = False,
) -> Union[List[SiteCandidate], List[Tuple[SiteCandidate, Dict[str, str]]]]:
    """Parse bulk FCC ASR database records and convert them to SiteCandidate objects."""
    if isinstance(ant_path_or_content, (str, Path)) and _is_existing_dir(ant_path_or_content):
        return list(parse_fcc_asr_directory(ant_path_or_content, bounds=bounds, return_metadata=return_metadata))

    owners: Dict[str, Dict[str, str]] = {}
    struct_dict: Dict[str, Dict[str, Any]] = {}
    raw_records: List[Dict[str, Any]] = []

    if own_path_or_content is not None:
        _ingest_bulk_text(_read_content_or_path(own_path_or_content), owners, struct_dict, raw_records)
    _ingest_bulk_text(_read_content_or_path(ant_path_or_content), owners, struct_dict, raw_records)

    for rec in raw_records:
        merge_ra_structure_info(rec, struct_dict)

    seen_ids: Set[str] = set()
    classifiers = (classify_fcc_structure_type, classify_tower_ownership)
    built = [
        item for rec in raw_records
        if (item := build_bulk_candidate(rec, owners, seen_ids, bounds, classifiers)) is not None
    ]
    return built if return_metadata else [item[0] for item in built]
