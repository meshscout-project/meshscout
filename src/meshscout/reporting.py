"""Deployment Dossier Markdown Generator and RFC 7946 GeoJSON Exporter for MeshScout."""

from __future__ import annotations

import csv
import html
import io
import math
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meshscout.core.contracts import (
    Coordinate,
    LinkBudgetResult,
    RadioConfig,
    ReachabilityState,
    Result,
    SiteCandidate,
    SiteType,
)
from meshscout.core.optimizer import SetCoverOptimizationResult
from meshscout.core.scorer import SiteViabilityScore, score_site_viability


def _has_asymmetric_fields(link: LinkBudgetResult) -> bool:
    """Return True when any optional asymmetric directional field is populated."""
    return any(
        val is not None
        for val in (
            link.downlink_rx_dbm,
            link.downlink_margin_db,
            link.uplink_rx_dbm,
            link.uplink_margin_db,
            link.asymmetry_delta_db,
            link.reachability_state,
        )
    )


def _reachability_value(link: LinkBudgetResult) -> Optional[str]:
    """Return the string value of ReachabilityState when present, else None."""
    if link.reachability_state is None:
        return None
    if isinstance(link.reachability_state, ReachabilityState):
        return link.reachability_state.value
    return str(link.reachability_state)


def _fmt_optional_float(val: Optional[float], fmt: str = ".1f", suffix: str = "") -> str:
    """Format an optional float with fmt and suffix, returning 'N/A' when None."""
    if val is None:
        return "N/A"
    return f"{format(val, fmt)}{suffix}"


def _build_geojson_site_feature(
    site: SiteCandidate,
    v_score: Optional[SiteViabilityScore],
) -> Dict[str, Any]:
    """Build a GeoJSON Point Feature for a candidate repeater site."""
    return {
        "type": "Feature",
        "id": site.site_id,
        "geometry": {
            "type": "Point",
            "coordinates": [site.location.lon, site.location.lat, site.location.elevation_m],
        },
        "properties": {
            "feature_kind": "repeater_site",
            "site_id": site.site_id,
            "name": site.name,
            "site_type": site.site_type.value,
            "mast_height_m": site.mast_height_m,
            "has_grid_power": site.has_grid_power,
            "solar_exposure_pct": site.solar_exposure_pct,
            "access_difficulty": site.access_difficulty.value,
            "composite_score": v_score.composite_score if v_score else None,
            "access_and_ownership_score": v_score.access_and_ownership_score if v_score else None,
            "structural_and_power_score": v_score.structural_and_power_score if v_score else None,
            "rf_cleanliness_score": v_score.rf_cleanliness_score if v_score else None,
            "desense_risk": v_score.desense_risk.value if v_score else None,
            "requires_cavity_filter": v_score.requires_cavity_filter if v_score else None,
            "recommended_hardware_notes": v_score.recommended_hardware_notes if v_score else [],
        },
    }


def _build_geojson_link_feature(
    link: LinkBudgetResult,
    src: SiteCandidate,
    dst: SiteCandidate,
) -> Dict[str, Any]:
    """Build a GeoJSON LineString Feature for a point-to-point RF link."""
    return {
        "type": "Feature",
        "id": f"LINK-{link.source_id}-{link.target_id}",
        "geometry": {
            "type": "LineString",
            "coordinates": [
                [src.location.lon, src.location.lat, src.location.elevation_m],
                [dst.location.lon, dst.location.lat, dst.location.elevation_m],
            ],
        },
        "properties": {
            "feature_kind": "rf_link",
            "source_id": link.source_id,
            "target_id": link.target_id,
            "distance_km": link.distance_km,
            "free_space_loss_db": link.free_space_loss_db,
            "diffraction_loss_db": link.diffraction_loss_db,
            "total_path_loss_db": link.total_path_loss_db,
            "rx_power_dbm": link.rx_power_dbm,
            "link_margin_db": link.link_margin_db,
            "has_line_of_sight": link.has_line_of_sight,
            "fresnel_clearance_ratio": link.fresnel_clearance_ratio,
            "downlink_rx_dbm": link.downlink_rx_dbm,
            "downlink_margin_db": link.downlink_margin_db,
            "uplink_rx_dbm": link.uplink_rx_dbm,
            "uplink_margin_db": link.uplink_margin_db,
            "asymmetry_delta_db": link.asymmetry_delta_db,
            "reachability_state": _reachability_value(link),
        },
    }


def export_geojson_feature_collection(
    sites: Sequence[SiteCandidate],
    viability_scores: Optional[Dict[str, SiteViabilityScore]] = None,
    links: Sequence[LinkBudgetResult] = (),
    site_lookup: Optional[Dict[str, SiteCandidate]] = None,
) -> Dict[str, Any]:
    """Generate an RFC 7946 compliant GeoJSON FeatureCollection for sites and RF links."""
    score_map: Dict[str, SiteViabilityScore] = viability_scores or {}
    lookup: Dict[str, SiteCandidate] = {s.site_id: s for s in sites}
    if site_lookup:
        lookup.update(site_lookup)

    features: List[Dict[str, Any]] = [
        _build_geojson_site_feature(site, score_map.get(site.site_id)) for site in sites
    ]
    for link in links:
        src = lookup.get(link.source_id)
        dst = lookup.get(link.target_id)
        if src is not None and dst is not None:
            features.append(_build_geojson_link_feature(link, src, dst))

    return {"type": "FeatureCollection", "features": features}


def _render_dossier_summary_lines(
    region_name: str,
    optimization: SetCoverOptimizationResult,
    achieved_pct: float,
) -> List[str]:
    """Render Markdown executive summary section for deployment dossier."""
    target_pct = round(optimization.target_coverage_threshold * 100.0, 1)
    status_label = "MET" if optimization.threshold_met else "PARTIAL"
    return [
        f"# MeshScout Field Deployment Dossier: {region_name}",
        "",
        "## 1. Executive Summary",
        "",
        f"This dossier defines the high-site repeater topology for {region_name}.",
        f"The selected repeater network achieves {achieved_pct}% weighted basin coverage against a {target_pct}% target ({status_label}).",
        "",
        f"- **Target Region**: {region_name}",
        f"- **Selected Repeaters**: {len(optimization.selected_sites)}",
        f"- **Covered Basin Grid Points**: {len(optimization.covered_target_ids)} / {optimization.total_targets}",
        f"- **Weighted Coverage Achieved**: {achieved_pct}% (Target: {target_pct}%)",
        f"- **Total Deployment Cost Index**: {optimization.total_cost:.2f}",
        "",
    ]


