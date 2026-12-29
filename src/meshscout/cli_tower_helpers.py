"""CLI helper functions for tower ingestion, regional packs, staging, and telemetry sync.

Separates pure human-readable summary formatting (Functional Core) from
argument validation, source resolution, database lifecycle, and stdio I/O
(Imperative Shell) at Architectural Layer 3 (zero L4 imports).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Callable, Sequence
import urllib.parse


def format_tower_ingest_summary(ingest_res: dict[str, Any], source_key: str) -> str:
    """Format a human-readable summary table for tower dataset ingestion results."""
    lines = [
        "============================================================",
        f" Ingested {ingest_res['ingested_count']} towers from {source_key}",
        "============================================================",
        " Breakdown by Region:",
    ]
    for reg, cnt in sorted(ingest_res.get("by_region", {}).items()):
        lines.append(f"   - {reg:<12}: {cnt:,} towers")
    tier_stats = ingest_res.get("by_friction_tier", {})
    lines.extend(
        [
            " Breakdown by Friction Tier:",
            f"   - Tier 1 Civic:        {tier_stats.get('tier_1_civic', 0):,} towers",
            f"   - Tier 2 Agricultural: {tier_stats.get('tier_2_agricultural', 0):,} towers",
            f"   - Tier 3 Commercial:   {tier_stats.get('tier_3_commercial', 0):,} towers",
            "============================================================",
        ]
    )
    return "\n".join(lines) + "\n"


def _resolve_tower_source_path(
    args: argparse.Namespace,
    source_key: str,
) -> tuple[int, Path | None]:
    """Resolve local or fetched path for `towers ingest`, returning (exit_code, path)."""
    from meshscout.adapters.source_fetch import fetch_source

    if args.path:
        source_path = Path(args.path)
    elif args.from_source:
        try:
            source_path = fetch_source(source_key)
        except (OSError, ValueError, RuntimeError, LookupError) as exc:
            sys.stderr.write(f"Error fetching source '{source_key}': {exc}\n")
            return 1, None
    else:
        sys.stderr.write("Error: Must specify either --path/--input <PATH> or --from-source.\n")
        return 2, None

    if not source_path.exists():
        sys.stderr.write(f"Error: Source file not found: {source_path}\n")
        return 1, None
    return 0, source_path


def run_towers_subcommand(args: argparse.Namespace) -> int:
    """Execute the `towers` CLI subcommand and return a POSIX exit code."""
    from meshscout.adapters.tower_ingest import ingest_tower_source
    from meshscout.core.tower_registry import UnifiedTowerRegistry

    if args.towers_action != "ingest":
        return 1

    source_key = args.source or getattr(args, "pos_source", None)
    if not source_key:
        sys.stderr.write("Error: Must specify source ('fcc_asr', 'ised_sms', or 'civic').\n")
        return 2

    rc, source_path = _resolve_tower_source_path(args, source_key)
    if rc != 0 or source_path is None:
        return rc

    registry = UnifiedTowerRegistry(db_path=args.db_path)
    try:
        ingest_res = ingest_tower_source(
            registry=registry,
            source=source_key,
            path=source_path,
            region_code=args.region,
        )
        if getattr(args, "output_json", False):
            sys.stdout.write(json.dumps(ingest_res, indent=2) + "\n")
        else:
            sys.stdout.write(format_tower_ingest_summary(ingest_res, source_key))
        return 0
    except (OSError, ValueError, RuntimeError, LookupError) as exc:
        sys.stderr.write(f"Error during tower ingestion: {exc}\n")
        return 1
    finally:
        registry.close()


def build_cli_pack_client(args: Any) -> Any:
    """Construct PackClient for CLI regions/packs commands, permitting explicit loopback manifests."""
    from meshscout.adapters.pack_client import (
        DEFAULT_ALLOWED_HOSTS,
        DEFAULT_MANIFEST_URL,
        PackClient,
    )

    explicit_manifest = getattr(args, "manifest_url", None)
    manifest_url = explicit_manifest or DEFAULT_MANIFEST_URL
    client_allowed = None
    if explicit_manifest:
        parsed_host = (urllib.parse.urlparse(explicit_manifest).hostname or "").lower()
        if parsed_host in {"127.0.0.1", "localhost", "::1"}:
            client_allowed = [*DEFAULT_ALLOWED_HOSTS, parsed_host]
    return PackClient(manifest_url=manifest_url, allowed_hosts=client_allowed)


def _resolve_cli_region_bounds(region: str | None) -> tuple[bool, Any, str]:
    """Resolve optional CLI region filter into (ok, bounds, error_message)."""
    if not region:
        return True, None, ""
    from meshscout.adapters.regions import resolve_regional_bounds

    reg_res = resolve_regional_bounds(region)
    if not reg_res.ok and "_" in region:
        parts = region.split("_", 1)
        reg_res = resolve_regional_bounds(parts[0], parts[1])
    if not reg_res.ok:
        msg = reg_res.error.message if reg_res.error else f"Invalid region '{region}'"
        return False, None, msg
    return True, reg_res.value, ""


def _extract_candidate_owner(
    cand: Any,
    default_owner: str,
    default_category: str,
) -> tuple[str, str]:
    """Derive (owner, owner_category) from SiteCandidate notes and defaults."""
    from meshscout.core.contracts import SiteType

    owner = default_owner
    owner_cat = "agricultural" if cand.site_type == SiteType.SILO else default_category
    if cand.notes:
        for part in cand.notes.split(" | "):
            if part.startswith("Owner: ") or part.startswith("Licensee: "):
                owner = part.split(": ", 1)[1].strip()
            elif part.startswith("Owner Category: "):
                owner_cat = part.split(": ", 1)[1].strip()
    return owner, owner_cat


def _commit_tower_batch(
    registry: Any,
    candidates: Sequence[Any],
    batch_meta: tuple[str, str, str],
    batch_size: int,
    counts: tuple[dict[int, int], dict[str, int]],
) -> int:
    """Commit parsed tower candidates in bounded SQLite batches and tally friction tiers."""
    from meshscout.core.tower_registry import resolve_friction_tier

    source_tag, default_owner, default_category = batch_meta
    tier_counts, source_counts = counts
    eff_batch = max(1, batch_size)
    count = 0
    for idx in range(0, len(candidates), eff_batch):
        chunk = candidates[idx : idx + eff_batch]
        with registry.conn:
            for cand in chunk:
                owner, owner_cat = _extract_candidate_owner(cand, default_owner, default_category)
                tier = resolve_friction_tier(cand.site_type, owner_cat)
                tier_int = int(tier.value if hasattr(tier, "value") else tier)
                registry.upsert_tower(
                    cand,
                    owner=owner,
                    owner_category=owner_cat,
                    source_dataset=source_tag,
                    friction_tier=tier,
                )
                tier_counts[tier_int] += 1
                count += 1
    source_counts[source_tag] = count
    return count


def _ingest_optional_tower_source(
    args: argparse.Namespace,
    registry: Any,
    counts: tuple[dict[int, int], dict[str, int]],
    spec: tuple[str, tuple[str, str, str], str, Callable[[], Sequence[Any] | None]],
) -> int:
    """Ingest a single optional tower source if selected, returning 0 on ok or 1 on error."""
    source_flag, batch_meta, missing_msg, loader = spec
    if args.source not in (source_flag, "all"):
        return 0
    cands = loader()
    if cands is not None:
        _commit_tower_batch(registry, cands, batch_meta, args.batch_size, counts)
        return 0
    if args.source == source_flag:
        sys.stderr.write(f"Error: {missing_msg}\n")
        return 1
    return 0


def _build_tower_source_specs(
    args: argparse.Namespace,
    bounds: Any,
) -> tuple[tuple[str, tuple[str, str, str], str, Callable[[], Sequence[Any] | None]], ...]:
    """Build loader specifications for civic, FCC ASR, and ISED SMS sources."""
    from meshscout.adapters.civic_highsites import (
        DEFAULT_CIVIC_HIGHSITES_CATALOG,
        load_civic_highsites,
    )
    from meshscout.adapters.fcc_asr_bulk import parse_fcc_asr_bulk
    from meshscout.adapters.ised_sms import parse_ised_sms_records

    cat_raw = getattr(args, "civic_catalog", None)
    cat_path = Path(cat_raw) if cat_raw else DEFAULT_CIVIC_HIGHSITES_CATALOG
    return (
        (
            "civic",
            ("civic", "Civic/Public", "civic_public_safety"),
            f"Civic catalog not found at {cat_path}",
            lambda: load_civic_highsites(catalog_path=cat_path, bounds=bounds) if cat_path.exists() else None,
        ),
        (
            "fcc",
            ("fcc_asr", "Commercial Carrier", "commercial_carrier"),
            "--ant-path is required when source is 'fcc'",
            lambda: parse_fcc_asr_bulk(args.ant_path, args.own_path, bounds=bounds) if args.ant_path else None,
        ),
        (
            "ised",
            ("ised_sms", "Canadian Carrier", "commercial_carrier"),
            "--ised-path is required when source is 'ised'",
            lambda: parse_ised_sms_records(args.ised_path, bounds=bounds) if args.ised_path else None,
        ),
    )


def _ingest_requested_tower_sources(
    args: argparse.Namespace,
    registry: Any,
    bounds: Any,
    counts: tuple[dict[int, int], dict[str, int]],
) -> int:
    """Load and commit civic, FCC ASR, and ISED SMS sources selected by CLI flags."""
    for spec in _build_tower_source_specs(args, bounds):
        rc = _ingest_optional_tower_source(args, registry, counts, spec)
        if rc != 0:
            return rc
    return 0


def _write_ingest_towers_output(
    args: argparse.Namespace,
    tier_counts: dict[int, int],
    source_counts: dict[str, int],
) -> None:
    """Write JSON or formatted table summary for `ingest-towers`."""
    total = sum(tier_counts.values())
    if getattr(args, "output_json", False):
        summary = {
            "ok": True,
            "source": args.source,
            "region": args.region,
            "total_ingested": total,
            "by_friction_tier": {
                "tier_1_civic": tier_counts[1],
                "tier_2_agricultural": tier_counts[2],
                "tier_3_commercial": tier_counts[3],
            },
            "by_source": source_counts,
        }
        sys.stdout.write(json.dumps(summary, indent=2) + "\n")
        return

    lines = [
        "============================================================",
        " MeshScout Tower Ingestion Summary",
        "============================================================",
        f" Source:            {args.source}",
        f" Region Filter:     {args.region or 'All / Unbounded'}",
        f" Total Ingested:    {total:,}",
        "------------------------------------------------------------",
        " Ingested by Friction Tier:",
        f"   - Tier 1 Civic:          {tier_counts[1]:,} sites",
        f"   - Tier 2 Ag / Utility:   {tier_counts[2]:,} sites",
        f"   - Tier 3 Commercial:     {tier_counts[3]:,} sites",
        "============================================================",
    ]
    sys.stdout.write("\n".join(lines) + "\n")


def run_ingest_towers_subcommand(args: argparse.Namespace) -> int:
    """Execute the `ingest-towers` CLI subcommand and return a POSIX exit code."""
    from meshscout.core.tower_registry import UnifiedTowerRegistry

    ok, bounds, err_msg = _resolve_cli_region_bounds(args.region)
    if not ok:
        sys.stderr.write(f"Error: {err_msg}\n")
        return 1

    registry = UnifiedTowerRegistry(db_path=args.db_path)
    tier_counts = {1: 0, 2: 0, 3: 0}
    source_counts: dict[str, int] = {}
    try:
        rc = _ingest_requested_tower_sources(args, registry, bounds, (tier_counts, source_counts))
        if rc != 0:
            return rc
        _write_ingest_towers_output(args, tier_counts, source_counts)
        return 0
    finally:
        registry.close()


def _format_stage_summary(val: dict[str, Any]) -> str:
    """Render human-readable report for offline field-kit staging."""
    bounds = val.get("bounds", {})
    mode_str = "DRY RUN (Simulated)" if val.get("dry_run") else "COMPLETED"
    est_mb = val.get("est_bytes", 0) / (1024 * 1024)
    lines = [
        "============================================================",
        f" MeshScout Field Kit Staging: {val.get('state_code')} [{mode_str}]",
        "============================================================",
        f" Buffer:        {val.get('buffer_km', 20.0)} km",
        (
            f" Bounding Box:  {bounds.get('min_lat', 0):.4f}, {bounds.get('min_lon', 0):.4f} to "
            f"{bounds.get('max_lat', 0):.4f}, {bounds.get('max_lon', 0):.4f}"
        ),
        f" Zoom Range:    {val.get('min_zoom', 7)} to {val.get('max_zoom', 12)}",
        f" Total Tiles:   {val.get('total_tiles', 0):,} (~{est_mb:.2f} MB est.)",
    ]
    if val.get("dry_run"):
        lines.append(" Planned Assets:")
        for item in val.get("planned_files", []):
            lines.append(f"   - {item}")
    else:
        lines.extend(
            [
                f" Tiles Written: {val.get('tiles_written', 0):,}",
                f" MBTiles Path:  {val.get('mbtiles_path')}",
                f" Mesh DB:       {val.get('mesh_db_path')}",
                f" DEM Synced:    {val.get('dem_tiles_copied', 0)} tiles",
            ]
        )
    lines.append("============================================================")
    return "\n".join(lines) + "\n"


def run_stage_subcommand(args: argparse.Namespace) -> int:
    """Execute the `stage` CLI subcommand and return a POSIX exit code."""
    from meshscout.core.staging import stage_offline_region

    res = stage_offline_region(
        state_code=args.region,
        output_dir=args.output_dir,
        buffer_km=args.buffer_km,
        min_zoom=args.min_zoom,
        max_zoom=args.max_zoom,
        include_dem=not args.no_dem,
        dry_run=args.dry_run,
    )
    if not res.ok:
        msg = res.error.message if res.error else "Stage failed"
        sys.stderr.write(f"Error: {msg}\n")
        return 1

    val = res.value or {}
    if getattr(args, "output_json", False):
        sys.stdout.write(json.dumps(val, indent=2) + "\n")
    else:
        sys.stdout.write(_format_stage_summary(val))
    return 0


def _write_sync_telemetry_output(
    args: argparse.Namespace,
    sync_res: dict[str, Any],
    counts: dict[str, int],
) -> int:
    """Format JSON or human-readable output for `sync-telemetry` and return exit code."""
    total = sum(counts.values())
    output_json = bool(getattr(args, "output_json", False))
    if not sync_res.get("ok"):
        if output_json:
            err_summary = {
                "ok": False,
                "source": args.source,
                "region": args.region,
                "buffer_km": args.buffer_km,
                "total_cached": total,
                "by_protocol": counts,
                "error": sync_res.get("error"),
            }
            sys.stdout.write(json.dumps(err_summary, indent=2) + "\n")
        else:
            sys.stderr.write(f"Error: Telemetry sync failed: {sync_res.get('error')}\n")
        return 1

    if output_json:
        ok_summary = {
            "ok": True,
            "source": args.source,
            "region": args.region,
            "buffer_km": args.buffer_km,
            "total_cached": total,
            "by_protocol": counts,
            "sync_details": sync_res,
        }
        sys.stdout.write(json.dumps(ok_summary, indent=2) + "\n")
        return 0

    lines = [
        "============================================================",
        " MeshScout Telemetry Cache Sync Summary",
        "============================================================",
        f" Source:            {args.source}",
        f" Region Filter:     {args.region or 'All / Unbounded'}",
        f" Regional Buffer:   {args.buffer_km:.1f} km",
        f" Total Cached:      {total:,} nodes",
        "------------------------------------------------------------",
        " Cached Nodes by Protocol:",
    ]
    if counts:
        for proto, count_val in sorted(counts.items()):
            lines.append(f"   - {proto.capitalize():<18}: {count_val:,} nodes")
    else:
        lines.append("   (No nodes found in specified region/buffer)")
    lines.append("============================================================")
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


def run_sync_telemetry_subcommand(args: argparse.Namespace) -> int:
    """Execute the `sync-telemetry` CLI subcommand and return a POSIX exit code."""
    from meshscout.adapters.mqtt_live import sync_telemetry_from_broker
    from meshscout.adapters.telemetry_cache import UnifiedTelemetryCache

    cache = UnifiedTelemetryCache(db_path=args.db_path)
    try:
        if args.source == "sample":
            count = cache.seed_from_sample_fixture()
            sync_res: dict[str, Any] = {
                "ok": True,
                "count": count,
                "source": "sample",
                "region": args.region,
            }
        else:
            sync_res = sync_telemetry_from_broker(
                state_code=args.region,
                cache=cache,
                db_path=args.db_path,
            )
        counts = cache.count_nodes_by_protocol(state_code=args.region, buffer_km=args.buffer_km)
        return _write_sync_telemetry_output(args, sync_res, counts)
    finally:
        cache.close()


def _regions_list_country(args: argparse.Namespace) -> int:
    """List North American jurisdictions filtered by country code."""
    from meshscout.adapters.regions import list_north_america_regions

    regions_data = list_north_america_regions(country=args.country)
    if getattr(args, "output_json", False):
        sys.stdout.write(json.dumps(regions_data, indent=2) + "\n")
        return 0

    lines = [
        "============================================================",
        f" MeshScout North American Regions ({args.country.upper()})",
        "============================================================",
    ]
    for reg in regions_data:
        code = reg.get("state_code") or reg.get("code")
        lines.append(f"  - {code:<6} | {reg['name']} ({reg['country']})")
    lines.append("============================================================")
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


def _regions_list_available(args: argparse.Namespace, client: Any) -> int:
    """List published regional tower packs from the remote manifest."""
    res = client.list_available_packs()
    if not res.ok:
        err_msg = res.error.message if res.error else "Failed to retrieve available packs"
        sys.stderr.write(f"Error: {err_msg}\n")
        return 1

    packs = res.value or []
    if getattr(args, "output_json", False):
        sys.stdout.write(json.dumps([p.model_dump() for p in packs], indent=2) + "\n")
        return 0

    lines = [
        "============================================================",
        " MeshScout Available Regional Data Packs",
        "============================================================",
    ]
    if not packs:
        lines.append(" No packs found in remote manifest.")
    for p in packs:
        size_kb = p.size_bytes / 1024
        lines.append(
            f"  - {p.pack_id:<15} [v{p.pack_version}] Region: {p.region_code:<6} | "
            f"{p.row_count:,} towers | {size_kb:.1f} KB"
        )
    lines.extend(
        [
            "============================================================",
            " Sources: FCC ASR | ISED TAFL (OGL-Canada-2.0) | © OpenStreetMap contributors (ODbL-1.0)",
            "============================================================",
        ]
    )
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


def _regions_list_installed(args: argparse.Namespace, registry: Any) -> int:
    """List locally installed regional tower data packs."""
    from meshscout.core.packs import list_installed_packs

    installed = list_installed_packs(registry)
    if getattr(args, "output_json", False):
        sys.stdout.write(json.dumps(installed, indent=2) + "\n")
        return 0

    lines = [
        "============================================================",
        " MeshScout Installed Regional Data Packs",
        "============================================================",
    ]
    if not installed:
        lines.append(" No regional packs currently installed.")
    for p in installed:
        lines.append(
            f"  - {p['pack_id']:<15} [v{p['pack_version']}] Region: {p['region_code']:<6} | "
            f"Installed: {p.get('installed_at', 'unknown')}"
        )
    lines.extend(
        [
            "------------------------------------------------------------",
            " Sources: FCC ASR | ISED TAFL (OGL-Canada-2.0) | © OpenStreetMap contributors (ODbL-1.0)",
            "============================================================",
        ]
    )
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


def _handle_regions_list(args: argparse.Namespace, client: Any, registry: Any) -> int:
    """Dispatch `regions list` / `packs list` across country, available, and installed modes."""
    if getattr(args, "country", None):
        return _regions_list_country(args)
    if args.available:
        return _regions_list_available(args, client)
    return _regions_list_installed(args, registry)


def _handle_regions_install(args: argparse.Namespace, client: Any, registry: Any) -> int:
    """Download and install one or more regional tower packs."""
    results = []
    all_ok = True
    for reg in args.regions:
        res = client.install_pack(registry, reg)
        if res.ok and res.value:
            results.append({"region": reg, "ok": True, "pack": res.value.model_dump()})
        else:
            all_ok = False
            msg = res.error.message if res.error else "Install failed"
            results.append({"region": reg, "ok": False, "error": msg})

    if getattr(args, "output_json", False):
        sys.stdout.write(json.dumps({"ok": all_ok, "results": results}, indent=2) + "\n")
    else:
        for r in results:
            if r["ok"]:
                p = r["pack"]
                sys.stdout.write(
                    f"Successfully installed pack '{p['pack_id']}' "
                    f"({p['row_count']} towers registered, v{p['pack_version']})\n"
                )
            else:
                sys.stderr.write(f"Failed to install pack '{r['region']}': {r['error']}\n")
    return 0 if all_ok else 1


def _handle_regions_update(args: argparse.Namespace, client: Any, registry: Any) -> int:
    """Update all installed regional tower packs to their latest versions."""
    up_res = client.update_installed_packs(registry)
    if getattr(args, "output_json", False):
        sys.stdout.write(json.dumps(up_res, indent=2) + "\n")
        return 0 if up_res.get("ok", False) else 1

    lines = [
        "============================================================",
        " MeshScout Regional Packs Update Summary",
        "============================================================",
        f" Updated:    {len(up_res.get('updated', []))}",
    ]
    for item in up_res.get("updated", []):
        lines.append(f"   - {item['pack_id']}: v{item.get('old_version')} -> v{item.get('new_version')}")
    lines.append(f" Up to date: {len(up_res.get('up_to_date', []))}")
    for item in up_res.get("up_to_date", []):
        lines.append(f"   - {item['pack_id']} (v{item.get('version')})")
    if up_res.get("failed"):
        lines.append(f" Failed:     {len(up_res['failed'])}")
        for item in up_res["failed"]:
            lines.append(f"   - {item['pack_id']}: {item.get('error')}")
    lines.append("============================================================")
    sys.stdout.write("\n".join(lines) + "\n")
    return 0 if up_res.get("ok", False) else 1


def _handle_regions_remove(args: argparse.Namespace, _client: Any, registry: Any) -> int:
    """Remove one or more installed regional tower packs."""
    from meshscout.core.packs import list_installed_packs, uninstall_region_pack

    installed = list_installed_packs(registry)
    installed_ids = {p["pack_id"]: p for p in installed}
    raw_regions = getattr(args, "regions", None) or [getattr(args, "region", "")]
    total_removed = 0
    results = []
    for r_item in raw_regions:
        target_pack_id = r_item
        prefixed = f"towers-{target_pack_id.lower()}"
        if target_pack_id not in installed_ids and prefixed in installed_ids:
            target_pack_id = prefixed
        removed = uninstall_region_pack(registry, target_pack_id)
        total_removed += removed
        results.append({"pack_id": target_pack_id, "removed_towers": removed})

    if getattr(args, "output_json", False):
        payload = {"ok": True, "results": results, "total_removed_towers": total_removed}
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    else:
        for res in results:
            sys.stdout.write(
                f"Uninstalled pack '{res['pack_id']}': removed {res['removed_towers']} unreferenced tower(s).\n"
            )
    return 0


_REGIONS_ACTION_HANDLERS: dict[str, Callable[[argparse.Namespace, Any, Any], int]] = {
    "list": _handle_regions_list,
    "install": _handle_regions_install,
    "update": _handle_regions_update,
    "remove": _handle_regions_remove,
}


def run_regions_subcommand(args: argparse.Namespace) -> int:
    """Execute `regions` or non-build `packs` lifecycle commands via table dispatch."""
    from meshscout.core.tower_registry import UnifiedTowerRegistry

    action = str(getattr(args, "regions_action", None) or getattr(args, "packs_action", None) or "")
    handler = _REGIONS_ACTION_HANDLERS.get(action)
    if handler is None:
        return 1

    client = build_cli_pack_client(args)
    registry = UnifiedTowerRegistry(db_path=args.db_path)
    try:
        return handler(args, client, registry)
    finally:
        registry.close()


def run_packs_build_subcommand(args: argparse.Namespace) -> int:
    """Execute `packs build` and emit JSON or human-readable pack archive summary."""
    from meshscout.adapters.pack_builder import build_region_packs

    regions = ["ALL"] if getattr(args, "all", False) else (args.regions if args.regions else ["VT"])
    try:
        manifest = build_region_packs(
            regions=regions,
            out_dir=args.out_dir,
            offline_fixtures=bool(args.offline_fixtures),
            base_url=args.base_url,
        )
    except (OSError, ValueError, RuntimeError, LookupError) as exc:
        sys.stderr.write(f"Error building regional packs: {exc}\n")
        return 1

    if getattr(args, "output_json", False):
        sys.stdout.write(manifest.to_json(indent=2) + "\n")
        return 0

    lines = [
        "============================================================",
        f" Successfully built {len(manifest.packs)} regional data pack(s)",
        "============================================================",
        f" Destination: {args.out_dir}",
    ]
    for p_id, p in manifest.packs.items():
        size_kb = p.size_bytes / 1024
        lines.append(
            f"   - {p_id:<15} Region: {p.region_code:<6} | {p.row_count:,} towers | "
            f"{size_kb:.1f} KB | SHA-256: {p.sha256[:10]}..."
        )
    lines.extend(
        [
            f" Manifest: {Path(args.out_dir) / 'manifest.json'}",
            "============================================================",
        ]
    )
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


def run_packs_subcommand(args: argparse.Namespace) -> int:
    """Route `packs` CLI subcommand between `build` and shared regional lifecycle handlers."""
    if getattr(args, "packs_action", None) == "build":
        return run_packs_build_subcommand(args)
    return run_regions_subcommand(args)


__all__ = [
    "build_cli_pack_client",
    "format_tower_ingest_summary",
    "run_ingest_towers_subcommand",
    "run_packs_build_subcommand",
    "run_packs_subcommand",
    "run_regions_subcommand",
    "run_stage_subcommand",
    "run_sync_telemetry_subcommand",
    "run_towers_subcommand",
]
