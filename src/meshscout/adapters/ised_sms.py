"""Canadian Innovation, Science and Economic Development (ISED) SMS Adapter.

Parses Canadian Spectrum Management System (SMS) records (CSV, TSV, or pipe-delimited),
converts geodetic coordinates to WGS84, categorizes structure types and ownership,
and constructs validated SiteCandidate records.
"""

from __future__ import annotations

import csv
import io
import itertools
from pathlib import Path
from typing import Dict, List, Optional, Sequence, TextIO, Tuple, Union

from meshscout.adapters._ised_row_parser import (
    StationGroup as _StationGroup,
    build_ised_candidate,
    merge_station_group,
    parse_ised_row_fields,
    resolve_ised_columns,
)
from meshscout.adapters.fcc_asr_bulk import classify_tower_ownership
from meshscout.core.contracts import (
    RegionalBounds,
    SiteCandidate,
    SiteType,
)


def classify_ised_structure_type(struct_desc: str) -> SiteType:
    """Classify Canadian ISED structure description or code into a SiteType."""
    if not struct_desc:
        return SiteType.COMMUNICATIONS_TOWER

    token = struct_desc.strip().lower()
    if any(k in token for k in ("water", "tank", "réservoir", "reservoir", "château d'eau", "chateau d'eau", "wt", "tk")):
        return SiteType.WATER_TOWER
    if any(k in token for k in ("fire", "lookout", "guet", "garde-feu", "tour de feu")):
        return SiteType.FIRE_LOOKOUT
    if any(k in token for k in ("research", "recherche", "observat", "flux", "meteorolog", "météorolog", "met ")):
        return SiteType.RESEARCH_TOWER
    if any(k in token for k in ("building", "bâtiment", "batiment", "immeuble", "rooftop", "roof", "toit")):
        return SiteType.BUILDING_ROOFTOP
    if any(k in token for k in ("silo", "grain")):
        return SiteType.SILO
    return SiteType.COMMUNICATIONS_TOWER


def _detect_delimiter(lines: Sequence[str]) -> str:
    """Detect CSV, TSV, or pipe delimiter from sample lines."""
    counts = {",": 0, "\t": 0, "|": 0, ";": 0}
    for line in lines[:25]:
        line_s = line.strip()
        if not line_s or line_s.startswith("#"):
            continue
        for delim in counts:
            counts[delim] += line_s.count(delim)
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ","


def _open_input_stream(
    content_or_path: Union[str, Path, TextIO],
) -> Tuple[TextIO, bool]:
    """Return an open text stream and a boolean indicating whether it should be closed."""
    if isinstance(content_or_path, Path):
        return open(content_or_path, "r", encoding="utf-8-sig", errors="replace"), True

    if isinstance(content_or_path, str):
        if "\n" not in content_or_path and "\r" not in content_or_path:
            try:
                p = Path(content_or_path)
                if p.is_file():
                    return open(p, "r", encoding="utf-8-sig", errors="replace"), True
            except OSError:
                pass
        return io.StringIO(content_or_path), True

    if hasattr(content_or_path, "read"):
        if hasattr(content_or_path, "seekable") and content_or_path.seekable():
            try:
                content_or_path.seek(0)
            except (OSError, io.UnsupportedOperation):
                pass
        return content_or_path, False

    return io.StringIO(str(content_or_path)), True


def _read_sample_and_first_row(
    stream: TextIO,
) -> Tuple[Optional[List[str]], Optional[csv.reader]]:  # type: ignore[type-arg]
    """Detect delimiter from sample lines and extract the first non-comment CSV row."""
    sample_lines: List[str] = []
    for _ in range(25):
        line = stream.readline()
        if not line:
            break
        sample_lines.append(line)
    if not sample_lines:
        return None, None

    delim = _detect_delimiter(sample_lines)
    if hasattr(stream, "seekable") and stream.seekable():
        stream.seek(0)
    reader = csv.reader(stream, delimiter=delim)

    for row in reader:
        if not row or not any(cell.strip() for cell in row):
            continue
        if row[0].strip().startswith("#"):
            continue
        cleaned = [c.strip() for c in row]
        if cleaned and cleaned[0]:
            cleaned[0] = cleaned[0].lstrip("\ufeff")
        return cleaned, reader
    return None, None


def parse_ised_sms_records(
    content_or_path: Union[str, Path, TextIO],
    bounds: Optional[RegionalBounds] = None,
    return_metadata: bool = False,
) -> Union[List[SiteCandidate], List[Tuple[SiteCandidate, Dict[str, str]]]]:
    """Parse Canadian ISED SMS records from CSV, TSV, or pipe-delimited stream/text/file."""
    stream, should_close = _open_input_stream(content_or_path)
    try:
        first_row, reader = _read_sample_and_first_row(stream)
        if first_row is None or reader is None:
            return []

        cols, is_header = resolve_ised_columns(first_row)
        data_rows = reader if is_header else itertools.chain([first_row], reader)
        collapsed: Dict[Tuple[str, int, int], _StationGroup] = {}

        for row_idx, row in enumerate(data_rows, start=1):
            parsed = parse_ised_row_fields(row, cols, row_idx, bounds)
            if parsed is not None:
                merge_station_group(collapsed, parsed, classify_ised_structure_type, classify_tower_ownership)

        seen_ids: set[str] = set()
        built = [build_ised_candidate(group, seen_ids) for group in collapsed.values()]
        return built if return_metadata else [item[0] for item in built]
    finally:
        if should_close:
            stream.close()
