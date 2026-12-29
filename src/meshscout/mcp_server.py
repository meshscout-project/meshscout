"""MeshScout Model Context Protocol (MCP) Stdio Server.

Provides a zero-dependency JSON-RPC 2.0 MCP server (`MeshScoutMCPServer`) and an
optional FastMCP compatibility wrapper when the `mcp` package is installed.
Exposes sixteen tools, eight MCP resources, and three MCP prompts via table-driven
JSON-RPC dispatch backed by Layer 3 helpers in `meshscout.mcp_tool_helpers`.
"""

from __future__ import annotations

import json
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple

from meshscout.commands import (
    FCC_ASR_FIXTURE as FCC_ASR_FIXTURE,
    FIXTURES_DIR as FIXTURES_DIR,
    VERMONT_STATE_BOUNDS as VERMONT_STATE_BOUNDS,
    VT_CHITTENDEN_BOUNDS as VT_CHITTENDEN_BOUNDS,
    VT_CHITTENDEN_FIXTURE as VT_CHITTENDEN_FIXTURE,
    VT_VCGI_FIXTURE as VT_VCGI_FIXTURE,
    _build_offline_elevation_adapter as _build_offline_elevation_adapter,
    _resolve_site_by_id as _resolve_site_by_id,
    evaluate_backbone_resilience as evaluate_backbone_resilience,
    evaluate_link_budget as evaluate_link_budget,
    inspect_site_feasibility as inspect_site_feasibility,
    load_regional_fixtures as load_regional_fixtures,
    plan_tiered_rf_fabric as plan_tiered_rf_fabric,
    scout_repeater_sites as scout_repeater_sites,
)
from meshscout.core.presets import CLIENT_ENVIRONMENT_PROFILES
from meshscout.core.viewshed import (
    _synthetic_vermont_elevation_fn as _synthetic_vermont_elevation_fn,
)
from meshscout.mcp_tool_helpers import (
    _resolve_mcp_field_kit_dir as _resolve_mcp_field_kit_dir,
    advise_eirp as advise_eirp,
    advise_node_role_and_airtime as advise_node_role_and_airtime,
    analyze_mesh_coverage_gaps as analyze_mesh_coverage_gaps,
    calibrate_empirical_clutter as calibrate_empirical_clutter,
    generate_landowner_brief as generate_landowner_brief,
    list_region_packs as list_region_packs,
    manage_living_mesh_state as manage_living_mesh_state,
    provision_node_radio as provision_node_radio,
    read_resource_content as _read_resource_content,
    recommend_backhaul_architecture as recommend_backhaul_architecture,
    render_prompt as _render_prompt,
    simulate_winter_solar_survival as simulate_winter_solar_survival,
    stage_offline_field_kit as stage_offline_field_kit,
)

