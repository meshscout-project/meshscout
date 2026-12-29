"""FastAPI sub-router for telemetry cache nodes, packet ingestion, calibration, and MQTT gaps."""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Annotated, Any, Dict, List, Optional

from fastapi import APIRouter, Body, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, Field, model_validator

from meshscout.adapters.geodata import VERMONT_REFERENCE_TOWNS_DATA
from meshscout.adapters.meshcore import parse_meshcore_announces
from meshscout.adapters.mqtt import (
    DEFAULT_MQTT_FIXTURE_PATH,
    MQTTNodeTelemetry,
    _fuzz_coordinate,
    analyze_unobserved_areas,
    ingest_mqtt_packets,
    load_mqtt_fixture,
)
from meshscout.adapters.telemetry_cache import TelemetryNode, UnifiedTelemetryCache
from meshscout.core.contracts import Coordinate, RegionalBounds, SiteCandidate, SiteType
from meshscout.core.registry import LivingMeshRegistry
from meshscout.core.telemetry import calibrate_ground_truth_clutter, parse_wardrive_log
from meshscout.core.viewshed import _synthetic_vermont_elevation_fn
from meshscout.web.route_helpers import _node_to_site_candidate, close_resource_quietly
from meshscout.web.sites_routes import _require_request_auth

_local_telemetry_cache = threading.local()


class TelemetryCalibrateRequest(BaseModel):
    """Request payload for `POST /api/telemetry/calibrate`."""

    raw_log: str
    format_hint: str = "auto"
    transmitter_site_id: str


class TelemetryIngestRequest(BaseModel):
    """Request payload for `POST /api/telemetry/ingest`."""

    raw_data: str
    protocol: str = "meshtastic"
    apply_fuzz: bool = True


class MQTTGapAnalysisRequest(BaseModel):
    """Request payload for `POST /api/mqtt/gap-analysis`."""

    coverage_radius_km: float = 8.0
    use_fixture: bool = True
    raw_packets: Optional[str] = None
    distance_threshold_km: Optional[float] = None
    use_synthetic_fixture: Optional[bool] = None

    @model_validator(mode="after")
    def unify_aliases(self) -> MQTTGapAnalysisRequest:
        """Normalize legacy alias fields into canonical gap-analysis attributes."""
        if self.distance_threshold_km is not None:
            self.coverage_radius_km = self.distance_threshold_km
        if self.use_synthetic_fixture is not None:
            self.use_fixture = self.use_synthetic_fixture
        return self


class TelemetryNodesQuery(BaseModel):
    """Query parameters for `GET /api/telemetry/nodes`."""

    region: Optional[str] = "VT"
    protocol: Optional[str] = None
    buffer_km: float = 20.0
    min_lat: Optional[float] = None
    max_lat: Optional[float] = None
    min_lon: Optional[float] = None
    max_lon: Optional[float] = None
    limit: int = Field(default=500, ge=1, le=2000)


def _get_thread_local_telemetry_cache(target_app: FastAPI) -> UnifiedTelemetryCache:
    """Return or initialize a thread-local UnifiedTelemetryCache connection for target_app."""
    telem_db = getattr(target_app.state, "telemetry_db_path", None)
    if telem_db is None and hasattr(target_app.state, "telemetry_cache"):
        telem_db = str(target_app.state.telemetry_cache.db_path)
    cache_key = str(telem_db) if telem_db is not None else ""
    if cache_key == ":memory:" and hasattr(target_app.state, "telemetry_cache"):
        return target_app.state.telemetry_cache
    current_cache = getattr(_local_telemetry_cache, "cache", None)
    current_path = getattr(_local_telemetry_cache, "path", None)
    if current_cache is None or current_path != cache_key:
        close_resource_quietly(current_cache, "thread-local telemetry cache")
        cache_cls = getattr(target_app.state, "telemetry_cache_cls", UnifiedTelemetryCache)
        current_cache = cache_cls(db_path=telem_db)
        _local_telemetry_cache.cache = current_cache
        _local_telemetry_cache.path = cache_key
    return current_cache


