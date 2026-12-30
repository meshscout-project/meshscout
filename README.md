# MeshScout

[![Test Suite](https://github.com/meshscout-project/meshscout/actions/workflows/test.yml/badge.svg)](https://github.com/meshscout-project/meshscout/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/MIT)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12-blue)](https://www.python.org/downloads/)

MeshScout is an offline-first tower catalog, line-of-sight analyzer, and network planner for LoRa, Meshtastic, and MeshCore radios.
It evaluates terrain clearance, flags one-way alligator links, stages airgap field kits, and runs locally without cloud GIS accounts.

![MeshScout Interactive Web Workbench](assets/meshscout-workbench.png)

## Core Use Cases

Community radio builders need repeatable propagation math before climbing towers or buying hardware.
MeshScout solves four daily planning workflows locally:

- **Community and Emergency Backbones**: Scores peaks, water towers, and civic masts for bidirectional valley coverage across 65 North American jurisdictions.
- **Alligator-Link Auditing**: Flags repeaters whose strong downlink reaches pocket radios too weak to answer (`hear_only_alligator`).
- **Airgap Field-Kit Staging**: Downloads SHA-256 verified SQLite tower packs with R*Tree indexes for offline disaster planning.
- **AI Agent MCP Planning**: Exposes a JSON-RPC 2.0 MCP server so AI assistants run link budgets and draft landowner briefs.

## Web Workbench Visual Tour

The v2 workbench pairs a full-bleed topographic map with a calm 48px navigation rail and zero pinned sidebars.
It uses local hermetic fonts, inline SVG icons, and a dual Light and Dark Signal Copper OKLCH palette.

| View | Preview |
| --- | --- |
| **Airgap Dark Mode (2D DEM Contours)** | ![MeshScout Dark Offline Topographic Map](assets/meshscout-offline-dark.png) |
| **Field Ops (Packs & Attribution)** | ![MeshScout Field Ops Packs and Attribution](assets/meshscout-field-ops.png) |
| **Mobile Responsive (`390x844`)** | ![MeshScout Mobile Responsive Workbench](assets/meshscout-mobile.png) |

Key workbench capabilities:

- **Four Modes and Eight Workflows**: Organizes *Plan & Link*, *Optimize & Fabric*, *Live Mesh*, and *Field Ops* into focused drawers.
- **Symmetric Fresnel Drawer**: Expands the bottom link pill into a 3-column Terrain and 60% Fresnel SVG profile with live hover scrub.
- **Online-First Topo with Offline Fallback**: Probes OpenTopoMap (`referrerPolicy="no-referrer"`) and switches to offline 2D DEM contours within 1.5 seconds.
- **Explicit Airgap Toggle**: Locks the map to local vector boundaries and 2D contour relief with zero external tile requests.
- **Multi-Region Decluttering**: Clusters dense tower markers and resolves screen-space collisions across downloaded region packs, summits, and towns.
- **Keyboard Shortcuts**: Supports `1`-`4` for modes, `F` for Fresnel drawer, `L` for layers, `T` for theme, and `Esc` to dismiss.

## Quick Start

Install MeshScout with web workbench and test dependencies:

```bash
git clone https://github.com/meshscout-project/meshscout.git
cd meshscout
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -e ".[web,dev]"
```

Launch the local workbench on `http://127.0.0.1:8080`:

```bash
meshscout serve --host 127.0.0.1 --port 8080
```

For rootless Docker Compose hosting behind HTTPS, follow [docs/deployment.md](docs/deployment.md).

## CLI and Dual-Mode RF Engine

MeshScout separates symmetric infrastructure links from asymmetric handheld reachability through two evaluation modes.

- **Backhaul Mode (`--mode backhaul`)**: Models repeater-to-repeater paths and enforces `0.0` dB client clutter loss.
- **Client Mode (`--mode client`)**: Applies body, vehicle, or indoor clutter penalties from `CLIENT_ENVIRONMENT_PROFILES`.
- **Alligator Detection**: Compares downlink and uplink margins to separate `two_way` links from `hear_only_alligator` links.
- **Directional Patterns**: Applies boresight azimuth, beamwidth, downtilt, and front-to-back attenuation from `AntennaPattern`.
- **Two-Tier Fabric Planning**: Routes valley infill nodes to trunk backhaul and checks co-site desense in `core/fabric.py`.

Common CLI commands:

```bash
# List jurisdictions and installed regional tower packs
meshscout regions list --country US
meshscout packs list

# Download and verify regional tower packs
meshscout packs install VT NH NY CA_QC

# Ingest raw FCC ASR or Canadian ISED SMS archives
meshscout towers ingest fcc_asr --input data/fcc.zip --region VT
meshscout towers ingest ised_sms --input data/ised.csv --region CA_QC

# Evaluate an asymmetric repeater-to-handheld client link budget
meshscout link --source 44.5437,-72.8143,1339.0 --target 44.4900,-73.1100,105.0 --mode client --client-env INDOOR_WINDOW

# Evaluate an infrastructure backhaul link budget
meshscout link --source 44.5437,-72.8143,1339.0 --target 44.3154,-72.8868,1244.0 --mode backhaul

# Rank two-way repeaters ahead of alligator links from a client coordinate
meshscout reach --lat 44.4900 --lon -73.1100 --client-preset SENSECAP_T1000E --client-env BODY_WORN_POCKET --json

# Start the MCP server over stdio or HTTP SSE
meshscout mcp --transport stdio
meshscout mcp --transport sse --host 127.0.0.1 --port 8000
```

Multi-hop corridor checks score per-site hardware presets in both directions and track the worst hop margin.
Directional composite viewsheds compute `downlink`, `uplink`, and `two_way` footprints alongside inter-site backhaul links.
Regulatory checks enforce EIRP limits for FCC Part 15.247, ISED RSS-247, ETSI EN 300 220, and ACMA LIPD.

## Model Context Protocol (MCP) Interface

MeshScout exposes a JSON-RPC 2.0 MCP server over `stdio` and `sse` transports (see [docs/mcp_clients.md](docs/mcp_clients.md)):

- **16 Tools**: `scout_repeater_sites`, `evaluate_link_budget`, `inspect_site_feasibility`, `advise_node_role_and_airtime`, `recommend_backhaul_architecture`, `provision_node_radio`, `simulate_winter_solar_survival`, `analyze_mesh_coverage_gaps`, `calibrate_empirical_clutter`, `generate_landowner_brief`, `stage_offline_field_kit`, `manage_living_mesh_state`, `advise_eirp`, `list_region_packs`, `evaluate_backbone_resilience`, `plan_tiered_rf_fabric`.
- **8 Resources**: `meshscout://sites/all`, `meshscout://presets/hardware`, `meshscout://presets/protocols`, `meshscout://state/living-mesh`, `meshscout://fixtures/vt_counties`, `meshscout://presets/site-architectures`, `meshscout://regulatory/north-america`, `meshscout://packs/installed`.
- **3 Prompts**: `design_regional_emergency_backbone`, `audit_channel_contention`, `prepare_selectboard_pitch`.

## Architecture: Functional Core and Imperative Shell

MeshScout enforces Functional Core and Imperative Shell separation across every package.
Propagation, optimization, and scoring routines execute without file or network I/O.
Modules exchange frozen Pydantic v2 contracts and `Result[T]` containers in WGS84 (`EPSG:4326`) coordinates.

### Functional Core (`meshscout.core`)

- `contracts.py`: Defines `Coordinate`, `SiteCandidate`, `RadioConfig`, `AntennaPattern`, `RadioInterfaceSpec`, `MultiInterfaceSiteProfile`, and `Result[T]`.
- `fresnel.py`: Computes First Fresnel Zone clearance and Earth curvature bulge under `k=4/3` refraction.
- `itm.py`: Implements Longley-Rice ITM terrain profiling and Bullington knife-edge diffraction (`ITU-R P.526`).
- `viewshed.py`: Evaluates radial viewsheds across target grids without external GIS libraries.
- `optimizer.py`: Solves weighted minimum set-cover to minimize repeater deployment count and cost.
- `scorer.py`: Scores civic access viability and flags 850-940 MHz front-end LNA overload requiring cavity filters.
- `presets.py`: Provides Meshtastic, MeshCore, Reticulum, `GenericLoRa`, hardware, foliage, and antenna pattern presets.
- `registry.py`: Manages the SQLite WAL `LivingMeshRegistry`, saved home coordinates, and 360-degree reach reports.
- `tower_registry.py`: Versioned SQLite spatial index (`SCHEMA_VERSION = 2`) with `towers_rtree` and zoom-adaptive decimation.
- `regulatory.py`: Checks EIRP limits across FCC Part 15.247, ISED RSS-247, ETSI EN 300 220, and ACMA LIPD.
- `packs.py`: Handles pack export, reference-counted installs, SHA-256 verification, and manifest parsing.
- `solar.py`: Simulates winter peak sun hours, sub-zero BMS lockouts, and LTO versus LiFePO4 battery survival.
- `telemetry.py`: Parses wardriving CSV/JSON packets and calibrates empirical clutter loss against propagation models.
- `archetypes.py`: Defines deployment archetypes and cross-protocol split-horizon rules.
- `composite_viewshed.py`: Computes multi-origin viewshed polygon unions, area estimates, and backhaul matrices.
- `corridor.py`: Evaluates multi-hop linear corridors, cumulative distances, and bottleneck links.
- `staging.py`: Estimates offline region bounds, DEM tiles, and USB field-kit storage footprints.
- `resilience.py`: Runs Tarjan single-point-of-failure checks, healing relay ranking, and rollout BOM pricing.
- `fabric.py`: Plans two-tier valley-to-trunk fabrics, directional downtilt, and co-site desense checks.

### Adapters and Web Workbench (`meshscout.adapters`, `meshscout.web`)

- `regions.py`: Catalogs 65 North American jurisdictions (50 US states, DC, PR, and 13 Canadian provinces and territories).
- `elevation.py`: Samples local USGS 3DEP GeoTIFF rasters with synthetic regional terrain fallback.
- `source_fetch.py` and `tower_ingest.py`: Streaming ingest pipeline driven by `sources.json` for FCC, ISED, and civic datasets.
- `pack_client.py` and `pack_builder.py`: HTTPS pack download client and CI archive builder.
- `vt_vcgi.py` and `vt_counties.py`: Vermont VCGI structures and offline county fixture bounds.
- `generic_osm.py`: Parses offline Overpass JSON fixtures for masts, water towers, and silos.
- `fcc_asr.py`, `fcc_asr_bulk.py`, and `ised_sms.py`: Bulk parsers for US FCC ASR and Canadian ISED SMS tower registries.
- `_fcc_row_parser.py`, `_ised_row_parser.py`, `_mqtt_packet_parser.py`, and `_civic_feature_parser.py`: Streaming row and packet parsers.
- `geocoder.py`: Resolves towns, ZIP codes, and Maidenhead grids with optional 200-meter privacy fuzzing.
- `reporting.py`: Exports GeoJSON, Markdown dossiers, 1-page landowner briefs, and portable HTML reports.
- `web/app.py`: Serves the FastAPI backend across six sub-routers: `sites_routes.py`, `rf_routes.py`, `telemetry_routes.py`, `packs_stage_routes.py`, `regulatory_routes.py`, and `resilience_routes.py`.
- `web/static/modules/`: Seventeen zero-build ES modules power the v2 workbench without bundlers or external CDNs.
  - Core and layout: `api.js`, `state.js`, `dom.js`, `icons.js`, `rf_format.js`, `chrome_header.js`, `chrome_rail.js`.
  - Mapping and profiles: `map_engine.js`, `declutter.js`, `topo_contours.js`, `fresnel_drawer.js`, `fresnel_svg.js`, `topology_svg.js`.
  - Workflow panels: `panel_plan.js`, `panel_optimize.js`, `panel_live.js`, `panel_field.js`.

## Deployment Modes, Privacy, and Security Boundaries

MeshScout enforces strict runtime and browser boundaries for offline desks and shared club portals (see [docs/deployment.md](docs/deployment.md)):

- **Desktop Offline Mode (`127.0.0.1`)**: Stores state in `~/.meshscout/mesh_state.db`. Enforces `Host` and `Origin` checks, path containment, and request size caps.
- **Hosted Community Mode (`MESHSCOUT_HOSTED_MODE=1`)**: Permits public read-only RF queries. Mutating routes require `MESHSCOUT_CLUB_TOKEN` via `X-Club-Token` or Bearer auth.
- **Zero-`innerHTML` Frontend CSP**: First-party ES modules ban `innerHTML`, `outerHTML`, `insertAdjacentHTML`, inline handlers, and `eval` under strict `script-src 'self'`.
- **Map Tile Privacy Boundary**: Online OpenTopoMap requests send `referrerPolicy="no-referrer"`. Offline vector plus 2D DEM contour fallback activates automatically after 1.5 seconds or immediately via the Airgap toggle.
- **Pack and Feed Guards**: `PackClient` enforces HTTPS origins, redirect validation, zip-slip protection, and byte ceilings alongside bounded MQTT ingestion.

## Regional Tower Packs Pipeline

Offline tower packs cover 65 North American jurisdictions: 50 US states, DC, PR, and 13 Canadian provinces and territories.
Each `.sqlite.gz` archive ships a standalone SQLite database with an R*Tree index (`towers_rtree`).

### Upstream Datasets

1. **FCC Antenna Structure Registration (ASR)**: Streams `RA.dat`, `CO.dat`, and `EN.dat` from `r_tower.zip` and keeps structures taller than 15 meters AGL.
2. **Canadian ISED SMS / TAFL**: Parses 61-column `TAFL_LTAF.zip` records and collapses co-located transmitters within 1 arcsecond.
3. **OpenStreetMap Civic High Sites**: Queries water towers, fire lookouts, masts, and silos via Overpass QL with 50-meter suppression against FCC and ISED towers.

### Release Integrity and Management

- **Monthly CI Builds**: GitHub Actions (`build-region-packs.yml`) checks row counts against `data/pack_floors.json` before publishing to GitHub Releases.
- **SHA-256 Verification**: `PackClient` validates HTTPS origins, verifies SHA-256 digests, and installs packs atomically.
- **Workbench Management**: Open *Field Ops* -> *Packs & Field Kit* to browse packs, inspect attribution, and fit viewports.
- **CLI Management**: Run `meshscout packs list`, `meshscout packs install <REGIONS...>`, and `meshscout packs remove <REGIONS...>`.

## Data Licensing and Attribution

MeshScout aggregates open and public-domain datasets under their upstream licenses:

- **FCC ASR**: United States Government work in the public domain.
- **Canadian ISED TAFL**: Licensed under the Open Government Licence - Canada.
- **OpenStreetMap High Sites**: Data copyright OpenStreetMap contributors under ODbL 1.0. Attribution badges display in the workbench when civic sites load.
- **OpenTopoMap**: Online topographic raster tiles licensed under CC-BY-SA.

## Intellectual Lineage and Provenance

MeshScout was built with [StigmeRig](https://github.com/stigmerig-project/stigmerig), a local-first multi-agent coordination engine.
Key architectural patterns trace back to four foundations:

- **Stigmergic Coordination**: Pierre-Paul Grasse's formulation of indirect coordination through shared environmental state.
- **Task Queue Architecture**: The Open Engine pattern popularized by Nate B Jones.
- **Swarm Topologies**: OpenRig research from Marcus Schwarz (`@mvschwarz`) and Mike (`@FeralMachine`).
- **Context Boundaries**: Jake Van Clief's Interpretable Context Model (ICM).

## Development and Verification

Run the Python suite, coverage gate, Node 24 frontend security tests, and README parity check before opening pull requests:

```bash
# Fast parallel Python test suite
pytest tests -n auto --timeout=60 -q

# Coverage floor (>= 85%)
python scripts/check_coverage.py --min-pct 85.0 --pytest-args tests -q

# Node 24 static security and Core-4 module tests
node --test tests/test_v2_security_and_core.mjs

# Verify README scorecard parity against live MCP and region catalogs
python scripts/check_scorecard_parity.py

# Static type and lint checks
python scripts/check_types_and_lint.py
```

AI coding agents coordinating through StigmeRig follow [AGENTS.md](AGENTS.md):

```bash
stigmerig guide --tier L1
stigmerig install --pack all --apply
stigmerig init --check
stigmerig traps scan . --baseline stigmerig.traps.baseline.json
stigmerig secrets scan --staged
```