MCP_TOOLS_MANIFEST: List[Dict[str, Any]] = [
    {
        "name": "scout_repeater_sites",
        "description": (
            "Scout, compute viewsheds, solve greedy minimum set-cover repeater placement, "
            "and rank candidate sites for a target region."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "region": {"type": "string", "default": "vt_chittenden"},
                "min_coverage": {"type": "number", "default": 0.90},
                "max_repeaters": {"type": "integer", "default": 5},
                "no_delay": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "evaluate_link_budget",
        "description": (
            "Evaluate point-to-point 4/3 Earth Fresnel zone clearance and Longley-Rice ITM "
            "link budget between two coordinates in symmetric, client, or backhaul mode."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_lat": {"type": "number"},
                "source_lon": {"type": "number"},
                "source_elev_m": {"type": "number"},
                "target_lat": {"type": "number"},
                "target_lon": {"type": "number"},
                "target_elev_m": {"type": "number"},
                "frequency_mhz": {"type": "number", "default": 915.0},
                "tx_power_dbm": {"type": "number", "default": 20.0},
                "source_mast_m": {"type": "number", "default": 10.0},
                "target_mast_m": {"type": "number", "default": 5.0},
                "evaluation_mode": {
                    "type": "string",
                    "enum": ["client", "backhaul"],
                    "description": "Evaluation mode ('client' applies client clutter; 'backhaul' enforces 0.0 dB clutter)",
                },
                "source_preset": {
                    "type": "string",
                    "description": "Hardware preset ID for source transceiver",
                },
                "target_preset": {
                    "type": "string",
                    "description": "Hardware preset ID for target transceiver",
                },
                "client_env": {
                    "type": "string",
                    "enum": list(CLIENT_ENVIRONMENT_PROFILES.keys()),
                    "description": "Client operating environment clutter profile",
                },
                "protocol_profile": {
                    "type": "string",
                    "default": "MESHTASTIC_LONGFAST",
                    "description": "Protocol modulation profile ID",
                },
                "season_profile": {
                    "type": "string",
                    "default": "SUMMER_FOLIAGE",
                    "description": "Seasonal foliage attenuation profile ID",
                },
                "source_noise_penalty_db": {
                    "type": "number",
                    "default": 0.0,
                    "description": "Local RF noise floor degradation penalty at source site in dB",
                },
                "target_noise_penalty_db": {
                    "type": "number",
                    "default": 0.0,
                    "description": "Local RF noise floor degradation penalty at target site in dB",
                },
            },
            "required": [
                "source_lat",
                "source_lon",
                "source_elev_m",
                "target_lat",
                "target_lon",
                "target_elev_m",
            ],
        },
    },
    {
        "name": "inspect_site_feasibility",
        "description": (
            "Inspect a candidate site's co-location 900 MHz desense risk, civic ownership "
            "score, and cavity filter recommendations."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "site_id": {"type": "string"},
                "nearby_850_900mhz_erp_watts": {"type": "number", "default": 0.0},
            },
            "required": ["site_id"],
        },
    },
    {
        "name": "advise_node_role_and_airtime",
        "description": (
            "Evaluate operational role recommendations (Client vs Router vs Router_Late) "
            "and compute LoRa packet airtime and channel utilization forecasts."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "site_id": {"type": "string"},
                "exposed_population": {"type": "integer", "default": 5000},
                "overlapping_router_count": {"type": "integer", "default": 0},
                "protocol_family": {"type": "string", "default": "Meshtastic"},
            },
            "required": ["site_id"],
        },
    },
    {
        "name": "recommend_backhaul_architecture",
        "description": (
            "Recommend summit-to-summit backhaul architecture (direct LoRa, dual-radio Pi bridge, "
            "or 5.8 GHz microwave IP) with vertical antenna decoupling isolation and cross-protocol split-horizon guidance."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_site_id": {"type": "string"},
                "target_site_id": {"type": "string"},
                "channel_utilization_pct": {"type": "number", "default": 10.0},
                "protocol_family": {
                    "type": "string",
                    "default": "Meshtastic",
                    "enum": ["Meshtastic", "MeshCore", "Reticulum", "GenericLoRa"],
                    "description": "Target protocol family for cross-protocol architectural recommendation",
                },
            },
            "required": ["source_site_id", "target_site_id"],
        },
    },
    {
        "name": "provision_node_radio",
        "description": (
            "Multi-protocol node provisioning generator for Meshtastic, MeshCore, "
            "and Reticulum. Produces protobuf channel URLs, pure-Python inline SVG QR codes, "
            "CLI configure scripts, and rns.conf stanzas."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "site_id": {"type": "string", "description": "Candidate site or registered node identifier"},
                "target": {
                    "type": "string",
                    "enum": ["meshtastic", "meshcore", "reticulum"],
                    "default": "meshtastic",
                    "description": "Target protocol ecosystem",
                },
                "channel_name": {"type": "string", "default": "MeshScout", "description": "Channel or network interface name"},
                "psk_override": {"type": "string", "description": "Optional custom Pre-Shared Key (base64 or hex)"},
            },
            "required": ["site_id"],
        },
    },
    {
        "name": "simulate_winter_solar_survival",
        "description": (
            "Simulate mountaintop winter solstice solar irradiance and sub-zero battery survival "
            "(LTO ultra-rugged cold charging, LiFePO4 cold lockout, Sodium-Ion, AGM) under severe storm streaks."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "site_id": {"type": "string", "description": "Candidate site ID to look up coordinates from"},
                "lat": {"type": "number", "description": "Target latitude in decimal degrees if site_id omitted"},
                "lon": {"type": "number", "description": "Target longitude in decimal degrees if site_id omitted"},
                "panel_watts": {"type": "number", "default": 10.0, "description": "Rated solar panel peak wattage"},
                "battery_chemistry": {
                    "type": "string",
                    "enum": ["lto", "lifepo4", "sodium_ion", "agm"],
                    "default": "lto",
                    "description": "Battery cell chemistry with thermal charging cutoff limits",
                },
                "battery_capacity_wh": {"type": "number", "default": 24.0, "description": "Nominal battery capacity in Watt-hours"},
                "radio_power_mw": {"type": "number", "default": 45.0, "description": "Average continuous radio power consumption in milliwatts"},
                "consecutive_cloudy_days": {"type": "integer", "default": 5, "description": "Severe sub-zero storm streak duration in days"},
            },
        },
    },
    {
        "name": "analyze_mesh_coverage_gaps",
        "description": (
            "Analyze regional mesh coverage gaps comparing heard MQTT telemetry and active nodes "
            "against municipal reference centers, ranking candidate repeater high-sites to bridge gaps."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "coverage_radius_km": {
                    "type": "number",
                    "default": 8.0,
                    "description": "Coverage threshold radius around heard/active nodes in kilometers",
                },
                "use_fixture": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether to load bundled Vermont MQTT telemetry fixture if no custom data provided",
                },
                "custom_json_or_ndjson": {
                    "type": "string",
                    "description": "Optional raw JSON array or NDJSON string of Meshtastic MQTT packets",
                },
            },
        },
    },
    {
        "name": "calibrate_empirical_clutter",
        "description": (
            "Ingest wardriving field telemetry (CSV or JSON) and calibrate Longley-Rice ITM propagation "
            "against ground-truth RSSI to calculate canopy attenuation and clutter loss in dB/km."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "transmitter_site_id": {
                    "type": "string",
                    "description": "Site ID of the transmitting node to match wardrive packets against",
                },
                "raw_log": {
                    "type": "string",
                    "description": "Optional raw CSV or JSON text of wardriving drive-test log",
                },
                "format_hint": {
                    "type": "string",
                    "enum": ["auto", "json", "csv"],
                    "default": "auto",
                    "description": "Telemetry log format hint",
                },
                "use_fixture": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether to fall back to bundled wardriving fixture sample if raw_log is not provided",
                },
            },
            "required": ["transmitter_site_id"],
        },
    },
    {
        "name": "generate_landowner_brief",
        "description": (
            "Generate a printable 1-page civic landowner host brief and reassurance pitch HTML "
            "for property owners, municipal water districts, silos, and town selectboards."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "site_id": {
                    "type": "string",
                    "description": "Candidate site ID for which to generate the landowner pitch sheet",
                },
                "contact_org": {
                    "type": "string",
                    "default": "Vermont Community Emergency Mesh Initiative",
                    "description": "Name of requesting civic or community organization",
                },
            },
            "required": ["site_id"],
        },
    },
    {
        "name": "stage_offline_field_kit",
        "description": (
            "Stage a turnkey offline cartography field kit or calculate dry-run storage and tile count "
            "estimates for a given state or province with an expanded cross-border buffer apron."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "state": {
                    "type": "string",
                    "default": "VT",
                    "description": "Target state or province code (e.g. VT, NH, NY, ME, CA_QC)",
                },
                "output_dir": {
                    "type": "string",
                    "description": "Optional destination directory path for the offline field kit",
                },
                "buffer_km": {
                    "type": "number",
                    "default": 20.0,
                    "description": "Cross-border buffer apron in kilometers (default 20 km)",
                },
                "min_zoom": {
                    "type": "integer",
                    "default": 7,
                    "description": "Minimum zoom level (7-12)",
                },
                "max_zoom": {
                    "type": "integer",
                    "default": 12,
                    "description": "Maximum zoom level (7-14)",
                },
                "include_dem": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether to bundle 1-arc-second SRTM/3DEP elevation tiles for Fresnel calculations",
                },
                "dry_run": {
                    "type": "boolean",
                    "default": True,
                    "description": "If true, simulates staging and returns tile count and storage estimates without writing files",
                },
            },
        },
    },
    {
        "name": "manage_living_mesh_state",
        "description": (
            "Inspect and manage persistent living mesh network state, registered club nodes, "
            "deployment lifecycle statuses (candidate, testing, active_on_air, blocked, dismantled), "
            "client uplink reachability (check_reach), and operator workspace preferences."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "list",
                        "update_status",
                        "set_home",
                        "get_preferences",
                        "reconcile_dismantled",
                        "export_pack",
                        "import_pack",
                        "check_reach",
                    ],
                    "description": "Management action to execute",
                },
                "site_id": {
                    "type": "string",
                    "description": "Registered node or candidate site identifier",
                },
                "status": {
                    "type": "string",
                    "enum": ["candidate", "testing", "active_on_air", "blocked", "dismantled"],
                    "description": "Lifecycle deployment status for update_status or filtering",
                },
                "notes": {
                    "type": "string",
                    "description": "Operational notes or installation details for the node",
                },
                "home_lat": {
                    "type": "number",
                    "description": "Operator home or client node latitude in decimal degrees",
                },
                "home_lon": {
                    "type": "number",
                    "description": "Operator home or client node longitude in decimal degrees",
                },
                "home_name": {
                    "type": "string",
                    "description": "Operator home node friendly name",
                },
                "home_elev_m": {
                    "type": "number",
                    "description": "Optional ground elevation in meters above sea level for check_reach",
                },
                "home_height_agl_m": {
                    "type": "number",
                    "description": "Optional antenna height above ground in meters for check_reach",
                },
                "client_preset": {
                    "type": "string",
                    "description": "Client hardware preset ID for check_reach (default: SENSECAP_T1000E)",
                },
                "client_env": {
                    "type": "string",
                    "enum": list(CLIENT_ENVIRONMENT_PROFILES.keys()),
                    "description": "Client operating environment clutter profile for check_reach",
                },
                "protocol_profile": {
                    "type": "string",
                    "description": "Protocol modulation profile ID for check_reach (default: MESHTASTIC_LONGFAST)",
                },
                "season_profile": {
                    "type": "string",
                    "description": "Seasonal foliage attenuation profile ID for check_reach (default: SUMMER_FOLIAGE)",
                },
                "pack_json": {
                    "type": "string",
                    "description": "JSON string of exported snapshot mesh pack for import_pack",
                },
                "pack": {
                    "type": "object",
                    "description": "Mesh pack dictionary for import_pack",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "advise_eirp",
        "description": (
            "Evaluate transmitter conducted power and EIRP limits against FCC Part 15.247 "
            "(US) and ISED RSS-247 (Canada) regulations for 902-928 MHz ISM band operation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "tx_power_dbm": {
                    "type": "number",
                    "description": "Transmitter conducted output power in dBm",
                },
                "antenna_gain_dbi": {
                    "type": "number",
                    "description": "Antenna gain in dBi",
                },
                "cable_loss_db": {
                    "type": "number",
                    "default": 0.0,
                    "description": "Coaxial cable and connector insertion loss in dB",
                },
                "frequency_mhz": {
                    "type": "number",
                    "default": 915.0,
                    "description": "Operating frequency in MHz (default 915.0)",
                },
                "domain": {
                    "type": "string",
                    "description": "Regulatory domain ('US_FCC_PART15' or 'CA_ISED_RSS247')",
                },
                "region": {
                    "type": "string",
                    "description": "Optional regional identifier (e.g. 'VT', 'CA_QC') for automatic domain detection",
                },
            },
            "required": ["tx_power_dbm", "antenna_gain_dbi"],
        },
    },
    {
        "name": "list_region_packs",
        "description": (
            "List installed and available regional tower data packs with provenance and licensing metadata."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_available": {
                    "type": "boolean",
                    "default": False,
                    "description": "Whether to query the remote manifest for available uninstalled packs",
                },
            },
        },
    },
    {
        "name": "evaluate_backbone_resilience",
        "description": (
            "Evaluate backbone graph Tarjan SPOFs, bridge links, winter rollout BOM, and Meshtastic djb2 channel slot."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "region": {
                    "type": "string",
                    "default": "vt_chittenden",
                    "description": "Target regional fixture or county basin identifier",
                },
                "site_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional subset of site IDs to evaluate",
                },
                "min_margin_db": {
                    "type": "number",
                    "default": 0.0,
                    "description": "Minimum link margin in dB required for active graph edges",
                },
                "channel_name": {
                    "type": "string",
                    "default": "LongFast",
                    "description": "Meshtastic channel name used for djb2 slot derivation",
                },
                "protocol_key": {
                    "type": "string",
                    "default": "MESHTASTIC_LONGFAST",
                    "description": "Protocol profile key for link margin evaluation",
                },
                "hardware_id": {
                    "type": "string",
                    "default": "RAK4631_SOLAR",
                    "description": "Hardware preset identifier for backbone nodes",
                },
            },
            "required": [],
        },
    },
    {
        "name": "plan_tiered_rf_fabric",
        "description": (
            "Plan a two-tier directional trunk and backhaul-viable valley infill RF fabric with co-site desense checks."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "region": {
                    "type": "string",
                    "default": "vt_chittenden",
                    "description": "Target regional fixture or county basin identifier",
                },
                "target_coverage": {
                    "type": "number",
                    "default": 0.85,
                    "description": "Target weighted ground coverage fraction (0.0 to 1.0]",
                },
                "min_backhaul_margin_db": {
                    "type": "number",
                    "default": 6.0,
                    "description": "Minimum two-way backhaul uplink margin in dB",
                },
                "directional_gain_dbi": {
                    "type": "number",
                    "default": 9.0,
                    "description": "Directional trunk antenna gain in dBi",
                },
                "access_freq_mhz": {
                    "type": "number",
                    "default": 915.0,
                    "description": "Infill access tier frequency in MHz",
                },
                "backhaul_freq_mhz": {
                    "type": "number",
                    "default": 906.875,
                    "description": "Backhaul bridge tier frequency in MHz",
                },
                "vertical_sep_m": {
                    "type": "number",
                    "default": 3.0,
                    "description": "Vertical antenna separation in meters for co-site isolation",
                },
            },
            "required": [],
        },
    },
]