def _resolve_calibration_transmitter(
    raw_site_id: str,
    registry: LivingMeshRegistry,
    fixture_lookup: Dict[str, SiteCandidate],
) -> SiteCandidate:
    """Resolve the wardrive transmitter `SiteCandidate` from registry, fixtures, or Mansfield."""
    sid = raw_site_id.strip()
    nodes_by_id = {n.site_id: n for n in registry.list_nodes()}
    if sid in nodes_by_id:
        return _node_to_site_candidate(nodes_by_id[sid], fixture_lookup)
    if sid in fixture_lookup:
        return fixture_lookup[sid]
    for k, cand in fixture_lookup.items():
        if k.lower() == sid.lower():
            return cand
    if sid.upper() in ("VT-MANS-01", "VT-MANSFIELD-01", "MANSFIELD"):
        return SiteCandidate(
            site_id="VT-MANS-01",
            name="Mount Mansfield Summit Ridge",
            location=Coordinate(lat=44.5437, lon=-72.8143, elevation_m=1339.0),
            site_type=SiteType.MOUNTAIN_PEAK,
            mast_height_m=10.0,
        )
    raise HTTPException(
        status_code=404, detail=f"Transmitter site '{raw_site_id}' not found."
    )


def calibrate_telemetry_endpoint(
    request: Request, req: TelemetryCalibrateRequest
) -> Dict[str, Any]:
    """Calibrate ground-truth clutter loss against a wardrive telemetry log."""
    parse_res = parse_wardrive_log(req.raw_log, format_hint=req.format_hint)
    if not parse_res.ok or not parse_res.value:
        detail = parse_res.error.message if parse_res.error else "Failed to parse wardrive log"
        raise HTTPException(status_code=400, detail=detail)

    site = _resolve_calibration_transmitter(
        req.transmitter_site_id,
        request.app.state.registry,
        request.app.state.fixture_lookup,
    )
    calib_res = calibrate_ground_truth_clutter(
        packets=parse_res.value,
        transmitter_site=site,
        elevation_fn=_synthetic_vermont_elevation_fn,
    )
    if not calib_res.ok or calib_res.value is None:
        detail = calib_res.error.message if calib_res.error else "Calibration failed"
        raise HTTPException(status_code=400, detail=detail)
    return {"ok": True, "calibration": calib_res.value.model_dump(mode="json")}


def get_telemetry_sample_endpoint() -> Dict[str, Any]:
    """Return the bundled sample wardriving telemetry JSON payload."""
    sample_path = (
        Path(__file__).resolve().parent.parent.parent.parent
        / "fixtures"
        / "wardriving_sample.json"
    )
    raw_text = sample_path.read_text(encoding="utf-8") if sample_path.exists() else "[]"
    return {"ok": True, "filename": "wardriving_sample.json", "sample": raw_text}


def post_mqtt_gap_analysis_endpoint(
    request: Request,
    body: Optional[MQTTGapAnalysisRequest] = Body(default=None),
) -> Dict[str, Any]:
    """Identify unobserved reference towns and high-site infill candidates from MQTT packets."""
    req = body or MQTTGapAnalysisRequest()
    heard_nodes: List[MQTTNodeTelemetry] = []
    if req.raw_packets:
        ingest_res = ingest_mqtt_packets(req.raw_packets, apply_privacy_fuzz=True)
        if not ingest_res.ok or ingest_res.value is None:
            detail = (
                ingest_res.error.message if ingest_res.error else "Packet parsing error"
            )
            raise HTTPException(status_code=400, detail=detail)
        heard_nodes = ingest_res.value
    elif req.use_fixture:
        fix_res = load_mqtt_fixture(DEFAULT_MQTT_FIXTURE_PATH)
        if fix_res.ok and fix_res.value:
            heard_nodes = fix_res.value

    report_res = analyze_unobserved_areas(
        heard_nodes=heard_nodes,
        registry_active_nodes=request.app.state.registry.list_nodes(),
        candidate_sites=list(request.app.state.fixture_lookup.values()),
        reference_towns=VERMONT_REFERENCE_TOWNS_DATA,
        coverage_radius_km=req.coverage_radius_km,
    )
    if not report_res.ok or report_res.value is None:
        detail = report_res.error.message if report_res.error else "Gap analysis failed"
        raise HTTPException(status_code=400, detail=detail)
    return {"ok": True, "report": report_res.value.model_dump(mode="json")}


