"""MeshScout Command-Line Interface (CLI) entrypoint.

Provides table-driven subcommands for offline-first regional repeater scouting (`scout`),
point-to-point link budget evaluation (`link`), client reachability (`reach`), site
feasibility inspection (`feasibility`), MCP server hosting (`mcp`), web workbench (`serve`),
field-kit staging (`stage`), tower/pack ingestion (`towers`, `ingest-towers`, `regions`,
`packs`), telemetry sync (`sync-telemetry`), resilience (`resilience`), channel slot
(`slot`), and two-tier RF fabric planning (`fabric`).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any, Callable, Optional, Sequence, Tuple
import uuid

from meshscout import commands
from meshscout.cli_tower_helpers import (
    build_cli_pack_client,
    run_ingest_towers_subcommand,
    run_packs_subcommand,
    run_regions_subcommand,
    run_stage_subcommand,
    run_sync_telemetry_subcommand,
    run_towers_subcommand,
)
from meshscout.commands import (
    compute_channel_slot,
    evaluate_backbone_resilience,
    evaluate_link_budget,
    inspect_site_feasibility,
    scout_repeater_sites,
)
from meshscout.core.presets import CLIENT_ENVIRONMENT_PROFILES
from meshscout.core.registry import LivingMeshRegistry
from meshscout.mcp_server import MeshScoutMCPServer, create_fastmcp_app
from meshscout.mcp_tool_helpers import evaluate_registry_client_reach

_build_cli_pack_client = build_cli_pack_client


def _parse_coord_triplet(raw: str) -> Tuple[float, float, float]:
    """Parse 'LAT,LON,ELEV' or 'LAT,LON' into (lat, lon, elev_m)."""
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if len(parts) == 2:
        return (float(parts[0]), float(parts[1]), 100.0)
    if len(parts) == 3:
        return (float(parts[0]), float(parts[1]), float(parts[2]))
    raise ValueError(
        f"Expected coordinate format 'LAT,LON,ELEV' (e.g. '44.5437,-72.8143,1339.0'), got '{raw}'"
    )


def _load_starlette_types() -> Tuple[Any, Any, Any, Any]:
    """Import Starlette or FastAPI ASGI primitives for the fallback SSE app."""
    try:
        from starlette.applications import Starlette
        from starlette.responses import Response, StreamingResponse
        from starlette.routing import Route

        return Starlette, Response, StreamingResponse, Route
    except ImportError:
        try:
            from fastapi import FastAPI as Starlette  # type: ignore[import-not-found,no-redef]
            from fastapi.responses import Response, StreamingResponse  # type: ignore[import-not-found,no-redef]
            from starlette.routing import Route  # type: ignore[import-not-found,no-redef]

            return Starlette, Response, StreamingResponse, Route
        except ImportError as exc:
            raise ImportError(
                "Fallback SSE server requires 'starlette' or 'fastapi' and 'uvicorn' installed."
            ) from exc


def _check_sse_auth_and_origin(
    request: Any,
    response_cls: Any,
    effective_origins: Optional[set[str]],
    effective_token: Optional[str],
) -> Any:
    """Validate optional Origin allowlist and Bearer/query auth token on SSE requests."""
    if effective_origins:
        origin = request.headers.get("origin")
        if origin and origin not in effective_origins:
            return response_cls(status_code=403, content="Forbidden: Origin not allowed")
    if effective_token:
        auth_header = request.headers.get("authorization", "")
        token = None
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
        elif "token" in request.query_params:
            token = request.query_params["token"].strip()
        if not token or token != effective_token:
            return response_cls(status_code=401, content="Unauthorized: Invalid authentication token")
    return None


async def _iter_sse_events(
    session_id: str,
    queue: asyncio.Queue[Optional[str]],
    sessions: dict[str, asyncio.Queue[Optional[str]]],
) -> Any:
    """Yield initial endpoint announcement followed by queued JSON-RPC SSE events."""
    yield f"event: endpoint\r\ndata: /messages?session_id={session_id}\r\n\r\n"
    try:
        while True:
            msg = await queue.get()
            if msg is None:
                break
            yield f"event: message\r\ndata: {msg}\r\n\r\n"
    except (asyncio.CancelledError, GeneratorExit):
        return
    finally:
        sessions.pop(session_id, None)


def _build_sse_endpoint(
    sessions: dict[str, asyncio.Queue[Optional[str]]],
    auth_guard: Callable[[Any], Any],
    streaming_cls: Any,
) -> Callable[[Any], Any]:
    """Create the GET `/sse` endpoint coroutine for fallback SSE transport."""
    sse_headers = {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }

    async def handle_sse(request: Any) -> Any:
        auth_err = auth_guard(request)
        if auth_err is not None:
            return auth_err
        session_id = str(uuid.uuid4())
        queue: asyncio.Queue[Optional[str]] = asyncio.Queue()
        sessions[session_id] = queue
        return streaming_cls(
            _iter_sse_events(session_id, queue, sessions),
            media_type="text/event-stream",
            headers=sse_headers,
        )

    return handle_sse


def _build_messages_endpoint(
    srv: MeshScoutMCPServer,
    sessions: dict[str, asyncio.Queue[Optional[str]]],
    auth_guard: Callable[[Any], Any],
    response_cls: Any,
) -> Callable[[Any], Any]:
    """Create the POST `/messages` endpoint coroutine for fallback SSE transport."""

    async def handle_messages(request: Any) -> Any:
        auth_err = auth_guard(request)
        if auth_err is not None:
            return auth_err

        session_id = request.query_params.get("session_id")
        try:
            body = await request.json()
        except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
            return response_cls(status_code=400, content="Invalid JSON payload")

        result = srv.handle_request(body)
        if result is not None:
            raw_resp = json.dumps(result)
            if session_id and session_id in sessions:
                await sessions[session_id].put(raw_resp)
                return response_cls(status_code=202, content="Accepted")
            return response_cls(
                status_code=200,
                content=raw_resp,
                media_type="application/json",
            )
        return response_cls(status_code=202, content="Accepted")

    return handle_messages


def create_fallback_sse_app(
    server: Optional[MeshScoutMCPServer] = None,
    allowed_origins: Optional[Sequence[str]] = None,
    auth_token: Optional[str] = None,
) -> Any:
    """Create a fallback Starlette/FastAPI ASGI application providing SSE and messages endpoints."""
    starlette_cls, response_cls, streaming_cls, route_cls = _load_starlette_types()
    srv = server or MeshScoutMCPServer()
    sessions: dict[str, asyncio.Queue[Optional[str]]] = {}
    effective_token = auth_token or os.environ.get("MESHSCOUT_AUTH_TOKEN")
    effective_origins = set(allowed_origins) if allowed_origins else None

    def auth_guard(request: Any) -> Any:
        return _check_sse_auth_and_origin(request, response_cls, effective_origins, effective_token)

    routes = [
        route_cls("/sse", endpoint=_build_sse_endpoint(sessions, auth_guard, streaming_cls), methods=["GET"]),
        route_cls(
            "/messages",
            endpoint=_build_messages_endpoint(srv, sessions, auth_guard, response_cls),
            methods=["POST"],
        ),
    ]
    return starlette_cls(routes=routes)


def _add_scout_parser(subparsers: Any) -> None:
    """Register the `scout` subcommand parser."""
    p = subparsers.add_parser(
        "scout",
        help="Scout and optimize regional repeater sites using minimum set-cover.",
    )
    p.add_argument("--region", default="vt_chittenden", help="Target region identifier (default: vt_chittenden)")
    p.add_argument("--min-coverage", type=float, default=0.90, help="Target weighted coverage fraction in (0.0, 1.0] (default: 0.90)")
    p.add_argument("--max-repeaters", type=int, default=5, help="Maximum number of repeaters to select (default: 5)")
    p.add_argument("--delay", type=float, default=None, help="Fixed egress jitter delay in seconds (sets both min-delay and max-delay)")
    p.add_argument("--min-delay", type=float, default=0.5, help="Minimum egress jitter delay in seconds for online API requests (default: 0.5)")
    p.add_argument("--max-delay", type=float, default=1.5, help="Maximum egress jitter delay in seconds for online API requests (default: 1.5)")
    p.add_argument("--no-delay", action="store_true", help="Disable rate-limiting delay for offline/cached local execution (ADR-024)")
    p.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output")


def _add_link_parser(subparsers: Any) -> None:
    """Register the `link` subcommand parser."""
    p = subparsers.add_parser(
        "link",
        help="Evaluate point-to-point Fresnel clearance and ITM link budget.",
    )
    p.add_argument("--source", required=True, help="Source coordinate as 'LAT,LON,ELEV_M' (e.g. '44.5437,-72.8143,1339.0')")
    p.add_argument("--target", required=True, help="Target coordinate as 'LAT,LON,ELEV_M' (e.g. '44.4900,-73.1100,105.0')")
    p.add_argument("--freq", type=float, default=915.0, help="Carrier frequency in MHz (default: 915.0)")
    p.add_argument("--tx-power", type=float, default=20.0, help="Transmit power in dBm (default: 20.0)")
    p.add_argument("--mode", choices=["client", "backhaul"], default=None, help="Dual-mode evaluation ('client' applies client clutter; 'backhaul' enforces 0.0 dB clutter)")
    p.add_argument("--source-preset", default=None, help="Hardware preset ID for source transceiver (default: STATION_G2_BACKBONE in dual-mode)")
    p.add_argument("--target-preset", default=None, help="Hardware preset ID for target transceiver (default: SENSECAP_T1000E in client mode, RAK4631_SOLAR in backhaul mode)")
    p.add_argument("--client-env", type=str.upper, choices=list(CLIENT_ENVIRONMENT_PROFILES.keys()), default=None, help="Client operating environment clutter profile (ignored with 0.0 dB clutter in backhaul mode)")
    p.add_argument("--protocol", default="MESHTASTIC_LONGFAST", help="Protocol modulation profile ID (default: MESHTASTIC_LONGFAST)")
    p.add_argument("--season", default="SUMMER_FOLIAGE", help="Seasonal foliage attenuation profile ID (default: SUMMER_FOLIAGE)")
    p.add_argument("--source-noise-db", type=float, default=0.0, help="Local RF noise floor degradation penalty at source site in dB (default: 0.0)")
    p.add_argument("--target-noise-db", type=float, default=0.0, help="Local RF noise floor degradation penalty at target site in dB (default: 0.0)")
    p.add_argument("--no-delay", action="store_true", help="Run in instant offline mode without egress delay")
    p.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output")


def _add_reach_parser(subparsers: Any) -> None:
    """Register the `reach` subcommand parser."""
    p = subparsers.add_parser(
        "reach",
        help="Evaluate 360-degree client uplink and downlink reachability to regional towers.",
    )
    p.add_argument("--lat", type=float, default=None, help="Client or home node latitude in decimal degrees")
    p.add_argument("--lon", type=float, default=None, help="Client or home node longitude in decimal degrees")
    p.add_argument("--elev-m", type=float, default=None, help="Optional ground elevation in meters above sea level")
    p.add_argument("--agl-m", type=float, default=None, help="Optional antenna height above ground in meters")
    p.add_argument("--client-preset", default="SENSECAP_T1000E", help="Client hardware preset ID (default: SENSECAP_T1000E)")
    p.add_argument("--client-env", type=str.upper, choices=list(CLIENT_ENVIRONMENT_PROFILES.keys()), default="OUTDOOR_CLEAR", help="Client operating environment clutter profile (default: OUTDOOR_CLEAR)")
    p.add_argument("--protocol", default="MESHTASTIC_LONGFAST", help="Protocol modulation profile ID (default: MESHTASTIC_LONGFAST)")
    p.add_argument("--season", default="SUMMER_FOLIAGE", help="Seasonal foliage attenuation profile ID (default: SUMMER_FOLIAGE)")
    p.add_argument("--db-path", default=None, help="Optional path to SQLite mesh_state.db")
    p.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output")


def _add_feasibility_parser(subparsers: Any) -> None:
    """Register the `feasibility` subcommand parser."""
    p = subparsers.add_parser(
        "feasibility",
        help="Inspect a candidate site's co-location desense risk and civic viability.",
    )
    p.add_argument("--site-id", required=True, help="Candidate site ID (e.g. VT-PEAK-01 or VT-VCGI-WT-001)")
    p.add_argument("--emitter-watts", type=float, default=0.0, help="Co-located 850-900 MHz transmitter ERP in Watts (default: 0.0)")
    p.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output")


def _add_mcp_and_serve_parsers(subparsers: Any) -> None:
    """Register the `mcp` and `serve` daemon subcommand parsers."""
    p_mcp = subparsers.add_parser("mcp", help="Start the MeshScout Model Context Protocol (MCP) server.")
    p_mcp.add_argument("--transport", choices=["stdio", "sse"], default="stdio", help="MCP transport protocol ('stdio' or 'sse', default: 'stdio')")
    p_mcp.add_argument("--host", default="127.0.0.1", help="Bind host address for SSE transport (default: 127.0.0.1)")
    p_mcp.add_argument("--port", type=int, default=8000, help="Bind TCP port for SSE transport (default: 8000)")
    p_mcp.add_argument("--stdio", action="store_true", default=False, help="Run MCP server over standard input/output (alias for --transport stdio)")

    p_serve = subparsers.add_parser("serve", help="Launch the interactive MeshScout Web Workbench (FastAPI + Uvicorn).")
    p_serve.add_argument("--host", default="127.0.0.1", help="Bind host address (default: 127.0.0.1, use 0.0.0.0 for Docker/LAN)")
    p_serve.add_argument("--port", type=int, default=8080, help="Bind TCP port (default: 8080)")
    p_serve.add_argument("--db-path", default=None, help="Optional path to SQLite mesh_state.db (default: ~/.meshscout/mesh_state.db)")


def _add_stage_parser(subparsers: Any) -> None:
    """Register the `stage` offline field-kit subcommand parser."""
    p = subparsers.add_parser(
        "stage",
        help="Stage offline regional field kit containing MBTiles basemap, DEM rasters, and living mesh database.",
    )
    p.add_argument("--region", default="VT", help="Target state or regional identifier (default: VT)")
    p.add_argument("--buffer-km", type=float, default=20.0, help="Geographic boundary expansion buffer in kilometers (default: 20.0)")
    p.add_argument("--output-dir", default="./MeshScout-Field-Kit", help="Destination directory for staged field kit assets (default: ./MeshScout-Field-Kit)")
    p.add_argument("--min-zoom", type=int, default=7, help="Minimum offline tile zoom level (default: 7)")
    p.add_argument("--max-zoom", type=int, default=12, help="Maximum offline tile zoom level (default: 12)")
    p.add_argument("--no-dem", action="store_true", help="Exclude digital elevation model (DEM) rasters from field kit")
    p.add_argument("--dry-run", action="store_true", help="Calculate tile counts and bounding box without downloading or writing files to disk")
    p.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output")


def _add_ingest_and_sync_parsers(subparsers: Any) -> None:
    """Register `ingest-towers` and `sync-telemetry` subcommand parsers."""
    p_ing = subparsers.add_parser(
        "ingest-towers",
        help="Ingest and index civic, FCC ASR, and Canadian ISED tower infrastructure into UnifiedTowerRegistry.",
    )
    p_ing.add_argument("--source", choices=["civic", "fcc", "ised", "all"], default="all", help="Tower infrastructure data source ('civic', 'fcc', 'ised', or 'all', default: 'all')")
    p_ing.add_argument("--region", default=None, help="Optional regional bounding filter (e.g. 'VT', 'NH', 'NY', 'CA_QC', 'ME', or 'vt_chittenden')")
    p_ing.add_argument("--ant-path", default=None, help="Optional path to FCC ANT/CO file")
    p_ing.add_argument("--own-path", default=None, help="Optional path to FCC OWN/EN file")
    p_ing.add_argument("--ised-path", default=None, help="Optional path to Canadian ISED SMS file")
    p_ing.add_argument("--civic-catalog", default=None, help="Optional path to civic high-sites catalog JSON (defaults to fixtures/civic_highsites_catalog.json)")
    p_ing.add_argument("--db-path", default=None, help="Optional path to SQLite towers DB (defaults to ~/.meshscout/towers.db)")
    p_ing.add_argument("--batch-size", type=int, default=1000, help="Batch commit size for database insertions (default: 1000)")
    p_ing.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output")

    p_sync = subparsers.add_parser("sync-telemetry", help="Sync live Meshtastic and MeshCore telemetry into regional offline cache.")
    p_sync.add_argument("--region", default="VT", help="Target region or state code (default: VT)")
    p_sync.add_argument("--buffer-km", type=float, default=20.0, help="Regional cross-border buffer radius in kilometers (default: 20.0)")
    p_sync.add_argument("--db-path", default=None, help="Optional SQLite DB path (defaults to ~/.meshscout/telemetry_cache.db)")
    p_sync.add_argument("--source", choices=["sample", "broker"], default="sample", help="Telemetry data source ('sample' or 'broker', default: 'sample')")
    p_sync.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output")


def _configure_pack_lifecycle_subparsers(subs: Any, install_help: str) -> None:
    """Attach shared `list`, `install`, `update`, and `remove` subparsers for `regions` and `packs`."""
    p_list = subs.add_parser("list", help="List installed or available regional data packs.")
    p_list.add_argument("--available", action="store_true", help="Query remote manifest and list all published regional packs available for download.")
    p_list.add_argument("--country", default=None, help="Filter North American jurisdictions by country code ('US' or 'CA').")
    p_list.add_argument("--manifest-url", default=None, help="Optional custom manifest.json URL.")
    p_list.add_argument("--db-path", default=None, help="Optional SQLite database path.")
    p_list.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output.")

    p_inst = subs.add_parser("install", help="Download and install regional data packs.")
    p_inst.add_argument("regions", nargs="+", help=install_help)
    p_inst.add_argument("--manifest-url", default=None, help="Optional custom manifest.json URL.")
    p_inst.add_argument("--db-path", default=None, help="Optional SQLite database path.")
    p_inst.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output.")

    p_upd = subs.add_parser("update", help="Update all currently installed packs to latest versions.")
    p_upd.add_argument("--manifest-url", default=None, help="Optional custom manifest.json URL.")
    p_upd.add_argument("--db-path", default=None, help="Optional SQLite database path.")
    p_upd.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output.")

    p_rem = subs.add_parser("remove", help="Remove an installed regional data pack.")
    p_rem.add_argument("regions", nargs="+", help="One or more region codes or pack IDs to remove (e.g. VT or towers-vt).")
    p_rem.add_argument("--db-path", default=None, help="Optional SQLite database path.")
    p_rem.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output.")


def _add_regions_towers_packs_parsers(subparsers: Any) -> None:
    """Register `regions`, `towers`, and `packs` dataset subcommand trees."""
    p_regions = subparsers.add_parser("regions", help="Manage regional tower data packs (list, install, update, remove).")
    p_regions_subs = p_regions.add_subparsers(dest="regions_action", required=True)
    _configure_pack_lifecycle_subparsers(
        p_regions_subs,
        "One or more regional codes or pack identifiers to install (e.g. VT QC).",
    )

    p_towers = subparsers.add_parser("towers", help="Manage, download, and ingest tower and infrastructure datasets.")
    p_towers_subs = p_towers.add_subparsers(dest="towers_action", required=True)
    p_tow_ing = p_towers_subs.add_parser("ingest", help="Ingest raw tower data from source into registry.")
    p_tow_ing.add_argument("pos_source", nargs="?", choices=["fcc_asr", "ised_sms", "civic"], default=None, help="Authoritative dataset source to ingest (positional).")
    p_tow_ing.add_argument("--source", choices=["fcc_asr", "ised_sms", "civic"], default=None, help="Authoritative dataset source to ingest.")
    p_tow_ing.add_argument("--path", "--input", dest="path", default=None, help="Path to local source dataset file.")
    p_tow_ing.add_argument("--from-source", action="store_true", help="Download dataset directly from authoritative source URL if --path is omitted.")
    p_tow_ing.add_argument("--region", default=None, help="Optional administrative region filter (e.g. VT, CA_QC).")
    p_tow_ing.add_argument("--db-path", default=None, help="Optional SQLite database path.")
    p_tow_ing.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output.")

    p_packs = subparsers.add_parser("packs", help="Build, validate, and publish regional data packs.")
    p_packs_subs = p_packs.add_subparsers(dest="packs_action", required=True)
    p_build = p_packs_subs.add_parser("build", help="Build regional data packs and manifest.")
    p_build.add_argument("--regions", nargs="*", default=["VT"], help="Regions to build data packs for (default: VT, or 'all' for all 65 jurisdictions).")
    p_build.add_argument("--all", action="store_true", help="Build data packs for all 65 North American jurisdictions.")
    p_build.add_argument("--out-dir", default="dist/packs", help="Output directory for generated archives and manifest.json (default: dist/packs).")
    p_build.add_argument("--offline-fixtures", action="store_true", help="Use offline sample fixtures without making external network calls.")
    p_build.add_argument("--base-url", default=None, help="Optional base URL prefix for pack download URLs in manifest.")
    p_build.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output.")
    _configure_pack_lifecycle_subparsers(
        p_packs_subs,
        "One or more regional codes to install (e.g. VT NH NY CA_QC).",
    )


def _add_topology_and_rf_parsers(subparsers: Any) -> None:
    """Register `resilience`, `slot`, and `fabric` topology planning subcommand parsers."""
    p_res = subparsers.add_parser("resilience", help="Evaluate backbone topology SPOFs, bridge links, and rollout BOM.")
    p_res.add_argument("--region", default="vt_chittenden", help="Target region identifier (default: vt_chittenden)")
    p_res.add_argument("--min-margin-db", type=float, default=0.0, help="Minimum link margin in dB for backbone connectivity (default: 0.0)")
    p_res.add_argument("--channel", default="LongFast", help="Meshtastic channel name (default: LongFast)")
    p_res.add_argument("--hardware", default="RAK4631_SOLAR", help="Hardware preset identifier for backbone nodes (default: RAK4631_SOLAR)")
    p_res.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output.")

    p_slot = subparsers.add_parser("slot", help="Compute Meshtastic djb2 channel hash, frequency slot, and center frequency.")
    p_slot.add_argument("--channel", default="LongFast", help="Meshtastic channel name (default: LongFast)")
    p_slot.add_argument("--region", default="US", help="Meshtastic regulatory region code (default: US)")
    p_slot.add_argument("--bw-khz", type=float, default=250.0, help="LoRa channel bandwidth in kHz (default: 250.0)")
    p_slot.add_argument("--channel-num", type=int, default=0, help="Explicit 1-indexed channel number override, 0 for hash-derived (default: 0)")
    p_slot.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output.")

    p_fab = subparsers.add_parser("fabric", help="Plan a two-tier directional trunk and backhaul-viable valley infill RF fabric.")
    p_fab.add_argument("--region", default="vt_chittenden", help="Regional fixture pack identifier (default: vt_chittenden)")
    p_fab.add_argument("--target-coverage", type=float, default=0.85, help="Target terrain coverage fraction in [0, 1] (default: 0.85)")
    p_fab.add_argument("--min-backhaul-margin-db", type=float, default=6.0, help="Minimum required backhaul link margin in dB (default: 6.0)")
    p_fab.add_argument("--directional-gain-dbi", type=float, default=9.0, help="Directional trunk antenna gain in dBi (default: 9.0)")
    p_fab.add_argument("--access-freq-mhz", type=float, default=915.0, help="Access infill radio frequency in MHz (default: 915.0)")
    p_fab.add_argument("--backhaul-freq-mhz", type=float, default=906.875, help="Backhaul bridge radio frequency in MHz (default: 906.875)")
    p_fab.add_argument("--vertical-sep-m", type=float, default=3.0, help="Vertical antenna separation between access and backhaul radios in meters (default: 3.0)")
    p_fab.add_argument("--json", action="store_true", dest="output_json", help="Emit structured JSON output.")


_SUBCOMMAND_BUILDERS: Tuple[Callable[[Any], None], ...] = (
    _add_scout_parser,
    _add_link_parser,
    _add_reach_parser,
    _add_feasibility_parser,
    _add_mcp_and_serve_parsers,
    _add_stage_parser,
    _add_ingest_and_sync_parsers,
    _add_regions_towers_packs_parsers,
    _add_topology_and_rf_parsers,
)


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level argparse parser for MeshScout."""
    parser = argparse.ArgumentParser(
        prog="meshscout",
        description="Offline-first high-site and topology planning engine for LoRa/MeshCore disaster networks.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for builder in _SUBCOMMAND_BUILDERS:
        builder(subparsers)
    return parser


def _handle_scout(args: argparse.Namespace) -> int:
    """Execute the `scout` subcommand."""
    res = scout_repeater_sites(
        region=args.region,
        min_coverage=args.min_coverage,
        max_repeaters=args.max_repeaters,
        no_delay=bool(args.no_delay),
    )
    if not res.get("ok"):
        sys.stderr.write(f"Error: {res.get('error', {}).get('message', 'Scout failed')}\n")
        return 1

    if args.output_json:
        sys.stdout.write(json.dumps(res, indent=2) + "\n")
        return 0

    sys.stdout.write(
        f"Region: {res['region']} | Candidates: {res['total_candidates_evaluated']} | "
        f"Achieved Coverage: {res['achieved_coverage_fraction'] * 100:.1f}% "
        f"(Threshold Met: {res['threshold_met']})\n"
    )
    for item in res["selected_repeaters"]:
        sys.stdout.write(
            f"  [{item['step']}] {item['site_id']} ({item['name']}) - "
            f"Type: {item['site_type']}, Score: {item['viability_score']}, "
            f"CumCov: {item['cumulative_coverage_fraction'] * 100:.1f}%\n"
        )
    return 0


def _handle_link(args: argparse.Namespace) -> int:
    """Execute the `link` subcommand."""
    try:
        s_lat, s_lon, s_elev = _parse_coord_triplet(args.source)
        t_lat, t_lon, t_elev = _parse_coord_triplet(args.target)
    except ValueError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2

    res = evaluate_link_budget(
        source_lat=s_lat,
        source_lon=s_lon,
        source_elev_m=s_elev,
        target_lat=t_lat,
        target_lon=t_lon,
        target_elev_m=t_elev,
        frequency_mhz=args.freq,
        tx_power_dbm=args.tx_power,
        evaluation_mode=args.mode,
        source_preset=args.source_preset,
        target_preset=args.target_preset,
        client_env=args.client_env,
        protocol_profile=args.protocol,
        season_profile=args.season,
        source_noise_penalty_db=args.source_noise_db,
        target_noise_penalty_db=args.target_noise_db,
    )
    if not res.get("ok"):
        sys.stderr.write(f"Error: {res.get('error', {}).get('message', 'Link budget failed')}\n")
        return 1

    if args.output_json:
        sys.stdout.write(json.dumps(res, indent=2) + "\n")
        return 0

    lb = res["link_budget"]
    fa = res["fresnel_analysis"]
    sys.stdout.write(
        f"Link Distance: {lb['distance_km']:.2f} km | LOS: {lb['has_line_of_sight']} | "
        f"60% Fresnel Clear: {fa['fresnel_60pct_clear']}\n"
        f"FSPL: {lb['free_space_loss_db']:.2f} dB | Diffraction Loss: {lb['diffraction_loss_db']:.2f} dB | "
        f"RX Power: {lb['rx_power_dbm']:.2f} dBm | Link Margin: {lb['link_margin_db']:.2f} dB\n"
    )
    if lb.get("reachability_state") is not None:
        sys.stdout.write(
            f"Mode: {res.get('evaluation_mode', 'client')} | "
            f"Reachability: {lb['reachability_state']} | "
            f"Downlink Margin: {lb['downlink_margin_db']:.2f} dB | "
            f"Uplink Margin: {lb['uplink_margin_db']:.2f} dB | "
            f"Asymmetry Delta: {lb['asymmetry_delta_db']:.2f} dB\n"
        )
    return 0


def _handle_reach(args: argparse.Namespace) -> int:
    """Execute the `reach` subcommand using shared L3 reachability evaluation."""
    registry = LivingMeshRegistry(db_path=args.db_path)
    params = {
        "home_lat": args.lat,
        "home_lon": args.lon,
        "home_elev_m": args.elev_m,
        "home_height_agl_m": args.agl_m,
        "client_preset": args.client_preset,
        "client_env": args.client_env,
        "protocol_profile": args.protocol,
        "season_profile": args.season,
    }
    base = evaluate_registry_client_reach(registry, params, default_seed_region="vt_chittenden")
    if not base.get("ok"):
        msg = (base.get("error") or {}).get("message", "Reach evaluation failed")
        sys.stderr.write(f"Error: {msg}\n")
        return 1

    report_dict = base["report"]
    ranked = report_dict["ranked_towers"]
    two_way = sum(1 for t in ranked if t.get("reachability_state") == "two_way")
    alligator = sum(1 for t in ranked if t.get("reachability_state") == "hear_only_alligator")
    payload = {
        **base,
        "two_way_count": two_way,
        "hear_only_alligator_count": alligator,
    }

    if args.output_json:
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        return 0

    hc = report_dict["home_coordinate"]
    agl_m = float(report_dict["home_height_agl_m"])
    sys.stdout.write(
        f"Client Reach: ({hc['lat']:.4f}, {hc['lon']:.4f}, {hc['elevation_m']:.1f}m + {agl_m:.1f}m AGL) | "
        f"Preset: {base['client_preset']} | Env: {base['client_env']} ({base['client_env_loss_db']:.1f} dB)\n"
        f"Two-Way Towers: {two_way} | Hear-Only Alligator Towers: {alligator} | "
        f"Best Azimuth: {report_dict['best_azimuth_deg']} ({report_dict['best_cardinal_direction']})\n"
    )
    for item in ranked:
        sys.stdout.write(
            f"  [{item['recommended_rank']}] [{item['reachability_state']}] "
            f"{item['site_id']} ({item['name']}) - Dist: {item['distance_km']:.2f} km, "
            f"Az: {item['azimuth_deg']:.1f} ({item['cardinal_direction']}), "
            f"DL: {item['downlink_margin_db']:.2f} dB, UL: {item['uplink_margin_db']:.2f} dB\n"
        )
    return 0


def _handle_feasibility(args: argparse.Namespace) -> int:
    """Execute the `feasibility` subcommand."""
    res = inspect_site_feasibility(
        site_id=args.site_id,
        nearby_850_900mhz_erp_watts=args.emitter_watts,
    )
    if not res.get("ok"):
        sys.stderr.write(f"Error: {res.get('error', {}).get('message', 'Feasibility check failed')}\n")
        return 1

    if args.output_json:
        sys.stdout.write(json.dumps(res, indent=2) + "\n")
        return 0

    v = res["viability"]
    sys.stdout.write(
        f"Site: {res['site_id']} ({res['name']}) [{res['site_type']}]\n"
        f"Composite Score: {v['composite_score']:.1f}/100 | "
        f"Desense Risk: {v['desense_risk']} | "
        f"Requires Cavity Filter: {v['requires_cavity_filter']}\n"
    )
    return 0


def _handle_mcp(args: argparse.Namespace) -> int:
    """Execute the `mcp` server subcommand over stdio or SSE transport."""
    transport = "stdio" if args.stdio else args.transport
    if transport == "stdio":
        server = MeshScoutMCPServer()
        server.run_stdio()
        return 0

    if transport == "sse":
        app = create_fastmcp_app(host=args.host, port=args.port)
        if hasattr(app, "run") and not isinstance(app, MeshScoutMCPServer):
            if hasattr(app, "settings"):
                app.settings.host = args.host
                app.settings.port = args.port
            app.run(transport="sse")
            return 0

        try:
            import uvicorn
        except ImportError:
            sys.stderr.write("Error: SSE transport requires 'uvicorn' to be installed.\n")
            return 1

        try:
            fallback_app = create_fallback_sse_app()
            uvicorn.run(fallback_app, host=args.host, port=args.port)
            return 0
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            sys.stderr.write(f"Error starting SSE MCP server: {exc}\n")
            return 1

    return 1


def _handle_serve(args: argparse.Namespace) -> int:
    """Execute the `serve` FastAPI web workbench subcommand."""
    import uvicorn
    from meshscout.web.app import create_web_app

    app = create_web_app(db_path=args.db_path)
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


def _handle_resilience(args: argparse.Namespace) -> int:
    """Execute the `resilience` backbone graph audit subcommand."""
    res = evaluate_backbone_resilience(
        region=args.region,
        min_margin_db=args.min_margin_db,
        channel_name=args.channel,
        hardware_id=args.hardware,
    )
    if not res.get("ok"):
        sys.stderr.write(
            f"Error: {(res.get('error') or {}).get('message', 'Resilience evaluation failed')}\n"
        )
        return 1

    if args.output_json:
        sys.stdout.write(json.dumps(res, indent=2) + "\n")
        return 0

    report = res["report"]
    bom = report.get("rollout_bom") or {}
    sys.stdout.write(
        f"Region: {res['region']} | Nodes: {report['node_count']} | "
        f"Edges: {report['edge_count']} | Components: {report['connected_components']} | "
        f"Biconnected Score: {report['biconnected_score']} | "
        f"Estimated Total USD: ${float(bom.get('estimated_total_usd', 0.0)):.2f}\n"
    )
    return 0


def _handle_slot(args: argparse.Namespace) -> int:
    """Execute the `slot` Meshtastic frequency slot calculator subcommand."""
    res = compute_channel_slot(
        channel_name=args.channel,
        region_code=args.region,
        bandwidth_khz=args.bw_khz,
        explicit_channel_num=args.channel_num,
    )
    if not res.get("ok"):
        sys.stderr.write(
            f"Error: {(res.get('error') or {}).get('message', 'Channel slot computation failed')}\n"
        )
        return 1

    if args.output_json:
        sys.stdout.write(json.dumps(res, indent=2) + "\n")
        return 0

    sys.stdout.write(
        f"Channel: {res['channel_name']} | Region: {res['region_code']} | "
        f"Frequency Slot: {res['frequency_slot']} (slot_index={res['slot_index']}) | "
        f"Center Freq: {res['center_freq_mhz']} MHz\n"
    )
    return 0


def _handle_fabric(args: argparse.Namespace) -> int:
    """Execute the `fabric` two-tier RF fabric planner subcommand."""
    res = commands.plan_tiered_rf_fabric(
        region=args.region,
        target_coverage=args.target_coverage,
        min_backhaul_margin_db=args.min_backhaul_margin_db,
        directional_gain_dbi=args.directional_gain_dbi,
        access_freq_mhz=args.access_freq_mhz,
        backhaul_freq_mhz=args.backhaul_freq_mhz,
        vertical_sep_m=args.vertical_sep_m,
    )
    if not res.get("ok"):
        sys.stderr.write(
            f"Error: {(res.get('error') or {}).get('message', 'Two-tier RF fabric planning failed')}\n"
        )
        return 1

    if args.output_json:
        sys.stdout.write(json.dumps(res, indent=2) + "\n")
        return 0

    plan = res.get("plan") or {}
    sys.stdout.write(
        f"Region: {res.get('region', args.region)} | "
        f"Coverage: {plan.get('achieved_weighted_coverage_fraction', 0.0)} | "
        f"Trunk Sites: {len(plan.get('trunk_site_ids', []))} | "
        f"Infill Sites: {len(plan.get('infill_site_ids', []))}\n"
    )
    return 0


_CLI_COMMAND_HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "scout": _handle_scout,
    "link": _handle_link,
    "reach": _handle_reach,
    "feasibility": _handle_feasibility,
    "mcp": _handle_mcp,
    "serve": _handle_serve,
    "stage": run_stage_subcommand,
    "ingest-towers": run_ingest_towers_subcommand,
    "sync-telemetry": run_sync_telemetry_subcommand,
    "regions": run_regions_subcommand,
    "towers": run_towers_subcommand,
    "packs": run_packs_subcommand,
    "resilience": _handle_resilience,
    "slot": _handle_slot,
    "fabric": _handle_fabric,
}


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint returning POSIX exit code (0 for success, non-zero for error)."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 1

    handler = _CLI_COMMAND_HANDLERS.get(str(args.command))
    return handler(args) if handler is not None else 1


if __name__ == "__main__":
    sys.exit(main())