MCP_RESOURCES_MANIFEST: List[Dict[str, Any]] = [
    {
        "uri": "meshscout://sites/all",
        "name": "All Candidate Sites",
        "description": "Statewide candidate repeater and high-site locations in Vermont",
        "mimeType": "application/json",
    },
    {
        "uri": "meshscout://presets/hardware",
        "name": "Hardware Presets",
        "description": (
            "Standard LoRa radio hardware specifications, client environment clutter profiles, "
            "and high-site RF noise penalties"
        ),
        "mimeType": "application/json",
    },
    {
        "uri": "meshscout://presets/protocols",
        "name": "Protocol Profiles",
        "description": "Meshtastic, MeshCore, and Reticulum protocol RF configurations",
        "mimeType": "application/json",
    },
    {
        "uri": "meshscout://state/living-mesh",
        "name": "Living Mesh State",
        "description": "Current registered club nodes, active deployment status, and workspace preferences",
        "mimeType": "application/json",
    },
    {
        "uri": "meshscout://fixtures/vt_counties",
        "name": "Vermont Counties Fixture",
        "description": "Vermont 14 counties reference fixture and candidate sites",
        "mimeType": "application/json",
    },
    {
        "uri": "meshscout://presets/site-architectures",
        "name": "Community Site Deployment Archetypes & Protocol Mappings",
        "description": "Authoritative community deployment archetypes (Alpine Summit, Civic Infill, Rooftop Base, Vehicular, Handheld) with cross-protocol split-horizon rules for Meshtastic, MeshCore, Reticulum, and Generic LoRa.",
        "mimeType": "application/json",
    },
    {
        "uri": "meshscout://regulatory/north-america",
        "name": "North America Regulatory Reference",
        "description": "Jurisdiction catalog, regulatory domains, and ISM rules across 65 US and Canadian regions",
        "mimeType": "application/json",
    },
    {
        "uri": "meshscout://packs/installed",
        "name": "Installed Regional Packs",
        "description": "Catalog of currently installed regional tower packs and source provenance",
        "mimeType": "application/json",
    },
]