def get_telemetry_nodes_endpoint(
    request: Request,
    query: Annotated[TelemetryNodesQuery, Query()],
) -> Dict[str, Any]:
    """Query active and cached telemetry nodes filtered by regional bounds or bounding box."""
    cache = _get_thread_local_telemetry_cache(request.app)
    if query.min_lat is not None and query.max_lat is not None:
        bounds = RegionalBounds(
            name="bbox",
            min_lat=query.min_lat,
            max_lat=query.max_lat,
            min_lon=query.min_lon if query.min_lon is not None else -180.0,
            max_lon=query.max_lon if query.max_lon is not None else 180.0,
        )
        nodes = cache.query_nodes(bounds=bounds, protocol=query.protocol, limit=query.limit)
        counts = cache.count_nodes_by_protocol(bounds=bounds)
    else:
        nodes = cache.query_nodes(
            state_code=query.region,
            buffer_km=query.buffer_km,
            protocol=query.protocol,
            limit=query.limit,
        )
        counts = cache.count_nodes_by_protocol(
            state_code=query.region, buffer_km=query.buffer_km
        )
    return {
        "ok": True,
        "region": query.region,
        "buffer_km": query.buffer_km,
        "count": len(nodes),
        "counts_by_protocol": counts,
        "nodes": [n.model_dump(mode="json") for n in nodes],
    }


def _parse_ingested_telemetry_nodes(req: TelemetryIngestRequest) -> List[TelemetryNode]:
    """Parse Meshtastic MQTT packets or MeshCore announces into `TelemetryNode` items."""
    proto = req.protocol.strip().lower()
    if proto == "meshtastic":
        res = ingest_mqtt_packets(req.raw_data, apply_privacy_fuzz=req.apply_fuzz)
        if not res.ok:
            detail = res.error.message if res.error else "Invalid meshtastic packet stream"
            raise HTTPException(status_code=400, detail=detail)
        return [
            TelemetryNode(
                node_id=rec.node_id,
                protocol="meshtastic",
                short_name=rec.short_name,
                long_name=rec.long_name,
                coordinate=rec.coordinate,
                snr_db=rec.snr_db,
                rssi_dbm=rec.rssi_dbm,
                channel=rec.channel,
                last_heard_iso=rec.last_heard_iso,
                is_synthetic=rec.is_synthetic,
            )
            for rec in (res.value or [])
        ]
    if proto == "meshcore":
        nodes = parse_meshcore_announces(req.raw_data)
        if req.apply_fuzz:
            for node in nodes:
                node.coordinate = _fuzz_coordinate(node.coordinate)
        return nodes
    raise HTTPException(
        status_code=400,
        detail=f"Unsupported protocol '{req.protocol}'. Must be 'meshtastic' or 'meshcore'.",
    )


def ingest_telemetry_endpoint(
    request: Request,
    req: TelemetryIngestRequest = Body(...),
) -> Dict[str, Any]:
    """Ingest live telemetry packets from Meshtastic MQTT or MeshCore / Reticulum announces."""
    _require_request_auth(request)
    telemetry_nodes = _parse_ingested_telemetry_nodes(req)
    cache = _get_thread_local_telemetry_cache(request.app)
    count = cache.bulk_upsert_nodes(telemetry_nodes)
    return {"ok": True, "ingested_count": count}


def build_telemetry_router() -> APIRouter:
    """Create the FastAPI APIRouter for telemetry queries, ingestion, calibration, and MQTT gaps."""
    sub_router = APIRouter()
    sub_router.add_api_route(
        "/api/telemetry/calibrate", calibrate_telemetry_endpoint, methods=["POST"]
    )
    sub_router.add_api_route(
        "/api/telemetry/sample", get_telemetry_sample_endpoint, methods=["GET"]
    )
    sub_router.add_api_route(
        "/api/mqtt/gap-analysis", post_mqtt_gap_analysis_endpoint, methods=["POST"]
    )
    sub_router.add_api_route(
        "/api/telemetry/nodes", get_telemetry_nodes_endpoint, methods=["GET"]
    )
    sub_router.add_api_route(
        "/api/telemetry/ingest", ingest_telemetry_endpoint, methods=["POST"]
    )
    return sub_router
