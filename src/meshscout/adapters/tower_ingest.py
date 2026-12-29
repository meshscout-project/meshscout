"""National and Multi-Source Tower Ingest Pipeline for MeshScout.

Coordinates extraction, jurisdiction normalization, geographic boundary resolution,
friction tier classification, and bulk database upsert across FCC ASR bulk,
Canadian ISED SMS, and OpenStreetMap/Civic infrastructure catalogs.
"""

from __future__ import annotations

import logging
from pathlib import Path
import tempfile
from typing import Any, Dict, List, Optional, Tuple, Union
import zipfile

from meshscout.adapters.civic_highsites import (
    harvest_civic_features_from_geojson,
    load_civic_highsites,
)
from meshscout.adapters.fcc_asr_bulk import (
    parse_fcc_asr_bulk,
    parse_fcc_asr_directory,
)
from meshscout.adapters.ised_sms import parse_ised_sms_records
from meshscout.adapters.regions import (
    detect_region_code,
    normalize_jurisdiction,
)
from meshscout.core.contracts import SiteCandidate, SiteType
from meshscout.core.tower_registry import (
    UnifiedTowerRegistry,
    resolve_friction_tier,
)

logger = logging.getLogger(__name__)


class FrictionTierCounts(dict):
    """Dictionary supporting friction tier lookup by string name or integer tier."""

    def __getitem__(self, key: Any) -> int:
        if key in (1, "1", "TIER_1_CIVIC"):
            return super().get("tier_1_civic", 0)
        if key in (2, "2", "TIER_2_AGRICULTURAL"):
            return super().get("tier_2_agricultural", 0)
        if key in (3, "3", "TIER_3_COMMERCIAL"):
            return super().get("tier_3_commercial", 0)
        return super().__getitem__(key)

    def get(self, key: Any, default: Any = 0) -> Any:
        try:
            return self[key]
        except KeyError:
            return default


def _dir_has_table(dir_path: Path, table_name: str) -> bool:
    """Check case-insensitively whether a directory contains a specific table file."""
    try:
        t_low = table_name.lower()
        return any(p.name.lower() == t_low for p in dir_path.iterdir())
    except (OSError, NotADirectoryError):
        return False


def _resolve_canonical_source(source: str) -> Tuple[str, str]:
    """Map source alias to `(canonical_source, default_country)` or raise `ValueError`."""
    clean_src = source.strip().lower()
    if clean_src in ("fcc_asr", "fcc"):
        return ("fcc_asr", "US")
    if clean_src in ("ised_sms", "ised"):
        return ("ised_sms", "CA")
    if clean_src in ("civic", "civic_osm", "osm"):
        return ("civic", "US")
    raise ValueError(
        f"Unsupported tower source '{source}'. Supported sources: ('fcc_asr', 'ised_sms', 'civic')"
    )


def _prepare_source_path(
    file_path: Path,
    canonical_source: str,
) -> Tuple[Path, Optional[tempfile.TemporaryDirectory]]:
    """Extract zip archives safely when needed and return `(resolved_path, temp_dir_obj)`."""
    if not (file_path.is_file() and file_path.suffix.lower() == ".zip"):
        return (file_path, None)

    from meshscout.adapters._pack_types import _safe_extract_zip

    temp_dir_obj = tempfile.TemporaryDirectory()
    extract_dir = Path(temp_dir_obj.name)
    with zipfile.ZipFile(file_path, "r") as zf:
        _safe_extract_zip(zf, extract_dir)
    resolved = extract_dir
    if canonical_source == "ised_sms":
        csv_files = [p for p in extract_dir.rglob("*") if p.suffix.lower() == ".csv"]
        if csv_files:
            resolved = csv_files[0]
    elif canonical_source == "fcc_asr":
        ra_files = [p for p in extract_dir.rglob("*") if p.name.lower() == "ra.dat"]
        if ra_files:
            resolved = ra_files[0].parent
    return (resolved, temp_dir_obj)


def _parse_civic_records(file_path: Path) -> List[Tuple[SiteCandidate, Dict[str, str]]]:
    """Parse civic GeoJSON or catalog JSON into `(SiteCandidate, metadata)` tuples."""
    if file_path.suffix.lower() == ".geojson" or "geojson" in file_path.name.lower():
        civic_candidates = harvest_civic_features_from_geojson(
            file_path, site_type=SiteType.COMMUNICATIONS_TOWER
        )
    else:
        civic_candidates = load_civic_highsites(catalog_path=file_path)

    records: List[Tuple[SiteCandidate, Dict[str, str]]] = []
    for cand in civic_candidates:
        parts = cand.site_id.split("-")
        jurisdiction = parts[1] if len(parts) >= 2 and len(parts[1]) in (2, 5) else ""
        owner = "Civic/Public"
        owner_cat = "coop_utility_ag" if cand.site_type == SiteType.SILO else "civic_public_safety"

        if cand.notes:
            for part in cand.notes.split(" | "):
                if part.startswith("Owner: ") or part.startswith("Licensee: "):
                    owner = part.split(": ", 1)[1].strip()
                elif part.startswith("Owner Category: "):
                    owner_cat = part.split(": ", 1)[1].strip()

        records.append(
            (
                cand,
                {
                    "jurisdiction": jurisdiction,
                    "owner": owner,
                    "owner_category": owner_cat,
                    "source_record_id": cand.site_id,
                },
            )
        )
    return records