MCP_PROMPTS_MANIFEST: List[Dict[str, Any]] = [
    {
        "name": "design_regional_emergency_backbone",
        "description": "Design an off-grid resilient emergency communications mesh backbone across mountain summits and municipal hubs.",
        "arguments": [
            {
                "name": "region",
                "description": "Target county or regional bounds key (e.g. vt_chittenden, vt_statewide)",
                "required": False,
            },
            {
                "name": "target_coverage",
                "description": "Desired geographic population coverage fraction (e.g. 0.90)",
                "required": False,
            },
            {
                "name": "max_repeaters",
                "description": "Maximum number of repeaters to select in set cover",
                "required": False,
            },
        ],
    },
    {
        "name": "audit_channel_contention",
        "description": "Audit LoRa channel airtime contention, duty cycle saturation, and multi-hop flood storm risks.",
        "arguments": [
            {
                "name": "site_id",
                "description": "High-site repeater ID to evaluate",
                "required": False,
            },
            {
                "name": "exposed_population",
                "description": "Estimated exposed population within RF line-of-sight horizon",
                "required": False,
            },
            {
                "name": "protocol",
                "description": "Mesh protocol family (e.g. Meshtastic, MeshCore, Reticulum)",
                "required": False,
            },
        ],
    },
    {
        "name": "prepare_selectboard_pitch",
        "description": "Prepare a 1-page host brief and presentation pitch for a municipal selectboard or landowner.",
        "arguments": [
            {
                "name": "site_id",
                "description": "Candidate site ID for which to prepare landowner brief",
                "required": False,
            },
            {
                "name": "town_name",
                "description": "Vermont municipality or host community name",
                "required": False,
            },
            {
                "name": "contact_org",
                "description": "Requesting civic or community emergency mesh organization",
                "required": False,
            },
        ],
    },
]