def _render_dossier_schedule_lines(
    optimization: SetCoverOptimizationResult,
    achieved_pct: float,
) -> List[str]:
    """Render Markdown repeater high-site schedule table."""
    lines = [
        "## 2. Selected Repeater High-Site Schedule",
        "",
        "| Step | Site ID | Name | Type | Coordinates (Lat, Lon) | Elev (m) | Mast (m) | Access | Cumulative Coverage |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    if optimization.selection_steps:
        for step in optimization.selection_steps:
            s = step.site
            cum_pct = round(step.cumulative_weighted_coverage_fraction * 100.0, 1)
            lines.append(
                f"| {step.step} | `{s.site_id}` | {s.name} | `{s.site_type.value}` | "
                f"{s.location.lat:.4f}, {s.location.lon:.4f} | {s.location.elevation_m:.1f} | "
                f"{s.mast_height_m:.1f} | `{s.access_difficulty.value}` | {cum_pct}% |"
            )
    else:
        for idx, s in enumerate(optimization.selected_sites, start=1):
            lines.append(
                f"| {idx} | `{s.site_id}` | {s.name} | `{s.site_type.value}` | "
                f"{s.location.lat:.4f}, {s.location.lon:.4f} | {s.location.elevation_m:.1f} | "
                f"{s.mast_height_m:.1f} | `{s.access_difficulty.value}` | {achieved_pct}% |"
            )
    lines.append("")
    return lines


def _render_dossier_viability_lines(viability_scores: Sequence[SiteViabilityScore]) -> List[str]:
    """Render Markdown RF co-location and hardware readiness table."""
    lines = [
        "## 3. RF Co-Location and Hardware Readiness",
        "",
        "Civic assets such as water towers and silos rank above commercial telecom towers.",
        "Sites near high-power 850-940 MHz transmitters require bandpass cavity filters.",
        "",
        "| Site ID | Viability Score | Ownership Score | RF Cleanliness | Desense Risk | Cavity Filter | Hardware Notes |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for vs in viability_scores:
        cavity_str = "YES" if vs.requires_cavity_filter else "NO"
        notes_str = "; ".join(vs.recommended_hardware_notes) if vs.recommended_hardware_notes else "Standard LoRa deployment"
        lines.append(
            f"| `{vs.site.site_id}` | {vs.composite_score:.1f} | {vs.access_and_ownership_score:.1f} | "
            f"{vs.rf_cleanliness_score:.1f} | `{vs.desense_risk.value}` | **{cavity_str}** | {notes_str} |"
        )
    lines.append("")
    return lines


def _render_dossier_links_lines(links: Sequence[LinkBudgetResult]) -> List[str]:
    """Render Markdown point-to-point backhaul link budget table."""
    lines = ["## 4. Point-to-Point Backhaul Link Budget Summary", ""]
    if not links:
        lines.append("No point-to-point backhaul links were evaluated for this run.")
        lines.append("")
        return lines

    has_asymmetric = any(_has_asymmetric_fields(lk) for lk in links)
    if has_asymmetric:
        lines.append(
            "| Source | Target | Distance (km) | Path Loss (dB) | RX Power (dBm) | Link Margin (dB) | "
            "Downlink RX (dBm) | Downlink Margin (dB) | Uplink RX (dBm) | Uplink Margin (dB) | "
            "Asymmetry Delta (dB) | Reachability | LOS | Fresnel Ratio |"
        )
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for lk in links:
            los_str = "CLEAR" if lk.has_line_of_sight else "OBSTRUCTED"
            reach_raw = _reachability_value(lk)
            reach_str = f"`{reach_raw}`" if reach_raw is not None else "N/A"
            lines.append(
                f"| `{lk.source_id}` | `{lk.target_id}` | {lk.distance_km:.2f} | "
                f"{lk.total_path_loss_db:.1f} | {lk.rx_power_dbm:.1f} | {lk.link_margin_db:.1f} | "
                f"{_fmt_optional_float(lk.downlink_rx_dbm, '.1f')} | {_fmt_optional_float(lk.downlink_margin_db, '+.1f')} | "
                f"{_fmt_optional_float(lk.uplink_rx_dbm, '.1f')} | {_fmt_optional_float(lk.uplink_margin_db, '+.1f')} | "
                f"{_fmt_optional_float(lk.asymmetry_delta_db, '+.1f')} | {reach_str} | {los_str} | {lk.fresnel_clearance_ratio:.2f} |"
            )
    else:
        lines.append("| Source | Target | Distance (km) | Path Loss (dB) | RX Power (dBm) | Link Margin (dB) | LOS | Fresnel Ratio |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for lk in links:
            los_str = "CLEAR" if lk.has_line_of_sight else "OBSTRUCTED"
            lines.append(
                f"| `{lk.source_id}` | `{lk.target_id}` | {lk.distance_km:.2f} | "
                f"{lk.total_path_loss_db:.1f} | {lk.rx_power_dbm:.1f} | {lk.link_margin_db:.1f} | {los_str} | {lk.fresnel_clearance_ratio:.2f} |"
            )
    lines.append("")
    return lines


def _render_dossier_footer_lines(swarm_mermaid_diagram: Optional[str]) -> List[str]:
    """Render optional StigmeRig swarm telemetry and dataset attribution footer."""
    lines: List[str] = []
    if swarm_mermaid_diagram:
        lines.extend(["## 5. StigmeRig Swarm Telemetry", "", "The diagram below records multi-agent task claims and state handoffs.", ""])
        stripped = swarm_mermaid_diagram.strip()
        if stripped.startswith("```"):
            lines.append(stripped)
        else:
            lines.extend(["```mermaid", stripped, "```"])
        lines.append("")
    lines.extend([
        "## Dataset Attributions and Licensing",
        "",
        "- **FCC ASR**: Federal Communications Commission Antenna Structure Registration (Public Domain).",
        "- **ISED TAFL**: Innovation, Science and Economic Development Canada (Open Government Licence - Canada 2.0).",
        "- **© OpenStreetMap contributors**: Open Database License (ODbL 1.0).",
        "",
    ])
    return lines


def generate_deployment_dossier_markdown(
    region_name: str,
    optimization: SetCoverOptimizationResult,
    viability_scores: Sequence[SiteViabilityScore],
    links: Sequence[LinkBudgetResult] = (),
    swarm_mermaid_diagram: Optional[str] = None,
) -> str:
    """Render an actionable Markdown field deployment dossier for regional mesh rollout."""
    achieved_pct = round(optimization.achieved_weighted_coverage_fraction * 100.0, 1)
    lines = [
        *_render_dossier_summary_lines(region_name, optimization, achieved_pct),
        *_render_dossier_schedule_lines(optimization, achieved_pct),
        *_render_dossier_viability_lines(viability_scores),
        *_render_dossier_links_lines(links),
        *_render_dossier_footer_lines(swarm_mermaid_diagram),
    ]
    return "\n".join(lines)


_LANDOWNER_PITCH_CSS = """<style>
  :root {
    --ink: #1b2430;
    --muted: #4b5563;
    --border: #cbd5e1;
    --accent: #1e4d2b;
    --bg-card: #f8fafc;
  }
  * { box-sizing: border-box; }
  body {
    font-family: Georgia, "Times New Roman", serif;
    color: var(--ink);
    background: #ffffff;
    margin: 0;
    padding: 24px;
    line-height: 1.45;
  }
  .page { max-width: 800px; margin: 0 auto; border: 1px solid var(--border); padding: 28px 32px; }
  header { border-bottom: 2px solid var(--accent); padding-bottom: 12px; margin-bottom: 16px; }
  .eyebrow {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    font-size: 0.78rem;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--accent);
    font-weight: 700;
    margin: 0 0 4px 0;
  }
  h1 { font-size: 1.45rem; margin: 0 0 6px 0; color: var(--ink); }
  .meta-line {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    font-size: 0.85rem;
    color: var(--muted);
    margin: 0;
  }
  h2 {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    font-size: 1.0rem;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--accent);
    margin: 18px 0 8px 0;
    border-bottom: 1px solid var(--border);
    padding-bottom: 4px;
  }
  p.overview { font-size: 0.96rem; margin: 8px 0 14px 0; }
  .facts-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin: 12px 0 18px 0; }
  .fact-card {
    background: var(--bg-card);
    border: 1px solid var(--border);
    border-left: 4px solid var(--accent);
    padding: 10px 12px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  }
  .fact-card h3 { font-size: 0.9rem; margin: 0 0 4px 0; color: var(--ink); }
  .fact-card p { font-size: 0.82rem; margin: 0; color: var(--muted); }
  table.tech-summary {
    width: 100%;
    border-collapse: collapse;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    font-size: 0.84rem;
    margin-bottom: 16px;
  }
  table.tech-summary th, table.tech-summary td { border: 1px solid var(--border); padding: 6px 10px; text-align: left; }
  table.tech-summary th { background: var(--bg-card); width: 32%; color: var(--ink); }
  .signoff {
    margin-top: 18px;
    padding: 12px 14px;
    border: 1px dashed var(--border);
    background: #fcfcfd;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    font-size: 0.84rem;
  }
  .signoff-lines { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-top: 14px; }
  .sig-field { border-top: 1px solid var(--ink); padding-top: 4px; font-size: 0.78rem; color: var(--muted); }
  @media print {
    body { padding: 0; background: #ffffff; }
    .page { border: none; padding: 12px; max-width: 100%; }
    .fact-card { break-inside: avoid; }
  }
</style>"""

_LANDOWNER_FACTS_HTML = """  <section>
    <h2>2. Zero-Burden Host Facts</h2>
    <div class="facts-grid">
      <div class="fact-card">
        <h3>Physical Footprint</h3>
        <p>
          Compact weatherproof enclosure (<code>6" x 4" x 2"</code>, <code>&lt; 2 lbs</code>) with a slim fiberglass whip antenna
          (<code>24 inches</code>), attached via non-penetrating stainless hose/pipe clamps (zero drilling into tanks or silos).
        </p>
      </div>
      <div class="fact-card">
        <h3>Zero Grid Power Required</h3>
        <p>
          Self-contained 10W solar panel + winter-rated battery (<code>~45 milliwatts</code> draw — less than an LED nightlight).
          No wiring into farm, silo, or municipal electrical panels is needed.
        </p>
      </div>
      <div class="fact-card">
        <h3>FCC Part 15 License-Free &amp; Safe</h3>
        <p>
          Operates on the 915 MHz ISM band at <code>&lt;= 1 Watt</code> (identical band and power class to cordless home phones
          and smart water meters; zero interference with farm or municipal telemetry).
        </p>
      </div>
      <div class="fact-card">
        <h3>Zero Cost or Liability to Host</h3>
        <p>
          Volunteers install, maintain, and remove the unit upon request at any time. No lease lock-in, utility bills,
          or maintenance obligations for the property owner or town selectboard.
        </p>
      </div>
    </div>
  </section>"""


def _resolve_landowner_viability_fields(
    viability: Optional[SiteViabilityScore],
) -> Tuple[str, str, str, str, str]:
    """Format viability summary strings for the landowner pitch table."""
    if viability is None:
        return "N/A", "N/A", "LOW", "Not Required", "Standard weatherproof solar enclosure installation."
    cavity_str = (
        "Required (902-928 MHz Bandpass Filter)"
        if viability.requires_cavity_filter
        else "Not Required (Clean RF Environment)"
    )
    hw_notes = (
        "; ".join(html.escape(n) for n in viability.recommended_hardware_notes)
        if viability.recommended_hardware_notes
        else "Standard weatherproof solar enclosure installation."
    )
    return (
        f"{viability.composite_score:.1f} / 100",
        f"{viability.rf_cleanliness_score:.1f} / 100",
        html.escape(viability.desense_risk.value.upper()),
        cavity_str,
        hw_notes,
    )


_LANDOWNER_SIGNOFF_TEMPLATE = """  <section class="signoff">
    <strong>4. Site-Walk Request &amp; Host Point of Contact — {org_label}</strong>
    <p style="margin: 6px 0 10px 0;">
      We respectfully request a brief 15-minute on-site walk with the property owner, silo operator, or water district
      superintendent to inspect clamp attachment points prior to any installation.
    </p>
    <div class="signoff-lines">
      <div class="sig-field">Host / Landowner Representative &amp; Phone/Email</div>
      <div class="sig-field">Coordinator ({org_label}) &amp; Date</div>
    </div>
  </section>"""


def generate_landowner_pitch_html(
    site: SiteCandidate,
    viability: Optional[SiteViabilityScore] = None,
    hardware_label: str = "RAK4631 Solar Repeater (1-Watt Enclosed Box)",
    coverage_gain_pct: float = 35.0,
    contact_org: str = "Vermont Community Emergency Mesh Initiative",
) -> str:
    """Generate a printable 1-page civic landowner host brief in self-contained HTML."""
    resolved_viability = viability if viability is not None else score_site_viability(site).value
    comp_score_str, rf_score_str, desense_str, cavity_str, hw_notes = _resolve_landowner_viability_fields(resolved_viability)
    site_name, site_id = html.escape(site.name), html.escape(site.site_id)
    site_type_raw = html.escape(site.site_type.value)
    site_type_label = html.escape(site.site_type.value.replace("_", " ").title())
    hw_label, org_label = html.escape(hardware_label), html.escape(contact_org)
    elev_str, mast_str, gain_str = f"{site.location.elevation_m:.0f}m", f"{site.mast_height_m:.0f}m", f"+{coverage_gain_pct:.1f}%"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Civic Emergency Communications Host Brief — {site_name} ({site_id})</title>
{_LANDOWNER_PITCH_CSS}
</head>
<body>
<div class="page">
  <header>
    <p class="eyebrow">Community Resilience &amp; Landowner Information Sheet</p>
    <h1>Civic Emergency Communications Host Brief — {site_name} ({site_id})</h1>
    <p class="meta-line">Structure Type: <strong>{site_type_label}</strong> (<code>{site_type_raw}</code>) | Coordinates: {site.location.lat:.4f}, {site.location.lon:.4f} | Elevation: <strong>{elev_str} ASL + {mast_str} AGL</strong> | Hardware Package: <strong>{hw_label}</strong></p>
  </header>
  <section>
    <h2>1. Plain-English Overview: Why This Structure Matters</h2>
    <p class="overview">Positioned at <strong>{elev_str} ASL</strong> with a <strong>{mast_str} AGL</strong> structure profile, <strong>{site_name}</strong> (<code>{site_type_raw}</code>) provides unobstructed line-of-sight over surrounding terrain. Hosting a micro-power relay here delivers an estimated <strong>{gain_str} valley basin reach</strong> for off-grid emergency text-messaging coverage when cellular towers and internet lines fail during floods or winter ice storms.</p>
  </section>
{_LANDOWNER_FACTS_HTML}
  <section>
    <h2>3. Technical &amp; RF Cleanliness Summary</h2>
    <table class="tech-summary">
      <tbody>
        <tr><th>Proposed Hardware Unit</th><td>{hw_label}</td></tr>
        <tr><th>Site Viability Composite Score</th><td>{comp_score_str} (RF Cleanliness: {rf_score_str})</td></tr>
        <tr><th>Co-Location Desense Risk</th><td>{desense_str} — Cavity Filter Status: {cavity_str}</td></tr>
        <tr><th>Engineering &amp; Mounting Notes</th><td>{hw_notes}</td></tr>
      </tbody>
    </table>
  </section>
{_LANDOWNER_SIGNOFF_TEMPLATE.format(org_label=org_label)}
</div>
</body>
</html>"""


_LINK_SURVEY_CSS_TEMPLATE = """<style>
  @page {{ size: letter portrait; margin: 12mm; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, monospace;
    background: #ffffff;
    color: #0f172a;
    line-height: 1.45;
    margin: 0;
    padding: 16px;
    font-size: 13px;
  }}
  .survey-card {{ border: 2px solid #0f172a; padding: 16px 20px; max-width: 820px; margin: 0 auto; }}
  .survey-header {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    border-bottom: 2px solid #0f172a;
    padding-bottom: 10px;
    margin-bottom: 14px;
  }}
  .survey-title {{ font-size: 18px; font-weight: 800; letter-spacing: 0.05em; text-transform: uppercase; margin: 0; }}
  .survey-meta {{ font-size: 11px; color: #475569; text-transform: uppercase; font-weight: 600; }}
  .grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 14px; }}
  .node-box {{ background: #f8fafc; border: 1px solid #cbd5e1; padding: 10px 12px; }}
  .node-box h4 {{
    margin: 0 0 6px 0;
    font-size: 13px;
    font-weight: 700;
    color: #0f172a;
    border-bottom: 1px dashed #cbd5e1;
    padding-bottom: 4px;
  }}
  .node-field {{ display: flex; justify-content: space-between; font-size: 11.5px; margin: 3px 0; }}
  .node-label {{ color: #64748b; font-weight: 500; }}
  .node-val {{ font-family: monospace; font-weight: 700; }}
  .rf-summary-table {{ width: 100%; border-collapse: collapse; margin-bottom: 14px; }}
  .rf-summary-table th, .rf-summary-table td {{ border: 1px solid #cbd5e1; padding: 6px 10px; font-size: 12px; text-align: left; }}
  .rf-summary-table th {{ background: #0f172a; color: #ffffff; font-weight: 600; }}
  .margin-highlight {{ font-size: 15px; font-weight: 800; color: {margin_color}; }}
  .checklist {{ background: #f1f5f9; border: 1px solid #cbd5e1; padding: 10px 14px; margin-top: 14px; }}
  .provisioning-section {{ background: #f8fafc; border: 1px solid #cbd5e1; padding: 12px 14px; margin-top: 14px; }}
  .provisioning-section h4 {{
    margin: 0 0 10px 0;
    font-size: 12px;
    font-weight: 700;
    text-transform: uppercase;
    color: #0f172a;
    border-bottom: 1px dashed #cbd5e1;
    padding-bottom: 4px;
  }}
  .prov-grid {{ display: flex; gap: 16px; align-items: flex-start; }}
  .prov-qr {{ flex-shrink: 0; border: 1px solid #cbd5e1; background: #ffffff; padding: 6px; text-align: center; }}
  .prov-details {{ flex-grow: 1; min-width: 0; }}
  .prov-url-box {{
    background: #ffffff;
    border: 1px solid #e2e8f0;
    padding: 6px 8px;
    font-family: monospace;
    font-size: 11px;
    word-break: break-all;
    margin: 4px 0 8px 0;
  }}
  .prov-code {{
    background: #0f172a;
    color: #f8fafc;
    padding: 8px 10px;
    font-family: monospace;
    font-size: 11px;
    white-space: pre;
    overflow-x: auto;
    border-radius: 4px;
    margin: 4px 0;
  }}
  .checklist h4 {{ margin: 0 0 8px 0; font-size: 12px; font-weight: 700; text-transform: uppercase; }}
  .checklist-item {{ font-size: 11.5px; margin: 4px 0; }}
  @media print {{ body {{ padding: 0; }} .survey-card {{ border: 1px solid #000; box-shadow: none; }} }}
</style>"""

_LINK_SURVEY_CHECKLIST_HTML = """  <div class="checklist">
    <h4>Field Deployment Pre-Flight Checklist</h4>
    <div class="checklist-item">[ &nbsp; ] Physical mast clearance verified against power lines and surrounding tree canopy.</div>
    <div class="checklist-item">[ &nbsp; ] Coaxial lightning surge arrestor grounded to building ground rod (&lt; 25 Ohms).</div>
    <div class="checklist-item">[ &nbsp; ] Cavity bandpass filter installed if co-located with high-power VHF/UHF public safety transmitters.</div>
    <div class="checklist-item">[ &nbsp; ] RSSI / SNR wardrive test packet recorded and verified on field handheld tracker.</div>
  </div>"""


def _render_link_survey_asymmetric_table(link: LinkBudgetResult, src_id: str, tgt_id: str) -> str:
    """Render directional asymmetric link budget table when asymmetric fields are present."""
    if not _has_asymmetric_fields(link):
        return ""
    reach_raw = _reachability_value(link)
    if reach_raw is not None:
        reach_color = (
            "#15803d"
            if link.reachability_state == ReachabilityState.TWO_WAY
            else (
                "#b45309"
                if link.reachability_state
                in (ReachabilityState.HEAR_ONLY_ALLIGATOR, ReachabilityState.UPLINK_ONLY)
                else "#b91c1c"
            )
        )
        reach_cell = f'<strong style="color:{reach_color};">{html.escape(reach_raw.upper())}</strong> (<code>{html.escape(reach_raw)}</code>)'
    else:
        reach_cell = "N/A"
    return f"""
  <table class="rf-summary-table">
    <thead>
      <tr>
        <th>Downlink RX ({src_id} &rarr; {tgt_id})</th>
        <th>Downlink Margin</th>
        <th>Uplink RX ({tgt_id} &rarr; {src_id})</th>
        <th>Uplink Margin</th>
        <th>Asymmetry Delta</th>
        <th>Reachability State</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td>{_fmt_optional_float(link.downlink_rx_dbm, ".1f", " dBm")}</td>
        <td><strong>{_fmt_optional_float(link.downlink_margin_db, "+.1f", " dB")}</strong></td>
        <td>{_fmt_optional_float(link.uplink_rx_dbm, ".1f", " dBm")}</td>
        <td><strong>{_fmt_optional_float(link.uplink_margin_db, "+.1f", " dB")}</strong></td>
        <td>{_fmt_optional_float(link.asymmetry_delta_db, "+.1f", " dB")}</td>
        <td>{reach_cell}</td>
      </tr>
    </tbody>
  </table>
"""


def _render_link_survey_node_box(role_label: str, name: str, site_id: str, site: SiteCandidate) -> str:
    """Render an origin or target node metadata card for the link survey."""
    return f"""    <div class="node-box">
      <h4>{role_label}: {name} ({site_id})</h4>
      <div class="node-field"><span class="node-label">Structure:</span><span class="node-val">{site.site_type.value}</span></div>
      <div class="node-field"><span class="node-label">Coordinates:</span><span class="node-val">{site.location.lat:.4f}°N, {site.location.lon:.4f}°W</span></div>
      <div class="node-field"><span class="node-label">Ground Elev ASL:</span><span class="node-val">{site.location.elevation_m:.1f} m</span></div>
      <div class="node-field"><span class="node-label">Mast Height AGL:</span><span class="node-val">{site.mast_height_m:.1f} m</span></div>
      <div class="node-field"><span class="node-label">Total Radiation Alt:</span><span class="node-val">{site.location.elevation_m + site.mast_height_m:.1f} m</span></div>
    </div>"""


def _render_link_survey_provisioning(source: SiteCandidate) -> str:
    """Render the multi-protocol provisioning QR and Reticulum stanza block."""
    from meshscout.core.provisioning import ProvisioningTarget, generate_site_provisioning

    prov_mt = generate_site_provisioning(source, target=ProvisioningTarget.MESHTASTIC)
    prov_ret = generate_site_provisioning(source, target=ProvisioningTarget.RETICULUM)
    return f"""  <div class="provisioning-section">
    <h4>Multi-Protocol Radio Provisioning &amp; Field QR</h4>
    <div class="prov-grid">
      <div class="prov-qr">
        {prov_mt.inline_svg_qr}
        <div style="font-size: 10px; color: #64748b; margin-top: 4px; font-weight: 600;">Scan for Meshtastic Channel</div>
      </div>
      <div class="prov-details">
        <div style="font-weight: 700; font-size: 11.5px; color: #334155;">Meshtastic Channel URL (Origin Node):</div>
        <div class="prov-url-box">{html.escape(prov_mt.raw_url_or_text)}</div>
        <div style="font-weight: 700; font-size: 11.5px; color: #334155; margin-top: 6px;">Reticulum RNode Interface Stanza (rns.conf):</div>
        <div class="prov-code">{html.escape(prov_ret.raw_url_or_text)}</div>
      </div>
    </div>
  </div>"""


def _render_link_survey_metrics_grid(link: LinkBudgetResult, radio: Optional[RadioConfig]) -> str:
    """Render Fresnel/downtilt and radio parameter boxes for link survey HTML."""
    dt = link.downtilt_analysis
    dt_angle_str = f"{dt.look_down_angle_deg:.2f}°" if dt else "0.00°"
    dt_hpbw_str = f"{dt.vertical_beamwidth_deg:.1f}°" if dt else "N/A"
    dt_status_str = "[WARN] OVERSHOOT WARNING" if (dt and dt.is_overshooting) else "ALIGNED"
    dt_rec = html.escape(dt.recommendation) if dt else "Antennas coplanar"
    tx_power = f"{radio.tx_power_dbm:.1f} dBm" if radio else "22.0 dBm"
    ant_gain = f"{radio.antenna_gain_dbi:.1f} dBi" if radio else "5.8 dBi"
    cable_loss = f"{radio.cable_loss_db:.1f} dB" if radio else "0.5 dB"
    rx_sens = f"{radio.rx_sensitivity_dbm:.1f} dBm" if radio else "-134.0 dBm"
    freq = f"{radio.frequency_mhz:.1f} MHz" if radio else "915.0 MHz"
    return f"""  <div class="grid-2">
    <div class="node-box">
      <h4>Fresnel &amp; Downtilt Alignment</h4>
      <div class="node-field"><span class="node-label">Fresnel Clearance Ratio:</span><span class="node-val">{link.fresnel_clearance_ratio:.2f} F1</span></div>
      <div class="node-field"><span class="node-label">Look-Down Angle:</span><span class="node-val">{dt_angle_str}</span></div>
      <div class="node-field"><span class="node-label">Vertical HPBW:</span><span class="node-val">{dt_hpbw_str}</span></div>
      <div class="node-field"><span class="node-label">Alignment Status:</span><span class="node-val">{dt_status_str}</span></div>
      <div style="font-size:11px;color:#64748b;margin-top:4px;">{dt_rec}</div>
    </div>
    <div class="node-box">
      <h4>Radio &amp; Frequency Parameters</h4>
      <div class="node-field"><span class="node-label">Operating Frequency:</span><span class="node-val">{freq}</span></div>
      <div class="node-field"><span class="node-label">Transmitter Power:</span><span class="node-val">{tx_power}</span></div>
      <div class="node-field"><span class="node-label">Antenna Gain (each):</span><span class="node-val">{ant_gain}</span></div>
      <div class="node-field"><span class="node-label">Cable / Feedline Loss:</span><span class="node-val">{cable_loss}</span></div>
      <div class="node-field"><span class="node-label">Receiver Sensitivity:</span><span class="node-val">{rx_sens}</span></div>
    </div>
  </div>"""


def generate_link_survey_html(
    source: SiteCandidate,
    target: SiteCandidate,
    link: LinkBudgetResult,
    radio: Optional[RadioConfig] = None,
    org_name: str = "Vermont Community Emergency Mesh Initiative",
) -> str:
    """Generate a printable 1-page technical link survey dossier and field engineering brief."""
    src_name, src_id = html.escape(source.name), html.escape(source.site_id)
    tgt_name, tgt_id = html.escape(target.name), html.escape(target.site_id)
    los_badge = "CLEAR LINE-OF-SIGHT" if link.has_line_of_sight else "DIFFRACTED / NLOS"
    margin_color = "#22c55e" if link.link_margin_db >= 10 else ("#f59e0b" if link.link_margin_db >= 0 else "#ef4444")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Link Survey — {src_id} to {tgt_id}</title>
{_LINK_SURVEY_CSS_TEMPLATE.format(margin_color=margin_color)}
</head>
<body>
<div class="survey-card">
  <div class="survey-header">
    <div>
      <h1 class="survey-title">RF Link Engineering Survey Dossier</h1>
      <div class="survey-meta">{html.escape(org_name)} // Longley-Rice ITM Benchmark</div>
    </div>
    <div style="text-align: right;">
      <span style="display:inline-block;padding:4px 8px;border:1px solid #0f172a;font-weight:700;font-size:11px;">{los_badge}</span>
    </div>
  </div>
  <div class="grid-2">
{_render_link_survey_node_box("ORIGIN", src_name, src_id, source)}
{_render_link_survey_node_box("TARGET", tgt_name, tgt_id, target)}
  </div>
  <table class="rf-summary-table">
    <thead><tr><th>Distance</th><th>Free Space (FSPL)</th><th>Diffraction Loss</th><th>Total Path Loss</th><th>RX Signal Power</th><th>Link Fade Margin</th></tr></thead>
    <tbody><tr><td><strong>{link.distance_km:.2f} km</strong></td><td>{link.free_space_loss_db:.1f} dB</td><td>{link.diffraction_loss_db:.1f} dB</td><td><strong>{link.total_path_loss_db:.1f} dB</strong></td><td>{link.rx_power_dbm:.1f} dBm</td><td class="margin-highlight">{link.link_margin_db:+.1f} dB</td></tr></tbody>
  </table>
{_render_link_survey_asymmetric_table(link, src_id, tgt_id)}
{_render_link_survey_metrics_grid(link, radio)}
{_render_link_survey_provisioning(source)}
{_LINK_SURVEY_CHECKLIST_HTML}
</div>
</body>
</html>"""


def _build_elevation_svg(sites: Sequence[SiteCandidate]) -> str:
    """Render an inline SVG bar chart of candidate site ground + mast elevations."""
    if not sites:
        return '<svg width="640" height="120" viewBox="0 0 640 120" xmlns="http://www.w3.org/2000/svg"><text x="20" y="60" fill="#64748b" font-family="sans-serif" font-size="13">No sites provided for elevation overview.</text></svg>'

    width = 680
    height = 190
    pad_left = 55
    pad_right = 25
    pad_top = 25
    pad_bottom = 45
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom

    totals = [max(1.0, s.location.elevation_m + s.mast_height_m) for s in sites]
    max_elev = max(totals)
    n = len(sites)
    slot_w = plot_w / max(1, n)
    bar_w = min(56.0, max(16.0, slot_w * 0.55))

    elements: List[str] = [
        f'<svg width="100%" height="{height}" viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Site Elevation Overview">',
        f'<rect x="0" y="0" width="{width}" height="{height}" rx="6" fill="#0f172a"/>',
        f'<line x1="{pad_left}" y1="{pad_top + plot_h}" x2="{width - pad_right}" y2="{pad_top + plot_h}" stroke="#334155" stroke-width="1"/>',
        f'<text x="{pad_left - 8}" y="{pad_top + 8}" text-anchor="end" fill="#94a3b8" font-family="monospace" font-size="10">{max_elev:.0f}m</text>',
        f'<text x="{pad_left - 8}" y="{pad_top + plot_h}" text-anchor="end" fill="#94a3b8" font-family="monospace" font-size="10">0m</text>',
    ]

    for idx, site in enumerate(sites):
        total_m = site.location.elevation_m + site.mast_height_m
        ratio = max(0.04, total_m / max_elev)
        bar_h = ratio * plot_h
        cx = pad_left + idx * slot_w + slot_w / 2.0
        bx = cx - bar_w / 2.0
        by = pad_top + plot_h - bar_h
        label = html.escape(site.site_id)
        elements.append(
            f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{bar_h:.1f}" rx="3" fill="#38bdf8"/>'
        )
        elements.append(
            f'<text x="{cx:.1f}" y="{by - 5:.1f}" text-anchor="middle" fill="#e2e8f0" font-family="monospace" font-size="10">{total_m:.0f}m</text>'
        )
        elements.append(
            f'<text x="{cx:.1f}" y="{pad_top + plot_h + 16:.1f}" text-anchor="middle" fill="#cbd5e1" font-family="sans-serif" font-size="10">{label}</text>'
        )

    elements.append("</svg>")
    return "\n".join(elements)


_WORKBENCH_CSS = """<style>
  :root {
    --bg: #0b1120;
    --panel: #1e293b;
    --border: #334155;
    --text: #f1f5f9;
    --muted: #94a3b8;
    --accent: #38bdf8;
  }
  * { box-sizing: border-box; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    margin: 0;
    padding: 24px;
    line-height: 1.5;
  }
  .container { max-width: 1100px; margin: 0 auto; }
  header { border-bottom: 1px solid var(--border); padding-bottom: 14px; margin-bottom: 20px; }
  h1 { margin: 0 0 6px 0; font-size: 1.5rem; color: var(--text); }
  .subtitle { margin: 0; color: var(--muted); font-size: 0.9rem; }
  .panel { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 16px 20px; margin-bottom: 20px; }
  h2 { margin: 0 0 12px 0; font-size: 1.05rem; color: var(--accent); }
  .summary-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 10px; font-size: 0.88rem; }
  table { width: 100%; border-collapse: collapse; font-size: 0.85rem; }
  th, td { border-bottom: 1px solid var(--border); padding: 8px 10px; text-align: left; }
  th { color: var(--muted); font-weight: 600; background: #0f172a; }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.72rem; font-weight: 700; letter-spacing: 0.04em; }
  .badge-active { background: rgba(34, 197, 94, 0.2); color: #4ade80; border: 1px solid rgba(34, 197, 94, 0.4); }
  .badge-candidate { background: rgba(56, 189, 248, 0.18); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.4); }
  .badge-warn { background: rgba(245, 158, 11, 0.2); color: #fbbf24; border: 1px solid rgba(245, 158, 11, 0.4); }
</style>"""


def _render_workbench_site_rows(sites: Sequence[SiteCandidate]) -> str:
    """Render HTML table rows for candidate/active sites in the portable workbench."""
    if not sites:
        return "<tr><td colspan='9'>No sites registered.</td></tr>"
    rows: List[str] = []
    for s in sites:
        notes_lower = (s.notes or "").lower()
        is_active = "active" in notes_lower or "online" in notes_lower or "deployed" in notes_lower
        badge_cls = "badge-active" if is_active else "badge-candidate"
        badge_txt = "ACTIVE NODE" if is_active else "CANDIDATE"
        power_txt = "Grid AC" if s.has_grid_power else f"Solar ({s.solar_exposure_pct:.0f}%)"
        rows.append(
            "<tr>"
            f"<td><code>{html.escape(s.site_id)}</code></td>"
            f"<td><strong>{html.escape(s.name)}</strong></td>"
            f"<td><span class='badge {badge_cls}'>{badge_txt}</span></td>"
            f"<td><code>{html.escape(s.site_type.value)}</code></td>"
            f"<td>{s.location.lat:.4f}, {s.location.lon:.4f}</td>"
            f"<td>{s.location.elevation_m:.1f} m</td>"
            f"<td>{s.mast_height_m:.1f} m</td>"
            f"<td>{power_txt}</td>"
            f"<td><code>{html.escape(s.access_difficulty.value)}</code></td>"
            "</tr>"
        )
    return "\n".join(rows)


def _render_workbench_asym_cells(lk: LinkBudgetResult) -> str:
    """Render asymmetric downlink/uplink/reachability cells for a workbench link row."""
    reach_raw = _reachability_value(lk)
    if reach_raw is not None:
        reach_cls = "badge-active" if lk.reachability_state == ReachabilityState.TWO_WAY else "badge-warn"
        reach_cell = f"<span class='badge {reach_cls}'>{html.escape(reach_raw.upper())}</span> <code>{html.escape(reach_raw)}</code>"
    else:
        reach_cell = "N/A"
    return (
        f"<td>{_fmt_optional_float(lk.downlink_rx_dbm, '.1f', ' dBm')}</td>"
        f"<td>{_fmt_optional_float(lk.downlink_margin_db, '+.1f', ' dB')}</td>"
        f"<td>{_fmt_optional_float(lk.uplink_rx_dbm, '.1f', ' dBm')}</td>"
        f"<td>{_fmt_optional_float(lk.uplink_margin_db, '+.1f', ' dB')}</td>"
        f"<td>{_fmt_optional_float(lk.asymmetry_delta_db, '+.1f', ' dB')}</td>"
        f"<td>{reach_cell}</td>"
    )


def _render_workbench_link_rows(links: Sequence[LinkBudgetResult], has_asymmetric_links: bool) -> str:
    """Render HTML table rows for point-to-point RF links in the portable workbench."""
    if not links:
        return "<tr><td colspan='8'>No point-to-point RF links evaluated.</td></tr>"
    rows: List[str] = []
    for lk in links:
        los_badge = (
            "<span class='badge badge-active'>LOS CLEAR</span>"
            if lk.has_line_of_sight
            else "<span class='badge badge-warn'>OBSTRUCTED</span>"
        )
        asym_cells = _render_workbench_asym_cells(lk) if has_asymmetric_links else ""
        rows.append(
            "<tr>"
            f"<td><code>{html.escape(lk.source_id)}</code></td>"
            f"<td><code>{html.escape(lk.target_id)}</code></td>"
            f"<td>{lk.distance_km:.2f} km</td>"
            f"<td>{lk.total_path_loss_db:.1f} dB</td>"
            f"<td>{lk.rx_power_dbm:.1f} dBm</td>"
            f"<td>{lk.link_margin_db:.1f} dB</td>"
            f"{asym_cells}"
            f"<td>{los_badge}</td>"
            f"<td>{lk.fresnel_clearance_ratio:.2f}</td>"
            "</tr>"
        )
    return "\n".join(rows)


def generate_portable_workbench_html(
    region_name: str,
    sites: Sequence[SiteCandidate],
    links: Sequence[LinkBudgetResult] = (),
    home_summary: Optional[Dict[str, Any]] = None,
) -> str:
    """Generate a 100% self-contained single-file HTML report for offline club sharing."""
    safe_region = html.escape(region_name)
    svg_chart = _build_elevation_svg(sites)
    sites_tbody = _render_workbench_site_rows(sites)
    has_asymmetric_links = any(_has_asymmetric_fields(lk) for lk in links)
    links_tbody = _render_workbench_link_rows(links, has_asymmetric_links)
    links_thead_asym = (
        "\n          <th>Downlink RX</th>\n          <th>Downlink Margin</th>\n          <th>Uplink RX</th>"
        "\n          <th>Uplink Margin</th>\n          <th>Asymmetry Delta</th>\n          <th>Reachability</th>"
        if has_asymmetric_links
        else ""
    )
    home_block = ""
    if home_summary:
        items = "".join(f"<div><strong>{html.escape(str(k))}:</strong> {html.escape(str(v))}</div>" for k, v in home_summary.items())
        home_block = f'\n  <section class="panel">\n    <h2>Home QTH / Operator Summary</h2>\n    <div class="summary-grid">{items}</div>\n  </section>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>MeshScout Portable Workbench — {safe_region}</title>
{_WORKBENCH_CSS}
</head>
<body>
<div class="container">
  <header>
    <h1>MeshScout Portable Workbench — {safe_region}</h1>
    <p class="subtitle">Self-Contained Offline Regional RF Dossier | Sites: {len(sites)} | Point-to-Point Links: {len(links)}</p>
  </header>{home_block}
  <section class="panel"><h2>SVG Elevation Overview (Ground ASL + Mast AGL)</h2>{svg_chart}</section>
  <section class="panel">
    <h2>Regional High-Site &amp; Node Schedule</h2>
    <table>
      <thead><tr><th>Site ID</th><th>Name</th><th>Status</th><th>Type</th><th>Coordinates</th><th>Elev (ASL)</th><th>Mast (AGL)</th><th>Power</th><th>Access</th></tr></thead>
      <tbody>{sites_tbody}</tbody>
    </table>
  </section>
  <section class="panel">
    <h2>Point-to-Point RF Link Budget Table</h2>
    <table>
      <thead><tr><th>Source</th><th>Target</th><th>Distance</th><th>Path Loss</th><th>RX Power</th><th>Link Margin</th>{links_thead_asym}<th>Line of Sight</th><th>Fresnel Ratio</th></tr></thead>
      <tbody>{links_tbody}</tbody>
    </table>
  </section>
</div>
</body>
</html>"""


def export_gpx_waypoints(
    sites: Sequence[SiteCandidate],
    include_home: Optional[Coordinate] = None,
    home_name: str = "Home Node",
) -> str:
    """Generate standard GPX 1.1 XML string for handheld GPS and ATAK."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="MeshScout // Vermont Community Mesh Planner" '
        'xmlns="http://www.topografix.com/GPX/1/1" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:schemaLocation="http://www.topografix.com/GPX/1/1 http://www.topografix.com/GPX/1/1/gpx.xsd">',
        '  <metadata>',
        '    <name>MeshScout Planned Topology Waypoints</name>',
        '    <desc>Tactical LoRa repeater and node candidate waypoints generated by MeshScout.</desc>',
        '  </metadata>',
    ]

    if include_home is not None:
        lines.append(f'  <wpt lat="{include_home.lat:.6f}" lon="{include_home.lon:.6f}">')
        lines.append(f'    <ele>{include_home.elevation_m:.1f}</ele>')
        lines.append(f'    <name>{html.escape(home_name)}</name>')
        lines.append('    <desc>Designated mesh home base station</desc>')
        lines.append('    <sym>Residence</sym>')
        lines.append('    <type>Home Base</type>')
        lines.append('  </wpt>')

    for site in sites:
        total_elev = site.location.elevation_m + site.mast_height_m
        sym = "Tower" if "tower" in site.site_type.value else "Summit" if "mountain" in site.site_type.value else "Building"
        lines.append(f'  <wpt lat="{site.location.lat:.6f}" lon="{site.location.lon:.6f}">')
        lines.append(f'    <ele>{total_elev:.1f}</ele>')
        lines.append(f'    <name>{html.escape(site.name)} [{site.site_id}]</name>')
        lines.append(f'    <desc>Type: {site.site_type.value} | Mast: {site.mast_height_m:.0f}m AGL | ASL: {site.location.elevation_m:.0f}m</desc>')
        lines.append(f'    <sym>{sym}</sym>')
        lines.append(f'    <type>{site.site_type.value}</type>')
        lines.append('  </wpt>')

    lines.append('</gpx>')
    return '\n'.join(lines)


_KML_HEADER_LINES = [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<kml xmlns="http://www.opengis.net/kml/2.2">',
    '  <Document>',
    '    <name>MeshScout Mesh Network Topology</name>',
    '    <description>Community LoRa mesh candidates and point-to-point links</description>',
    '    <Style id="towerStyle"><IconStyle><color>ff85d025</color><scale>1.1</scale></IconStyle></Style>',
    '    <Style id="linkLineStyle"><LineStyle><color>ff85d025</color><width>2.5</width></LineStyle></Style>',
    '    <Folder>',
    '      <name>Repeater &amp; Node Sites</name>',
]


def _render_kml_site_placemark(site: SiteCandidate) -> List[str]:
    """Render KML Placemark lines for a single candidate site."""
    total_alt = site.location.elevation_m + site.mast_height_m
    return [
        '      <Placemark>',
        f'        <name>{html.escape(site.name)} [{site.site_id}]</name>',
        f'        <description><![CDATA[Type: {site.site_type.value}<br/>Mast: {site.mast_height_m:.0f}m AGL<br/>ASL: {site.location.elevation_m:.0f}m]]></description>',
        '        <styleUrl>#towerStyle</styleUrl>',
        '        <Point>',
        f'          <coordinates>{site.location.lon:.6f},{site.location.lat:.6f},{total_alt:.1f}</coordinates>',
        '        </Point>',
        '      </Placemark>',
    ]


def _render_kml_link_placemark(src: SiteCandidate, dst: SiteCandidate, margin_db: float) -> List[str]:
    """Render KML Placemark lines for a point-to-point RF link."""
    src_alt = src.location.elevation_m + src.mast_height_m
    dst_alt = dst.location.elevation_m + dst.mast_height_m
    return [
        '      <Placemark>',
        f'        <name>{html.escape(src.name)} &lt;-&gt; {html.escape(dst.name)}</name>',
        f'        <description>Estimated Link Margin: {margin_db:+.1f} dB</description>',
        '        <styleUrl>#linkLineStyle</styleUrl>',
        '        <LineString>',
        f'          <coordinates>{src.location.lon:.6f},{src.location.lat:.6f},{src_alt:.1f} {dst.location.lon:.6f},{dst.location.lat:.6f},{dst_alt:.1f}</coordinates>',
        '        </LineString>',
        '      </Placemark>',
    ]


def export_kml_document(
    sites: Sequence[SiteCandidate],
    active_links: Sequence[Tuple[SiteCandidate, SiteCandidate, float]] = (),
    include_home: Optional[Coordinate] = None,
    home_name: str = "Home Node",
) -> str:
    """Generate standard OGC KML 2.2 XML string for Google Earth and GIS."""
    lines = list(_KML_HEADER_LINES)
    if include_home is not None:
        lines.extend([
            '      <Placemark>',
            f'        <name>{html.escape(home_name)}</name>',
            '        <description>Designated home node base station</description>',
            f'        <Point><coordinates>{include_home.lon:.6f},{include_home.lat:.6f},{include_home.elevation_m:.1f}</coordinates></Point>',
            '      </Placemark>',
        ])
    for site in sites:
        lines.extend(_render_kml_site_placemark(site))
    lines.append('    </Folder>')

    if active_links:
        lines.extend(['    <Folder>', '      <name>Point-to-Point RF Links</name>'])
        for src, dst, margin_db in active_links:
            lines.extend(_render_kml_link_placemark(src, dst, margin_db))
        lines.append('    </Folder>')

    lines.extend(['  </Document>', '</kml>'])
    return '\n'.join(lines)


COT_SITE_TYPE: str = "a-f-G-I-U-T"


def export_atak_cot_xml(sites: Sequence[SiteCandidate], stale_minutes: int = 60) -> str:
    """Generate ATAK Cursor-on-Target (CoT) 2.0 XML string for candidate sites."""
    now = datetime.now(timezone.utc)
    stale_dt = now + timedelta(minutes=stale_minutes)
    time_str = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    stale_str = stale_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    root = ET.Element("events")
    for site in sites:
        event = ET.SubElement(
            root,
            "event",
            {
                "version": "2.0",
                "uid": f"MESHSCOUT-{site.site_id}",
                "type": COT_SITE_TYPE,
                "how": "h-e",
                "time": time_str,
                "start": time_str,
                "stale": stale_str,
            },
        )
        ET.SubElement(
            event,
            "point",
            {
                "lat": f"{site.location.lat:.6f}",
                "lon": f"{site.location.lon:.6f}",
                "hae": f"{site.location.elevation_m + site.mast_height_m:.1f}",
                "ce": "9999999.0",
                "le": "9999999.0",
            },
        )
        detail = ET.SubElement(event, "detail")
        ET.SubElement(detail, "contact", {"callsign": site.name})
        remarks = ET.SubElement(detail, "remarks")
        remarks.text = (
            f"site_id={site.site_id} "
            f"type={site.site_type.value} "
            f"mast_m={site.mast_height_m:.1f}"
        )

    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")


def _parse_csv_float(row: Dict[Any, Any], key: str, default: Optional[float] = None) -> float:
    """Parse a finite float from a CSV row, using default when blank."""
    raw = str(row.get(key) or "").strip()
    val = float(raw) if raw else default
    if val is None or not math.isfinite(val):
        raise ValueError("Numeric CSV fields must be finite.")
    return val


def _parse_bulk_csv_row(idx: int, row: Dict[Any, Any]) -> Result[SiteCandidate]:
    """Validate and parse a single CSV row into a SiteCandidate."""
    if None in row:
        return Result.fail(code="INVALID_CSV_ROW", message=f"Row {idx} has unexpected extra columns.")
    name = str(row.get("Name") or "").strip()
    if not name or not str(row.get("Lat") or "").strip() or not str(row.get("Lon") or "").strip():
        return Result.fail(code="INVALID_CSV_ROW", message=f"Row {idx} is missing required Name, Lat, or Lon value.")
    site_type_raw = str(row.get("SiteType") or "").strip()
    try:
        coord = Coordinate(
            lat=_parse_csv_float(row, "Lat"),
            lon=_parse_csv_float(row, "Lon"),
            elevation_m=_parse_csv_float(row, "ElevationM", 0.0),
        )
        return Result.success(
            SiteCandidate(
                site_id=f"CSV-{idx:03d}",
                name=name,
                location=coord,
                site_type=SiteType(site_type_raw) if site_type_raw else SiteType.CUSTOM,
                mast_height_m=_parse_csv_float(row, "MastM", 5.0),
            )
        )
    except (ValueError, TypeError) as exc:
        return Result.fail(code="INVALID_CSV_ROW", message=f"Row {idx} failed validation: {exc}")


def parse_bulk_sites_csv(
    csv_text: str,
    max_csv_bytes: int = 262_144,
    max_rows: int = 500,
) -> Result[List[SiteCandidate]]:
    """Parse and validate bulk candidate sites from CSV text."""
    byte_size = len(csv_text.encode("utf-8"))
    if byte_size > max_csv_bytes:
        return Result.fail(
            code="CSV_LIMIT_EXCEEDED",
            message=f"CSV payload ({byte_size} bytes) exceeds limit of {max_csv_bytes} bytes.",
        )

    stripped = csv_text.strip()
    if not stripped:
        return Result.fail(
            code="INVALID_CSV_ROW",
            message="CSV input is empty or missing required headers (Name, Lat, Lon).",
        )

    reader = csv.DictReader(io.StringIO(stripped))
    if not reader.fieldnames or not {"Name", "Lat", "Lon"}.issubset(set(reader.fieldnames)):
        return Result.fail(
            code="INVALID_CSV_ROW",
            message="CSV must include required columns: Name, Lat, Lon.",
        )

    rows = list(reader)
    if len(rows) > max_rows:
        return Result.fail(
            code="CSV_LIMIT_EXCEEDED",
            message=f"CSV row count ({len(rows)}) exceeds limit of {max_rows} rows.",
        )

    sites: List[SiteCandidate] = []
    for idx, row in enumerate(rows, start=1):
        row_res = _parse_bulk_csv_row(idx, row)
        if not row_res.ok or row_res.value is None:
            err = row_res.error
            return Result.fail(
                code=err.code if err else "INVALID_CSV_ROW",
                message=err.message if err else f"Row {idx} failed validation.",
            )
        sites.append(row_res.value)

    return Result.success(sites)


def export_link_matrix_csv(links: Sequence[Dict[str, Any]]) -> str:
    """Export point-to-point RF link metrics as a CSV matrix string."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        ["source_id", "target_id", "distance_km", "margin_db", "reachability_state"]
    )

    for link in links:
        if isinstance(link, LinkBudgetResult):
            writer.writerow(
                [
                    link.source_id,
                    link.target_id,
                    link.distance_km,
                    link.link_margin_db,
                    _reachability_value(link) or "",
                ]
            )
            continue

        margin = link["margin_db"] if "margin_db" in link else link.get("link_margin_db")
        reach = link.get("reachability_state")
        if isinstance(reach, ReachabilityState):
            reach_val: Any = reach.value
        elif reach is None:
            reach_val = ""
        else:
            reach_val = str(reach)

        writer.writerow(
            [
                "" if link.get("source_id") is None else link.get("source_id"),
                "" if link.get("target_id") is None else link.get("target_id"),
                "" if link.get("distance_km") is None else link.get("distance_km"),
                "" if margin is None else margin,
                reach_val,
            ]
        )

    return buf.getvalue()

