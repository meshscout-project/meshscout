"""Wave 4 tests for cognitive ergonomics, privacy guardrails, stage timing, and emoji hygiene."""

from __future__ import annotations

from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
from typing import Dict, List, Optional, Tuple

from fastapi.testclient import TestClient
import pytest

from meshscout.web.app import create_web_app

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "src" / "meshscout" / "web" / "static"
INDEX_HTML = STATIC_DIR / "index.html"
SRC_MESHSCOUT = REPO_ROOT / "src" / "meshscout"

EMOJI_PATTERN = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\uFE0F]")

EXPECTED_MODES = ("plan", "optimize", "live", "field")
EXPECTED_TABS = (
    "tab-home-check",
    "tab-optimizer",
    "tab-registry",
    "tab-solar",
    "tab-telemetry",
    "tab-advisor",
    "tab-mqtt",
    "tab-packs",
)
TIMING_KEYS = ("terrain_ms", "link_eval_ms", "solver_ms", "total_ms")


class _DomInspector(HTMLParser):
    """Lightweight HTML parser to capture elements, attributes, and inner text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements: List[Tuple[str, Dict[str, Optional[str]]]] = []
        self._stack: List[Tuple[str, Dict[str, Optional[str]], List[str]]] = []
        self.text_by_id: Dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr_map = dict(attrs)
        self.elements.append((tag, attr_map))
        self._stack.append((tag, attr_map, []))

    def handle_data(self, data: str) -> None:
        for _, _, chunks in self._stack:
            chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        for idx in range(len(self._stack) - 1, -1, -1):
            open_tag, attr_map, chunks = self._stack[idx]
            if open_tag == tag:
                el_id = attr_map.get("id")
                if el_id:
                    self.text_by_id[el_id] = "".join(chunks)
                del self._stack[idx:]
                break


@pytest.fixture()
def parsed_index() -> _DomInspector:
    """Parse index.html once per test."""
    inspector = _DomInspector()
    inspector.feed(INDEX_HTML.read_text(encoding="utf-8"))
    inspector.close()
    return inspector


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    """Create a hermetic FastAPI TestClient backed by a temporary SQLite database."""
    app = create_web_app(db_path=tmp_path / "test_wave4_state.db")
    return TestClient(app)


def test_top_level_mode_pills_bounded_and_named(parsed_index: _DomInspector) -> None:
    """Verify <=4 top-level .mode-pill[data-mode] buttons exist with expected modes."""
    mode_pills = [
        attrs
        for tag, attrs in parsed_index.elements
        if tag == "button"
        and "mode-pill" in (attrs.get("class") or "").split()
        and attrs.get("data-mode") is not None
    ]
    assert 1 <= len(mode_pills) <= 4
    found_modes = [attrs["data-mode"] for attrs in mode_pills]
    assert found_modes == list(EXPECTED_MODES)


def test_rf_profile_drawer_collapsible_and_closed_by_default(parsed_index: _DomInspector) -> None:
    """Verify #rf-profile-drawer is a <details> element without an open attribute."""
    drawers = [
        attrs
        for tag, attrs in parsed_index.elements
        if tag == "details" and attrs.get("id") == "rf-profile-drawer"
    ]
    assert len(drawers) == 1
    assert "open" not in drawers[0]


def test_all_eight_tabs_preserved_with_mode_group(parsed_index: _DomInspector) -> None:
    """Verify all 8 data-tab='tab-*' buttons exist and carry valid data-mode-group."""
    tab_buttons = [
        attrs
        for tag, attrs in parsed_index.elements
        if tag == "button" and (attrs.get("data-tab") or "").startswith("tab-")
    ]
    found_tabs = [attrs["data-tab"] for attrs in tab_buttons]
    assert found_tabs == list(EXPECTED_TABS)
    for attrs in tab_buttons:
        mode_group = attrs.get("data-mode-group")
        assert mode_group in EXPECTED_MODES, f"Tab {attrs.get('data-tab')} missing valid data-mode-group"


