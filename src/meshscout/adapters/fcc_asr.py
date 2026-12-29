"""FCC Antenna Structure Registration (ASR) Pipe-Delimited Regional Adapter.

Parses FCC ASR database records (ANT.dat and OWN.dat), converts DMS coordinates
to WGS84 decimal degrees, transforms AGL tower heights to meters, and produces
validated SiteCandidate contracts for regional mesh planning.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Union

from meshscout.adapters._fcc_row_parser import (
    DISMANTLED_STATUS_TOKENS,
    FEET_TO_METERS,
    build_asr_buffer_candidate,
    dms_to_decimal_core,
    extract_dismantled_id_from_parts,
    parse_ant_parts,
    parse_own_parts,
)
from meshscout.adapters.base import (
    BaseRegionalAdapter,
    RateLimitBackoff,
    RegionalAdapterBase,
)
from meshscout.core.contracts import (
    RegionalBounds,
    Result,
    SiteCandidate,
)


def feet_to_meters(feet: Union[float, int, str]) -> float:
    """Convert height or elevation from feet to meters using exact 0.3048 factor."""
    return float(feet) * FEET_TO_METERS


DEFAULT_FCC_ASR_FIXTURE_PATH = (
    Path(__file__).resolve().parent.parent.parent.parent
    / "fixtures"
    / "fcc_asr_vt_sample.dat"
)


def dms_to_decimal(
    dms: Union[str, float, int],
    direction_or_minutes: Optional[Union[str, float, int]] = None,
    seconds: Optional[Union[float, int]] = None,
    direction: Optional[str] = None,
) -> float:
    """Convert Degrees-Minutes-Seconds (DMS) coordinate to decimal degrees (WGS84)."""
    return dms_to_decimal_core(
        dms=dms,
        direction_or_minutes=direction_or_minutes,
        seconds=seconds,
        direction=direction,
    )


def parse_asr_buffer(
    content: str,
    bounds: Optional[RegionalBounds] = None,
) -> List[SiteCandidate]:
    """Parse FCC ASR pipe-delimited records from a string buffer."""
    owners: Dict[str, Dict[str, str]] = {}
    ant_records: List[Dict[str, Any]] = []

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if not parts:
            continue
        rec_type = parts[0].upper()
        if rec_type == "OWN":
            parse_own_parts(parts, owners)
        elif rec_type == "ANT":
            ant = parse_ant_parts(parts)
            if ant is not None:
                ant_records.append(ant)
        elif len(parts) >= 4 and parts[0].isdigit():
            ant_records.append({
                "reg_num": parts[0],
                "file_num": "",
                "lat_dms": parts[1],
                "lon_dms": parts[2],
                "struct_type": "TOWER",
                "height_agl": parts[3],
                "elev_amsl": "0.0",
                "height_amsl": "0.0",
                "city": "",
                "state": "",
                "county": "",
                "status": "CONSTRUCTED",
            })

    candidates: List[SiteCandidate] = []
    for ant in ant_records:
        candidate = build_asr_buffer_candidate(ant, owners, bounds)
        if candidate is not None:
            candidates.append(candidate)
    return candidates


def parse_asr_files(
    ant_path: Union[str, Path],
    own_path: Optional[Union[str, Path]] = None,
    bounds: Optional[RegionalBounds] = None,
) -> List[SiteCandidate]:
    """Parse FCC ASR pipe-delimited files from local paths."""
    ant_file = Path(ant_path)
    if not ant_file.exists():
        raise FileNotFoundError(f"ANT data file not found: {ant_file}")

    content_parts = [ant_file.read_text(encoding="utf-8", errors="replace")]
    if own_path is not None:
        own_file = Path(own_path)
        if own_file.exists():
            content_parts.append(own_file.read_text(encoding="utf-8", errors="replace"))

    return parse_asr_buffer("\n".join(content_parts), bounds=bounds)


def extract_dismantled_site_ids(
    content: Optional[str] = None,
    fixture_path: Optional[Union[str, Path]] = None,
) -> List[str]:
    """Scan FCC ASR records for dismantled, cancelled, or terminated antenna structures."""
    if content is None:
        target = Path(fixture_path) if fixture_path is not None else DEFAULT_FCC_ASR_FIXTURE_PATH
        if not target.exists():
            return []
        content = target.read_text(encoding="utf-8", errors="replace")

    dismantled_ids: List[str] = []
    seen: Set[str] = set()
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        site_id = extract_dismantled_id_from_parts(parts)
        if site_id is not None and site_id not in seen:
            seen.add(site_id)
            dismantled_ids.append(site_id)
    return dismantled_ids


class FCCASRAdapter(RegionalAdapterBase):
    """Regional adapter for Federal Communications Commission (FCC) Antenna Structure Registration (ASR)."""

    DEFAULT_FIXTURE = DEFAULT_FCC_ASR_FIXTURE_PATH

    def __init__(
        self,
        bounds: Optional[RegionalBounds] = None,
        fixture_path: Optional[Union[str, Path]] = None,
        ant_file: Optional[Union[str, Path]] = None,
        own_file: Optional[Union[str, Path]] = None,
        raw_content: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        offline_mode = bool(kwargs.pop("offline_mode", True))
        rate_limiter: Optional[RateLimitBackoff] = kwargs.pop("rate_limiter", None)
        if kwargs:
            raise TypeError(f"Unexpected keyword argument(s): {', '.join(kwargs)}")
        super().__init__(
            name="fcc_asr",
            bounds=bounds,
            rate_limiter=rate_limiter or RateLimitBackoff(),
        )
        self.fixture_path = Path(fixture_path) if fixture_path else None
        self.ant_file = Path(ant_file) if ant_file else None
        self.own_file = Path(own_file) if own_file else None
        self.raw_content = raw_content
        self.offline_mode = offline_mode
        self._cached_sites: Optional[List[SiteCandidate]] = None

    def health_check(self) -> Result[bool]:
        """Verify FCC ASR adapter operating readiness."""
        if self.raw_content is not None:
            return Result[bool].success(True)

        target_file = self.ant_file or self.fixture_path or self.DEFAULT_FIXTURE
        if target_file and target_file.exists():
            return Result[bool].success(True)

        return Result[bool].fail(
            code="FIXTURE_NOT_FOUND",
            message=f"FCC ASR fixture or data file not found at {target_file}",
        )

    def parse_buffer(
        self,
        content: str,
        bounds: Optional[RegionalBounds] = None,
    ) -> Result[List[SiteCandidate]]:
        """Parse raw pipe-delimited buffer into site candidates."""
        effective_bounds = bounds or self.bounds
        try:
            sites = parse_asr_buffer(content, bounds=effective_bounds)
            return Result[List[SiteCandidate]].success(sites)
        except Exception as exc:
            return Result[List[SiteCandidate]].fail(
                code="ASR_PARSE_ERROR",
                message=f"Failed to parse ASR buffer: {exc}",
                details={"error": str(exc)},
            )

    def parse_file(
        self,
        path: Union[str, Path],
        bounds: Optional[RegionalBounds] = None,
    ) -> Result[List[SiteCandidate]]:
        """Parse pipe-delimited file into site candidates."""
        effective_bounds = bounds or self.bounds
        p = Path(path)
        if not p.exists():
            return Result[List[SiteCandidate]].fail(
                code="FILE_NOT_FOUND",
                message=f"File not found: {p}",
            )
        try:
            content = p.read_text(encoding="utf-8", errors="replace")
            return self.parse_buffer(content, bounds=effective_bounds)
        except Exception as exc:
            return Result[List[SiteCandidate]].fail(
                code="ASR_PARSE_ERROR",
                message=f"Failed to read/parse ASR file {p}: {exc}",
                details={"path": str(p), "error": str(exc)},
            )

    def fetch_sites(
        self,
        bounds: Optional[RegionalBounds] = None,
    ) -> Result[List[SiteCandidate]]:
        """Fetch FCC ASR site candidates within regional bounds."""
        effective_bounds = bounds or self.bounds

        if self.raw_content is not None:
            return self.parse_buffer(self.raw_content, bounds=effective_bounds)

        if self.ant_file is not None:
            try:
                sites = parse_asr_files(
                    self.ant_file,
                    own_path=self.own_file,
                    bounds=effective_bounds,
                )
                return Result[List[SiteCandidate]].success(sites)
            except Exception as exc:
                return Result[List[SiteCandidate]].fail(
                    code="ASR_PARSE_ERROR",
                    message=f"Failed to parse ASR files: {exc}",
                    details={"error": str(exc)},
                )

        target_fixture = self.fixture_path or self.DEFAULT_FIXTURE
        if not target_fixture.exists():
            return Result[List[SiteCandidate]].fail(
                code="FIXTURE_NOT_FOUND",
                message=f"FCC ASR fixture not found: {target_fixture}",
            )

        return self.parse_file(target_fixture, bounds=effective_bounds)
