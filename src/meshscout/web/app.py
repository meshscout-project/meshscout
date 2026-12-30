"""Cloud-Ready FastAPI Web Workbench & REST API for MeshScout.

Provides an interactive local and container-ready web application for Vermont and
New England LoRa (Meshtastic / MeshCore) community mesh planning, backed by
`LivingMeshRegistry` (`mesh_state.db`).
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3
import threading
from typing import Any, AsyncIterator, Dict, Optional, Tuple
import urllib.parse

from fastapi import APIRouter, Body, FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from meshscout import __version__
from meshscout.adapters.civic_highsites import load_civic_highsites
from meshscout.adapters.fcc_asr_bulk import (
    classify_tower_ownership,
    parse_fcc_asr_bulk,
)
from meshscout.adapters.geocoder import PrivacyGeocoder, to_maidenhead
from meshscout.adapters.regions import load_state_candidates
from meshscout.adapters.telemetry_cache import UnifiedTelemetryCache
from meshscout.adapters.vt_counties import load_county_candidates
from meshscout.commands import load_regional_fixtures
from meshscout.core.contracts import Coordinate, SiteCandidate, SiteType
from meshscout.core.registry import LivingMeshRegistry
from meshscout.core.tower_registry import UnifiedTowerRegistry, resolve_friction_tier
from meshscout.web.packs_stage_routes import (
    InstallPacksRequest,
    StageFieldKitRequest,
    TowerIngestRequest,
    build_packs_stage_router,
)
from meshscout.web.regulatory_routes import build_regulatory_router
from meshscout.web.resilience_routes import build_resilience_router
from meshscout.web.rf_routes import (
    AdvisorBackhaulRequest,
    AdvisorRoleAirtimeRequest,
    CompositeViewshedRequest,
    CorridorEvaluationRequest,
    EvaluateLinkRequest,
    HomeCheckRequest,
    LinkEvaluationRequest,
    MeshRouteRequest,
    OptimizeBackboneRequest,
    ProvisionSiteRequest,
    SolarAutonomyRequest,
    SolarSimulateRequest,
    ViewshedRequest,
    _get_viewshed_semaphore,
    build_rf_router,
)
from meshscout.web.route_helpers import close_app_state_resources, seed_fcc_asr_fixtures
from meshscout.web.sites_routes import (
    CommunityProposalRequest,
    CountySwitchRequest,
    CustomSiteRequest,
    GeocodeRequest,
    LandownerReportRequest,
    PromotePinRequest,
    RegionSwitchRequest,
    SampleElevationRequest,
    SiteStatusUpdateRequest,
    _enrich_node_dict,
    _fallback_portable_workbench_html,
    _get_thread_local_tower_registry,
    _local_tower_registry,
    _lookup_site_candidate,
    _require_coordinator_auth,
    _verify_coordinator_auth_headers,
    build_sites_router,
    update_workspace_state_impl,
)
from meshscout.web.telemetry_routes import (
    MQTTGapAnalysisRequest,
    TelemetryCalibrateRequest,
    TelemetryIngestRequest,
    _get_thread_local_telemetry_cache,
    _local_telemetry_cache,
    build_telemetry_router,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
_LOCAL_ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "testserver"})
_DEFAULT_PARSE_FCC_ASR_BULK = parse_fcc_asr_bulk
_CSP_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "font-src 'self'; img-src 'self' data: https://*.tile.openstreetmap.org https://*.tile.opentopomap.org; "
    "connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'"
)


def _apply_security_and_cache_headers(request: Request, response: Any) -> Any:
    """Attach strict CSP/browser hardening headers and cache policies for fonts/vendor/modules."""
    response.headers.setdefault("Content-Security-Policy", _CSP_POLICY)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    path = request.url.path
    immutable_prefixes = (
        "/static/fonts/",
        "/static/vendor/",
        "/static_v2/fonts/",
        "/static_v2/vendor/",
    )
    if path.startswith(immutable_prefixes):
        response.headers.setdefault("Cache-Control", "public, max-age=86400, immutable")
    elif path in ("/", "/v2") or path.startswith("/static/") or path.startswith("/static_v2/"):
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


@dataclass(frozen=True)
class WebStartupConfig:
    """Normalized startup configuration passed into app state initialization."""

    db_path: Optional[Path | str]
    tower_db_path: Optional[Path | str]
    telemetry_db_path: Optional[Path | str]
    is_hosted: bool
    expected_token: str
    tiles_dir: Optional[Path | str]


def _ensure_default_summit_fixtures(lookup: Dict[str, SiteCandidate]) -> None:
    """Ensure fallback Mount Mansfield and Bolton Mountain peaks exist in `lookup`."""
    defaults = (
        ("VT-MANS-01", "Mount Mansfield Summit Ridge", 44.5437, -72.8143, 1339.0, 10.0),
        ("VT-CHIT-MANS-01", "Mount Mansfield Summit", 44.5437, -72.8143, 1339.0, 15.0),
        ("VT-CHIT-BOLT-01", "Bolton Mountain Peak", 44.4285, -72.8550, 1123.0, 15.0),
    )
    for sid, name, lat, lon, elev, mast in defaults:
        if sid not in lookup:
            lookup[sid] = SiteCandidate(
                site_id=sid,
                name=name,
                location=Coordinate(lat=lat, lon=lon, elevation_m=elev),
                site_type=SiteType.MOUNTAIN_PEAK,
                mast_height_m=mast,
            )


def _build_fixture_candidate_map() -> Dict[str, SiteCandidate]:
    """Load all bundled regional fixtures into a lookup map keyed by site_id."""
    lookup: Dict[str, SiteCandidate] = {}
    for reg_key in ("vt_statewide", "vt_chittenden"):
        _, candidates = load_regional_fixtures(reg_key)
        for cand in candidates:
            lookup[cand.site_id] = cand

    all_res = load_county_candidates("all")
    if all_res.ok and all_res.value:
        for cand in all_res.value:
            lookup[cand.site_id] = cand

    for st in ("NH", "NY", "CA_QC", "ME"):
        st_res = load_state_candidates(st)
        if st_res.ok and st_res.value:
            for cand in st_res.value:
                lookup[cand.site_id] = cand

    _ensure_default_summit_fixtures(lookup)
    return lookup


def _check_content_length_guard(
    request: Request, max_body_bytes: int
) -> Optional[JSONResponse]:
    """Validate bounded non-negative Content-Length header when present."""
    content_len_raw = request.headers.get("content-length")
    if content_len_raw is None:
        return None
    try:
        content_len = int(content_len_raw)
    except ValueError:
        return JSONResponse({"detail": "Invalid Content-Length header."}, status_code=400)
    if content_len < 0:
        return JSONResponse({"detail": "Invalid Content-Length header."}, status_code=400)
    if content_len > max_body_bytes:
        return JSONResponse({"detail": "Request payload too large."}, status_code=413)
    return None


def _validate_local_request_guards(
    request: Request, is_hosted: bool, max_body_bytes: int = 10_485_760
) -> Optional[JSONResponse]:
    """Enforce bounded Content-Length and loopback Host/Origin checks in local mode."""
    len_err = _check_content_length_guard(request, max_body_bytes)
    if len_err is not None or is_hosted:
        return len_err

    host_hdr = request.headers.get("host")
    if host_hdr:
        host_name = (urllib.parse.urlparse(f"http://{host_hdr}").hostname or "").lower()
        if host_name not in _LOCAL_ALLOWED_HOSTS:
            return JSONResponse({"detail": "Invalid Host header."}, status_code=400)

    if request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
        for hdr in ("origin", "referer"):
            hdr_val = request.headers.get(hdr)
            if hdr_val:
                hdr_host = (urllib.parse.urlparse(hdr_val).hostname or "").lower()
                if hdr_host not in _LOCAL_ALLOWED_HOSTS:
                    return JSONResponse(
                        {"detail": "Cross-origin request forbidden."}, status_code=403
                    )
    return None


def _seed_startup_fcc_towers(tower_registry: UnifiedTowerRegistry) -> None:
    """Seed bundled FCC ASR commercial towers while honoring module monkeypatches."""
    if len(tower_registry.query_towers(site_types=[SiteType.COMMUNICATIONS_TOWER], limit=1)) > 0:
        return
    if parse_fcc_asr_bulk is _DEFAULT_PARSE_FCC_ASR_BULK:
        seed_fcc_asr_fixtures(tower_registry, Path(__file__))
        return
    try:
        resolved = Path(__file__).resolve()
        fcc_fixture = resolved.parent.parent.parent.parent / "fixtures" / "fcc_asr_vt_sample.dat"
        if not fcc_fixture.exists():
            fcc_fixture = resolved.parent.parent.parent / "fixtures" / "fcc_asr_vt_sample.dat"
        if not fcc_fixture.exists():
            return
        for cand in parse_fcc_asr_bulk(fcc_fixture):
            cat = classify_tower_ownership(cand.name, cand.notes or "")
            tower_registry.upsert_tower(
                cand,
                owner=cand.name.split(" - ")[0] if " - " in cand.name else "Commercial",
                owner_category=cat,
                source_dataset="fcc_asr",
                friction_tier=resolve_friction_tier(cand.site_type, cat),
            )
    except (OSError, ValueError, sqlite3.Error):
        return


def _init_tower_registry(
    db_path: Optional[Path | str], tower_db_path: Optional[Path | str]
) -> UnifiedTowerRegistry:
    """Create and seed the UnifiedTowerRegistry with FCC ASR and civic high-sites."""
    if tower_db_path is not None:
        effective_tower_db: Optional[Path | str] = tower_db_path
    elif db_path is not None:
        effective_tower_db = Path(db_path).parent / "towers.db"
    else:
        effective_tower_db = None

    tower_registry = UnifiedTowerRegistry(db_path=effective_tower_db)
    _seed_startup_fcc_towers(tower_registry)

    has_any = len(tower_registry.query_towers(limit=1)) > 0
    has_civic = (
        len(
            tower_registry.query_towers(
                site_types=[SiteType.WATER_TOWER, SiteType.FIRE_LOOKOUT], limit=1
            )
        )
        > 0
    )
    if not has_any or not has_civic:
        for cand in load_civic_highsites():
            cat = "agricultural" if cand.site_type == SiteType.SILO else "civic_public_safety"
            tower_registry.upsert_tower(
                cand,
                owner="Civic/Public",
                owner_category=cat,
                source_dataset="civic",
                friction_tier=resolve_friction_tier(cand.site_type, cat),
            )
    return tower_registry


def _init_telemetry_cache(
    telemetry_db_path: Optional[Path | str],
) -> Tuple[UnifiedTelemetryCache, Path | str]:
    """Create and seed the UnifiedTelemetryCache for startup."""
    if telemetry_db_path:
        effective: Path | str = (
            ":memory:" if str(telemetry_db_path) == ":memory:" else Path(telemetry_db_path)
        )
    else:
        effective = Path.home() / ".meshscout" / "telemetry_cache.db"

    telemetry_cache = UnifiedTelemetryCache(db_path=effective)
    counts = telemetry_cache.count_nodes_by_protocol()
    if not counts or sum(counts.values()) == 0:
        telemetry_cache.seed_from_sample_fixture()
    return telemetry_cache, effective


def _populate_app_state(target_app: FastAPI, cfg: WebStartupConfig) -> None:
    """Initialize databases, caches, geocoder, and configuration on `target_app.state`."""
    registry = LivingMeshRegistry(db_path=cfg.db_path)
    fixture_lookup = _build_fixture_candidate_map()
    _, initial_candidates = load_regional_fixtures("vt_chittenden")
    registry.seed_candidates(initial_candidates)

    tower_registry = _init_tower_registry(cfg.db_path, cfg.tower_db_path)
    telemetry_cache, effective_telem_db = _init_telemetry_cache(cfg.telemetry_db_path)

    target_app.state.db_path = cfg.db_path
    target_app.state.registry = registry
    target_app.state.tower_registry = tower_registry
    target_app.state.tower_db_path = str(tower_registry.db_path)
    target_app.state.telemetry_cache = telemetry_cache
    target_app.state.telemetry_cache_cls = UnifiedTelemetryCache
    target_app.state.telemetry_db_path = str(effective_telem_db)
    target_app.state.geocoder = PrivacyGeocoder(cache_db_path=registry.db_path, no_delay=True)
    target_app.state.fixture_lookup = fixture_lookup
    target_app.state.load_regional_fixtures = load_regional_fixtures
    target_app.state.hosted_mode = cfg.is_hosted
    target_app.state.club_token = cfg.expected_token
    target_app.state.tiles_dir = Path(cfg.tiles_dir) if cfg.tiles_dir is not None else None
    target_app.state.tile_readers = {}
    target_app.state.allowed_stage_roots = (
        [Path(cfg.db_path).resolve().parent]
        if (cfg.db_path is not None and str(cfg.db_path) != ":memory:" and not cfg.is_hosted)
        else []
    )


@contextlib.asynccontextmanager
async def _app_lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
    """Ensure SQLite registries, caches, and MBTiles handles close on shutdown."""
    yield
    close_app_state_resources(app_instance.state)


def serve_index_endpoint() -> HTMLResponse:
    """Serve the primary Workbench single-page HTML bundle."""
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        return HTMLResponse(
            content="<h1>MeshScout Workbench</h1><p>Static UI bundle not found.</p>",
            status_code=200,
        )
    return HTMLResponse(content=index_path.read_text(encoding="utf-8"), status_code=200)


def serve_v2_index_endpoint() -> HTMLResponse:
    """Serve the canonical v2 Workbench HTML bundle on the `/v2` alias route."""
    return serve_index_endpoint()


def serve_styles_endpoint() -> HTMLResponse:
    """Serve the Workbench stylesheet asset."""
    css_path = STATIC_DIR / "styles.css"
    content = css_path.read_text(encoding="utf-8") if css_path.exists() else ""
    return HTMLResponse(content=content, media_type="text/css")


def serve_js_endpoint() -> HTMLResponse:
    """Serve the Workbench frontend JavaScript asset."""
    js_path = STATIC_DIR / "app.js"
    content = js_path.read_text(encoding="utf-8") if js_path.exists() else ""
    return HTMLResponse(content=content, media_type="application/javascript")


def get_status_endpoint(request: Request) -> Dict[str, Any]:
    """Return Workbench operational status, hosted mode flag, and release version."""
    return {
        "ok": True,
        "hosted_mode": bool(getattr(request.app.state, "hosted_mode", False)),
        "version": __version__,
    }


def get_workspace_state_endpoint(request: Request) -> Dict[str, Any]:
    """Return current persisted workspace preferences and Maidenhead grid locator."""
    prefs = request.app.state.registry.get_preferences()
    maidenhead = to_maidenhead(
        Coordinate(lat=prefs.home_lat, lon=prefs.home_lon, elevation_m=prefs.home_elev_m)
    )
    return {
        "ok": True,
        "preferences": prefs.model_dump(mode="json"),
        "maidenhead": maidenhead,
    }


def update_workspace_state_endpoint(
    request: Request,
    payload: Dict[str, Any] = Body(default_factory=dict),
) -> Dict[str, Any]:
    """Persist updated workspace preferences when coordinator auth passes."""
    return update_workspace_state_impl(request, payload)


def build_shell_router() -> APIRouter:
    """Create the core Workbench shell, static bundle, status, and workspace state router."""
    shell = APIRouter()
    shell.add_api_route("/", serve_index_endpoint, methods=["GET"], response_class=HTMLResponse)
    shell.add_api_route("/v2", serve_v2_index_endpoint, methods=["GET"], response_class=HTMLResponse)
    shell.add_api_route("/static/styles.css", serve_styles_endpoint, methods=["GET"])
    shell.add_api_route("/static/app.js", serve_js_endpoint, methods=["GET"])
    shell.add_api_route("/api/status", get_status_endpoint, methods=["GET"])
    shell.add_api_route("/api/state", get_workspace_state_endpoint, methods=["GET"])
    shell.add_api_route("/api/state", update_workspace_state_endpoint, methods=["POST"])
    return shell


def _attach_routers(target_app: FastAPI) -> None:
    """Mount static files and attach all domain and `/api/v1` sub-routers."""
    target_app.include_router(build_shell_router())
    if STATIC_DIR.exists():
        target_app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
        target_app.mount("/static_v2", StaticFiles(directory=str(STATIC_DIR)), name="static_v2")
    target_app.include_router(build_sites_router())
    target_app.include_router(build_rf_router())
    target_app.include_router(build_telemetry_router())
    target_app.include_router(build_packs_stage_router())
    target_app.include_router(build_regulatory_router())
    target_app.include_router(build_resilience_router())


def create_web_app(
    db_path: Optional[Path | str] = None,
    tower_db_path: Optional[Path | str] = None,
    telemetry_db_path: Optional[Path | str] = None,
    hosted_mode: Optional[bool] = None,
    club_token: Optional[str] = None,
    tiles_dir: Optional[Path | str] = None,
) -> FastAPI:
    """Create and configure the cloud-ready FastAPI Web Workbench application."""
    is_hosted = (
        hosted_mode
        if hosted_mode is not None
        else os.getenv("MESHSCOUT_HOSTED_MODE", "0").lower() in ("1", "true", "yes")
    )
    expected_token = (
        club_token if club_token is not None else os.getenv("MESHSCOUT_CLUB_TOKEN", "")
    )
    web_app = FastAPI(
        title="MeshScout Web Workbench",
        version=__version__,
        description=(
            "Interactive LoRa / Meshtastic / MeshCore RF Topology & "
            "High-Site Planning Workbench"
        ),
        lifespan=_app_lifespan,
    )
    _populate_app_state(
        web_app,
        WebStartupConfig(
            db_path=db_path,
            tower_db_path=tower_db_path,
            telemetry_db_path=telemetry_db_path,
            is_hosted=is_hosted,
            expected_token=expected_token,
            tiles_dir=tiles_dir,
        ),
    )

    web_app.add_middleware(GZipMiddleware, minimum_size=1024)

    @web_app.middleware("http")
    async def _local_boundary_middleware(request: Request, call_next: Any) -> Any:
        blocked = _validate_local_request_guards(request, is_hosted)
        if blocked is not None:
            return _apply_security_and_cache_headers(request, blocked)
        response = await call_next(request)
        return _apply_security_and_cache_headers(request, response)

    _attach_routers(web_app)
    return web_app


class _LazyASGIApp:
    """Lazy ASGI application proxy to defer database initialization until runtime."""

    def __init__(self) -> None:
        self._app: Optional[FastAPI] = None
        self._lock = threading.Lock()

    def _get_app(self) -> FastAPI:
        if self._app is None:
            with self._lock:
                if self._app is None:
                    self._app = create_web_app()
        return self._app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        await self._get_app()(scope, receive, send)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._get_app(), name)


app = _LazyASGIApp()

__all__ = [
    "AdvisorBackhaulRequest",
    "AdvisorRoleAirtimeRequest",
    "CommunityProposalRequest",
    "CompositeViewshedRequest",
    "CorridorEvaluationRequest",
    "CountySwitchRequest",
    "CustomSiteRequest",
    "EvaluateLinkRequest",
    "GeocodeRequest",
    "HomeCheckRequest",
    "InstallPacksRequest",
    "LandownerReportRequest",
    "LinkEvaluationRequest",
    "MQTTGapAnalysisRequest",
    "MeshRouteRequest",
    "OptimizeBackboneRequest",
    "PromotePinRequest",
    "ProvisionSiteRequest",
    "RegionSwitchRequest",
    "SampleElevationRequest",
    "SiteStatusUpdateRequest",
    "SolarAutonomyRequest",
    "SolarSimulateRequest",
    "StageFieldKitRequest",
    "TelemetryCalibrateRequest",
    "TelemetryIngestRequest",
    "TowerIngestRequest",
    "UnifiedTelemetryCache",
    "ViewshedRequest",
    "_build_fixture_candidate_map",
    "_enrich_node_dict",
    "_fallback_portable_workbench_html",
    "_get_thread_local_telemetry_cache",
    "_get_thread_local_tower_registry",
    "_get_viewshed_semaphore",
    "_local_telemetry_cache",
    "_local_tower_registry",
    "_lookup_site_candidate",
    "_require_coordinator_auth",
    "_validate_local_request_guards",
    "_verify_coordinator_auth_headers",
    "app",
    "create_web_app",
    "load_civic_highsites",
    "load_regional_fixtures",
    "parse_fcc_asr_bulk",
]