def _parse_source_records(
    file_path: Path,
    canonical_source: str,
) -> List[Tuple[SiteCandidate, Dict[str, str]]]:
    """Dispatch raw dataset parsing to the appropriate source adapter."""
    if canonical_source == "fcc_asr":
        if file_path.is_dir():
            return list(parse_fcc_asr_directory(file_path, return_metadata=True))
        if file_path.is_file() and (
            _dir_has_table(file_path.parent, "RA.dat") and _dir_has_table(file_path.parent, "CO.dat")
        ):
            return list(parse_fcc_asr_directory(file_path.parent, return_metadata=True))
        return parse_fcc_asr_bulk(file_path, return_metadata=True)  # type: ignore[return-value]
    if canonical_source == "ised_sms":
        return parse_ised_sms_records(file_path, return_metadata=True)  # type: ignore[return-value]
    return _parse_civic_records(file_path)


def _resolve_record_region(
    site: SiteCandidate,
    raw_jur: str,
    default_country: str,
    canonical_source: str,
    target_region: Optional[str],
) -> Optional[str]:
    """Resolve canonical region code from jurisdiction string, coordinates, or target filter."""
    resolved_reg: Optional[str] = None
    if raw_jur:
        resolved_reg = normalize_jurisdiction(default_country, raw_jur)
        if resolved_reg is None and canonical_source == "civic":
            resolved_reg = normalize_jurisdiction("CA", raw_jur)
    if resolved_reg is None:
        resolved_reg = detect_region_code(site.location)
    if resolved_reg is None and target_region is not None:
        resolved_reg = target_region
    return resolved_reg


def _prepare_upsert_batch(
    records: List[Tuple[SiteCandidate, Dict[str, str]]],
    default_country: str,
    canonical_source: str,
    target_region: Optional[str],
) -> Dict[str, Any]:
    """Normalize regions, filter by `target_region`, and classify friction tiers."""
    sites_to_upsert: List[SiteCandidate] = []
    owner_categories: List[str] = []
    resolved_region_codes: List[str] = []
    source_record_ids: List[str] = []
    owners: List[str] = []
    by_region: Dict[str, int] = {}
    tier_counts: Dict[int, int] = {1: 0, 2: 0, 3: 0}

    for site, meta in records:
        resolved_reg = _resolve_record_region(
            site, meta.get("jurisdiction", ""), default_country, canonical_source, target_region
        )
        if target_region is not None and resolved_reg != target_region:
            continue

        owner_cat = meta.get("owner_category", "")
        tier = resolve_friction_tier(site.site_type, owner_cat)
        tier_int = int(tier.value if hasattr(tier, "value") else tier)

        sites_to_upsert.append(site)
        owner_categories.append(owner_cat)
        owners.append(meta.get("owner", ""))
        resolved_region_codes.append(resolved_reg or "")
        source_record_ids.append(meta.get("source_record_id", ""))

        reg_key = resolved_reg or "UNKNOWN"
        by_region[reg_key] = by_region.get(reg_key, 0) + 1
        tier_counts[tier_int] = tier_counts.get(tier_int, 0) + 1

    return {
        "sites": sites_to_upsert,
        "owner_categories": owner_categories,
        "owners": owners,
        "region_codes": resolved_region_codes,
        "source_record_ids": source_record_ids,
        "by_region": by_region,
        "tier_counts": tier_counts,
    }


def _build_ingest_summary(
    source: str,
    total_ingested: int,
    batch: Dict[str, Any],
) -> Dict[str, Any]:
    """Assemble the final ingestion summary payload with `FrictionTierCounts`."""
    tc = batch["tier_counts"]
    by_friction_tier = FrictionTierCounts(
        {
            "tier_1_civic": tc.get(1, 0),
            "tier_2_agricultural": tc.get(2, 0),
            "tier_3_commercial": tc.get(3, 0),
            1: tc.get(1, 0),
            2: tc.get(2, 0),
            3: tc.get(3, 0),
        }
    )
    return {
        "ok": True,
        "source": source,
        "ingested_count": total_ingested,
        "by_region": batch["by_region"],
        "by_friction_tier": by_friction_tier,
    }


def ingest_tower_source(
    registry: UnifiedTowerRegistry,
    source: str,
    path: Union[str, Path],
    region_code: Optional[str] = None,
    pack_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Ingest, normalize, and register tower sites from a supported source dataset."""
    canonical_source, default_country = _resolve_canonical_source(source)
    raw_path = Path(path)
    if not raw_path.exists():
        raise FileNotFoundError(f"Tower source dataset not found: {raw_path}")

    temp_dir_obj: Optional[tempfile.TemporaryDirectory] = None
    try:
        file_path, temp_dir_obj = _prepare_source_path(raw_path, canonical_source)
        records = _parse_source_records(file_path, canonical_source)
        target_region = (
            normalize_jurisdiction("US", region_code)
            or normalize_jurisdiction("CA", region_code)
            or region_code.strip().upper()
            if region_code
            else None
        )
        batch = _prepare_upsert_batch(records, default_country, canonical_source, target_region)
        total_ingested = registry.bulk_upsert_towers(
            sites=batch["sites"],
            source_dataset=canonical_source,
            owner_categories=batch["owner_categories"],
            region_codes=batch["region_codes"],
            source_record_ids=batch["source_record_ids"],
            owners=batch["owners"],
            pack_id=pack_id,
        )
        return _build_ingest_summary(source, total_ingested, batch)
    finally:
        if temp_dir_obj is not None:
            temp_dir_obj.cleanup()