def test_privacy_notice_and_stage_progress_banner_present(parsed_index: _DomInspector) -> None:
    """Verify #tile-privacy-notice (with OSM egress text & buttons) and #stage-progress-banner."""
    ids = {attrs.get("id") for _, attrs in parsed_index.elements if attrs.get("id")}
    for required_id in (
        "tile-privacy-notice",
        "tile-privacy-confirm-btn",
        "tile-privacy-cancel-btn",
        "stage-progress-banner",
        "stage-progress-text",
    ):
        assert required_id in ids, f"Missing #{required_id} in index.html"

    notice_text = parsed_index.text_by_id.get("tile-privacy-notice", "")
    assert "tile.openstreetmap.org" in notice_text


def _assert_valid_stage_timing(payload: dict) -> None:
    """Assert additive stage_timing_ms keys exist and hold non-negative numbers."""
    assert "stage_timing_ms" in payload
    timing = payload["stage_timing_ms"]
    for key in TIMING_KEYS:
        assert key in timing, f"Missing timing key: {key}"
        assert isinstance(timing[key], (int, float))
        assert timing[key] >= 0.0


def test_optimize_and_composite_viewshed_stage_timing_ms(client: TestClient) -> None:
    """Verify POST /api/optimize and POST /api/viewshed/composite include stage_timing_ms."""
    opt_resp = client.post(
        "/api/optimize",
        json={"min_coverage": 0.90, "max_repeaters": 4},
    )
    assert opt_resp.status_code == 200
    _assert_valid_stage_timing(opt_resp.json())

    status_resp = client.post(
        "/api/sites/status",
        json={"site_id": "VT-PEAK-01", "status": "active_on_air"},
    )
    assert status_resp.status_code == 200

    comp_resp = client.post(
        "/api/viewshed/composite",
        json={"include_active_nodes": True, "max_range_km": 30.0, "num_radials": 24},
    )
    assert comp_resp.status_code == 200
    _assert_valid_stage_timing(comp_resp.json())


def test_zero_unicode_emojis_in_src_meshscout() -> None:
    """Verify zero Unicode emojis across all .py, .html, .css, and .js files under src/meshscout/."""
    target_suffixes = {".py", ".html", ".css", ".js"}
    violations: List[str] = []

    for path in sorted(SRC_MESHSCOUT.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in target_suffixes:
            continue
        if "vendor" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            match = EMOJI_PATTERN.search(line)
            if match:
                rel = path.relative_to(REPO_ROOT)
                violations.append(f"{rel}:{lineno}: U+{ord(match.group(0)):04X}")

    assert not violations, "Emoji violations found:\n" + "\n".join(violations)


def test_js_security_and_ergonomics_exports_smoke() -> None:
    """Verify escapeHtml, sanitizeQrSvg, hasOsmTileEgressConsent, applyWorkbenchModeFilter export cleanly."""
    script = r"""
    const app = require("./src/meshscout/web/static/app.js");
    const leafletSync = require("./src/meshscout/web/static/modules/leaflet_sync.js");
    const modalsTabs = require("./src/meshscout/web/static/modules/modals_tabs.js");
    const result = {
      escapeHtml: typeof app.escapeHtml,
      sanitizeQrSvg: typeof app.sanitizeQrSvg,
      hasOsmTileEgressConsent: typeof leafletSync.hasOsmTileEgressConsent,
      applyWorkbenchModeFilter: typeof modalsTabs.applyWorkbenchModeFilter,
      escaped: app.escapeHtml("<script>"),
      consentFalse: leafletSync.hasOsmTileEgressConsent({ osmTileEgressConsent: false }),
      consentTrue: leafletSync.hasOsmTileEgressConsent({ osmTileEgressConsent: true }),
    };
    console.log(JSON.stringify(result));
    """
    proc = subprocess.run(
        ["node", "-e", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"node failed: {proc.stderr}"
    data = json.loads(proc.stdout.strip())
    assert data["escapeHtml"] == "function"
    assert data["sanitizeQrSvg"] == "function"
    assert data["hasOsmTileEgressConsent"] == "function"
    assert data["applyWorkbenchModeFilter"] == "function"
    assert data["escaped"] == "&lt;script&gt;"
    assert data["consentFalse"] is False
    assert data["consentTrue"] is True