def _jsonrpc_error(req_id: Any, code: int, message: str) -> Dict[str, Any]:
    """Construct a JSON-RPC 2.0 error envelope."""
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _jsonrpc_result(req_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    """Construct a JSON-RPC 2.0 success envelope."""
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


class MeshScoutMCPServer:
    """Zero-dependency JSON-RPC 2.0 MCP Stdio Server for MeshScout."""

    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = db_path
        self._handlers: Dict[str, Callable[..., Dict[str, Any]]] = {
            "scout_repeater_sites": scout_repeater_sites,
            "evaluate_link_budget": evaluate_link_budget,
            "inspect_site_feasibility": inspect_site_feasibility,
            "advise_node_role_and_airtime": advise_node_role_and_airtime,
            "recommend_backhaul_architecture": recommend_backhaul_architecture,
            "provision_node_radio": provision_node_radio,
            "simulate_winter_solar_survival": simulate_winter_solar_survival,
            "analyze_mesh_coverage_gaps": analyze_mesh_coverage_gaps,
            "calibrate_empirical_clutter": calibrate_empirical_clutter,
            "generate_landowner_brief": generate_landowner_brief,
            "stage_offline_field_kit": stage_offline_field_kit,
            "manage_living_mesh_state": self._dispatch_manage_living_mesh_state,
            "advise_eirp": advise_eirp,
            "list_region_packs": self._dispatch_list_region_packs,
            "evaluate_backbone_resilience": evaluate_backbone_resilience,
            "plan_tiered_rf_fabric": plan_tiered_rf_fabric,
        }
        self._rpc_methods: Dict[str, Callable[[Any, Dict[str, Any]], Dict[str, Any]]] = {
            "ping": self._rpc_ping,
            "initialize": self._rpc_initialize,
            "tools/list": self._rpc_tools_list,
            "tools/call": self._rpc_tools_call,
            "resources/list": self._rpc_resources_list,
            "resources/read": self._rpc_resources_read,
            "prompts/list": self._rpc_prompts_list,
            "prompts/get": self._rpc_prompts_get,
        }

    def _dispatch_manage_living_mesh_state(self, **kwargs: Any) -> Dict[str, Any]:
        if self.db_path is not None:
            kwargs["db_path"] = self.db_path
        else:
            kwargs.pop("db_path", None)
        return manage_living_mesh_state(**kwargs)

    def _dispatch_list_region_packs(self, **kwargs: Any) -> Dict[str, Any]:
        if self.db_path is not None:
            kwargs["db_path"] = self.db_path
        else:
            kwargs.pop("db_path", None)
        return list_region_packs(**kwargs)

    def _rpc_ping(self, req_id: Any, _params: Dict[str, Any]) -> Dict[str, Any]:
        return _jsonrpc_result(req_id, {})

    def _rpc_initialize(self, req_id: Any, _params: Dict[str, Any]) -> Dict[str, Any]:
        return _jsonrpc_result(
            req_id,
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
                "serverInfo": {"name": "meshscout-mcp", "version": "0.1.0"},
            },
        )

    def _rpc_tools_list(self, req_id: Any, _params: Dict[str, Any]) -> Dict[str, Any]:
        return _jsonrpc_result(req_id, {"tools": MCP_TOOLS_MANIFEST})

    def _rpc_tools_call(self, req_id: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        tool_name = params.get("name")
        arguments = params.get("arguments") or {}
        handler = self._handlers.get(str(tool_name))
        if handler is None or tool_name not in self._handlers:
            return _jsonrpc_error(req_id, -32601, f"Unknown tool '{tool_name}'")
        try:
            payload = handler(**arguments)
            return _jsonrpc_result(
                req_id,
                {
                    "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                    "structuredContent": payload,
                    "isError": not payload.get("ok", True),
                },
            )
        except Exception as exc:
            return _jsonrpc_error(req_id, -32602, f"Tool execution error in '{tool_name}': {exc}")

    def _rpc_resources_list(self, req_id: Any, _params: Dict[str, Any]) -> Dict[str, Any]:
        return _jsonrpc_result(req_id, {"resources": MCP_RESOURCES_MANIFEST})

    def _rpc_resources_read(self, req_id: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        uri = str(params.get("uri") or "").strip()
        content = _read_resource_content(uri, db_path=self.db_path)
        if content is None:
            return _jsonrpc_error(req_id, -32602, f"Resource not found: '{uri}'")
        return _jsonrpc_result(
            req_id,
            {"contents": [{"uri": uri, "mimeType": "application/json", "text": content}]},
        )

    def _rpc_prompts_list(self, req_id: Any, _params: Dict[str, Any]) -> Dict[str, Any]:
        return _jsonrpc_result(req_id, {"prompts": MCP_PROMPTS_MANIFEST})

    def _rpc_prompts_get(self, req_id: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        name = str(params.get("name") or "").strip()
        arguments = params.get("arguments") or {}
        rendered = _render_prompt(name, arguments)
        if rendered is None:
            return _jsonrpc_error(req_id, -32602, f"Prompt not found: '{name}'")
        desc, prompt_text = rendered
        return _jsonrpc_result(
            req_id,
            {
                "description": desc,
                "messages": [{"role": "user", "content": {"type": "text", "text": prompt_text}}],
            },
        )

    def _handle_batch(self, batch: List[Any]) -> Optional[Any]:
        if not batch:
            return _jsonrpc_error(None, -32600, "Invalid Request: empty batch")
        responses = [res for item in batch if (res := self.handle_request(item)) is not None]
        return responses if responses else None

    def handle_request(self, request: Any) -> Optional[Any]:
        """Process a JSON-RPC 2.0 request (dict, batch list, or malformed) and return response."""
        if isinstance(request, list):
            return self._handle_batch(request)
        if not isinstance(request, dict):
            return _jsonrpc_error(None, -32600, "Invalid Request: expected object")

        method = str(request.get("method", ""))
        if "id" not in request or method.startswith("notifications/"):
            return None

        req_id = request.get("id")
        params = request.get("params") or {}
        rpc_handler = self._rpc_methods.get(method)
        if rpc_handler is None:
            return _jsonrpc_error(req_id, -32601, f"Method not found: '{method}'")
        return rpc_handler(req_id, params)

    def run_stdio(self) -> None:
        """Run the MCP server loop over standard input/output."""
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as exc:
                sys.stdout.write(json.dumps(_jsonrpc_error(None, -32700, f"Parse error: {exc}")) + "\n")
                sys.stdout.flush()
                continue

            resp = self.handle_request(req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp) + "\n")
                sys.stdout.flush()


DOMAIN_CAPABILITY_MAP: Dict[str, Dict[str, Any]] = {
    "core.contracts": {
        "tools": ["scout_repeater_sites", "evaluate_link_budget", "inspect_site_feasibility"],
        "resources": ["meshscout://sites/all"],
        "description": "Core geospatial and RF data contracts, entities, and candidate site definitions",
    },
    "core.fresnel": {
        "tools": ["evaluate_link_budget"],
        "resources": [],
        "description": "4/3 Earth radius Fresnel zone clearance calculation and knife-edge diffraction analysis",
    },
    "core.itm": {
        "tools": ["evaluate_link_budget"],
        "resources": [],
        "description": "Longley-Rice Irregular Terrain Model point-to-point path loss and fade margin calculation",
    },
    "core.optimizer": {
        "tools": ["scout_repeater_sites"],
        "resources": [],
        "description": "Greedy minimum set-cover heuristic and budget-constrained site optimization",
    },
    "core.viewshed": {
        "tools": ["scout_repeater_sites"],
        "resources": [],
        "description": "Line-of-sight viewshed computation and regional population coverage analysis",
    },
    "core.scorer": {
        "tools": ["inspect_site_feasibility"],
        "resources": [],
        "description": "Multi-criteria site viability ranking, RF desense risk, and cavity filter assessment",
    },
    "core.traffic": {
        "tools": ["advise_node_role_and_airtime", "recommend_backhaul_architecture"],
        "resources": [],
        "description": "LoRa airtime modeling, channel contention forecasting, and summit backhaul decoupled routing",
    },
    "core.provisioning": {
        "tools": ["provision_node_radio"],
        "resources": ["meshscout://presets/protocols"],
        "description": "Multi-protocol configuration generator, pure SVG QR code emission, and CLI scripts",
    },
    "core.solar": {
        "tools": ["simulate_winter_solar_survival"],
        "resources": [],
        "description": "Solstice solar irradiance simulation and cold-weather battery chemistry survival modeling",
    },
    "core.telemetry": {
        "tools": ["calibrate_empirical_clutter"],
        "resources": [],
        "description": "Wardriving log ingestion and empirical clutter/canopy attenuation calibration",
    },
    "core.registry": {
        "tools": ["manage_living_mesh_state"],
        "resources": ["meshscout://state/living-mesh"],
        "description": "SQLite living mesh persistence, node deployment lifecycle tracking, and home preferences",
    },
    "core.archetypes": {
        "tools": ["recommend_backhaul_architecture", "advise_node_role_and_airtime"],
        "resources": ["meshscout://presets/site-architectures"],
        "description": "Community site deployment archetypes, cross-protocol translation (Meshtastic, MeshCore, Reticulum), and split-horizon backhaul guidance",
    },
    "core.presets": {
        "tools": ["evaluate_link_budget", "manage_living_mesh_state"],
        "resources": ["meshscout://presets/hardware", "meshscout://presets/protocols"],
        "description": "Hardware, protocol, client environment clutter, and high-site noise floor profiles",
    },
    "adapters.mqtt": {
        "tools": ["analyze_mesh_coverage_gaps"],
        "resources": [],
        "description": "Meshtastic MQTT packet telemetry ingestion and unobserved coverage gap analysis",
    },
    "adapters.telemetry_cache": {
        "tools": ["analyze_mesh_coverage_gaps"],
        "resources": [],
        "description": "Offline SQLite cache and cross-border 20km regional buffering for Meshtastic and MeshCore telemetry",
    },
    "adapters.mqtt_live": {
        "tools": ["analyze_mesh_coverage_gaps"],
        "resources": [],
        "description": "Live Meshtastic MQTT JSON packet parser and broker synchronization worker",
    },
    "adapters.meshcore": {
        "tools": ["analyze_mesh_coverage_gaps"],
        "resources": [],
        "description": "MeshCore and Reticulum identity announcement parser and telemetry normalizer",
    },
    "adapters.vt_counties": {
        "tools": [],
        "resources": ["meshscout://fixtures/vt_counties"],
        "description": "Vermont 14 counties reference fixture and candidate repeater sites",
    },
    "adapters.regions": {
        "tools": [],
        "resources": ["meshscout://fixtures/vt_counties"],
        "description": "Multi-state regional catalog and bounds resolver for Vermont, New Hampshire, and New York",
    },
    "adapters.geodata": {
        "tools": [],
        "resources": ["meshscout://fixtures/vt_counties", "meshscout://sites/all"],
        "description": "Geospatial reference points, municipal centers, and candidate site loader",
    },
    "reporting": {
        "tools": ["generate_landowner_brief"],
        "resources": [],
        "description": "Civic host pitch generation and 1-page HTML landowner reassuring brief",
    },
    "core.staging": {
        "tools": ["stage_offline_field_kit"],
        "resources": [],
        "description": "Offline region boundary expansion, tile estimation, and field-kit staging",
    },
    "core.tower_registry": {
        "tools": ["inspect_site_feasibility"],
        "resources": ["meshscout://sites/all"],
        "description": "Unified SQLite tower registry with spatial bounding-box indexing and approval friction tier sorting",
    },
    "core.composite_viewshed": {
        "tools": ["scout_repeater_sites"],
        "resources": ["meshscout://sites/all"],
        "description": "Multi-origin composite viewshed polygon union calculation, area estimation, and intersite backhaul link matrix",
    },
    "core.corridor": {
        "tools": ["evaluate_link_budget"],
        "resources": ["meshscout://sites/all"],
        "description": "Multi-hop linear backhaul corridor evaluation, cumulative distance, bottleneck link identification, and end-to-end RF feasibility",
    },
    "core.regulatory": {
        "tools": ["advise_eirp"],
        "resources": ["meshscout://regulatory/north-america"],
        "description": "Advisory EIRP power calculations, conducted limits, and Part 15 / RSS-247 regulatory rules",
    },
    "core.packs": {
        "tools": ["list_region_packs"],
        "resources": ["meshscout://packs/installed"],
        "description": "Regional tower data pack distribution, manifest verification, and lifecycle management",
    },
    "core.resilience": {
        "tools": ["evaluate_backbone_resilience"],
        "resources": [],
        "description": "Tarjan SPOF articulation/bridge analysis, standby relay healing ranker, and winter rollout BOM estimation",
    },
    "core.fabric": {
        "tools": ["plan_tiered_rf_fabric"],
        "resources": [],
        "description": "Two-tier directional trunk and backhaul-viable valley infill RF fabric planning with co-site desense evaluation",
    },
}


def verify_domain_mcp_coverage(
    server: Optional[MeshScoutMCPServer] = None,
) -> Tuple[bool, List[str]]:
    """Verify all mapped tools and resources exist in manifests and bind callable handlers."""
    srv = server or MeshScoutMCPServer()
    manifest_tool_names = {t["name"] for t in MCP_TOOLS_MANIFEST}
    manifest_resource_uris = {r["uri"] for r in MCP_RESOURCES_MANIFEST}
    issues: List[str] = []

    for domain_key, capability in DOMAIN_CAPABILITY_MAP.items():
        tools = capability.get("tools", [])
        resources = capability.get("resources", [])
        if not tools and not resources:
            issues.append(f"Domain '{domain_key}' specifies neither tools nor resources.")

        for tool_name in tools:
            if tool_name not in manifest_tool_names:
                issues.append(
                    f"Domain '{domain_key}' references tool '{tool_name}' which is missing from MCP_TOOLS_MANIFEST."
                )
            if tool_name not in srv._handlers:
                issues.append(
                    f"Domain '{domain_key}' references tool '{tool_name}' which has no handler registered in MeshScoutMCPServer."
                )
            elif not callable(srv._handlers.get(tool_name)):
                issues.append(
                    f"Domain '{domain_key}' references tool '{tool_name}' whose handler in MeshScoutMCPServer is not callable."
                )

        for resource_uri in resources:
            if resource_uri not in manifest_resource_uris:
                issues.append(
                    f"Domain '{domain_key}' references resource '{resource_uri}' which is missing from MCP_RESOURCES_MANIFEST."
                )
            content = _read_resource_content(resource_uri)
            if content is None or not content.strip():
                issues.append(
                    f"Domain '{domain_key}' references resource '{resource_uri}' which returned empty or invalid content."
                )

    return len(issues) == 0, issues


_FASTMCP_TOOL_FUNCTIONS: Tuple[Callable[..., Any], ...] = (
    scout_repeater_sites,
    evaluate_link_budget,
    inspect_site_feasibility,
    advise_node_role_and_airtime,
    recommend_backhaul_architecture,
    provision_node_radio,
    simulate_winter_solar_survival,
    analyze_mesh_coverage_gaps,
    calibrate_empirical_clutter,
    generate_landowner_brief,
    stage_offline_field_kit,
    manage_living_mesh_state,
    advise_eirp,
    list_region_packs,
    evaluate_backbone_resilience,
    plan_tiered_rf_fabric,
)

_FASTMCP_RESOURCE_SPECS: Tuple[Tuple[str, str], ...] = (
    ("meshscout://sites/all", "[]"),
    ("meshscout://presets/hardware", "{}"),
    ("meshscout://presets/protocols", "{}"),
    ("meshscout://state/living-mesh", "{}"),
    ("meshscout://fixtures/vt_counties", "{}"),
    ("meshscout://presets/site-architectures", "{}"),
    ("meshscout://regulatory/north-america", "{}"),
    ("meshscout://packs/installed", "[]"),
)


def _bind_fastmcp_resource(mcp: Any, uri: str, fallback: str) -> None:
    """Register a single JSON resource URI on a FastMCP instance."""

    @mcp.resource(uri, mime_type="application/json")
    def _resource_reader() -> str:
        return _read_resource_content(uri) or fallback


def _register_fastmcp_prompts(mcp: Any) -> None:
    """Register the three MeshScout tactical planning prompts on a FastMCP instance."""

    @mcp.prompt("design_regional_emergency_backbone")
    def prompt_design_backbone(
        region: str = "vt_chittenden",
        target_coverage: str = "0.90",
        max_repeaters: str = "5",
    ) -> str:
        res = _render_prompt(
            "design_regional_emergency_backbone",
            {"region": region, "target_coverage": target_coverage, "max_repeaters": max_repeaters},
        )
        return res[1] if res else ""

    @mcp.prompt("audit_channel_contention")
    def prompt_audit_channel(
        site_id: str = "VT-PEAK-01",
        exposed_population: str = "5000",
        protocol: str = "Meshtastic",
    ) -> str:
        res = _render_prompt(
            "audit_channel_contention",
            {"site_id": site_id, "exposed_population": exposed_population, "protocol": protocol},
        )
        return res[1] if res else ""

    @mcp.prompt("prepare_selectboard_pitch")
    def prompt_selectboard_pitch(
        site_id: str = "VT-PEAK-01",
        town_name: str = "Burlington",
        contact_org: str = "Vermont Community Emergency Mesh Initiative",
    ) -> str:
        res = _render_prompt(
            "prepare_selectboard_pitch",
            {"site_id": site_id, "town_name": town_name, "contact_org": contact_org},
        )
        return res[1] if res else ""


def create_fastmcp_app(host: str = "127.0.0.1", port: int = 8000) -> Any:
    """Create a FastMCP application instance if the `mcp` package is installed."""
    try:
        from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]
    except ImportError:
        return MeshScoutMCPServer()

    try:
        mcp = FastMCP("meshscout", host=host, port=port)
    except TypeError:
        mcp = FastMCP("meshscout")
        if hasattr(mcp, "settings"):
            mcp.settings.host = host
            mcp.settings.port = port

    for tool_fn in _FASTMCP_TOOL_FUNCTIONS:
        mcp.tool()(tool_fn)
    for uri, fallback in _FASTMCP_RESOURCE_SPECS:
        _bind_fastmcp_resource(mcp, uri, fallback)
    _register_fastmcp_prompts(mcp)
    return mcp
