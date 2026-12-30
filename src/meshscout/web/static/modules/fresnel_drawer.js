/**
 * Bottom-center collapsed link summary pill (~580x44px) expanding into a
 * symmetric 3-column Terrain + 60% Fresnel SVG drawer with live hover scrub.
 */
import { badge, button, clear, el, kvRow, selectControl } from "./dom.js";
import { formatScrubReadout, renderFresnelSvg } from "./fresnel_svg.js";
import { icon, statusShape } from "./icons.js";
import {
  bearingDeg,
  classifyLinkTier,
  formatAzimuth,
  formatCoordPair,
  formatDb,
  formatDistanceKm,
  formatTiltDeg,
  shortLabel,
  signalFillPct,
} from "./rf_format.js";

function buildNodeColumn(side, site, other, meta, hwOptions, onChange) {
  const az = bearingDeg(site.location.lat, site.location.lon, other.location.lat, other.location.lon);
  const tilt = formatTiltDeg(site.location.elevation_m, site.mast_height_m, other.location.elevation_m, other.mast_height_m, meta.distKm);
  const stepMast = (delta) => onChange({ mast_m: Math.max(1, Math.min(120, Math.round(site.mast_height_m + delta))) });

  return el(
    "div",
    { className: "node-col" },
    el("div", { className: "node-col-title", text: site.name }),
    el("div", { className: "field-hint mono", text: formatCoordPair(site.location.lat, site.location.lon) }),
    selectControl(hwOptions, meta.preset || "RAK4631_SOLAR", {
      ariaLabel: `${side} hardware preset`,
      onChange: (val) => onChange({ preset: val }),
    }),
    kvRow("Azimuth", formatAzimuth(az)),
    kvRow("Tilt", tilt),
    el(
      "div",
      { className: "stepper-row" },
      el("span", { className: "kv-key", text: "Mast AGL" }),
      el(
        "span",
        { className: "stepper-btns" },
        button("-", { className: "", ariaLabel: `Decrease ${side} mast`, onClick: () => stepMast(-2) }),
        el("span", { className: "mono", style: { padding: "0 6px", fontSize: "11px" }, text: `${Math.round(site.mast_height_m)}m` }),
        button("+", { className: "", ariaLabel: `Increase ${side} mast`, onClick: () => stepMast(2) })
      )
    ),
    el("div", { className: "kv-row" }, el("span", { className: "kv-key", text: "Expected RX" }), el("span", { className: "kv-val mono", text: formatDb(meta.rxDbm, "dBm") })),
    el("div", { className: "signal-bar" }, el("div", { className: "signal-bar-fill", style: { width: `${signalFillPct(meta.rxDbm)}%` } }))
  );
}

function extractLinkMetrics(link) {
  const distKm = (link.fresnel_analysis?.total_distance_m || 0) / 1000;
  const marginDb = Number(link.link_budget?.link_margin_db ?? 0);
  const rxDbm = Number(link.link_budget?.rx_power_dbm ?? -110);
  const hasLos = link.fresnel_analysis?.has_line_of_sight !== false;
  return { distKm, marginDb, rxDbm, tierInfo: classifyLinkTier({ marginDb, hasLos }) };
}

function buildCollapsedPill(link, metrics, store) {
  const expand = () => store.setState({ fresnelExpanded: true }, "fresnel");
  return el(
    "div",
    {
      className: "link-pill",
      role: "button",
      tabindex: "0",
      "aria-label": "Expand Fresnel profile drawer",
      on: {
        click: expand,
        keydown: (ev) => { if (ev.key === "Enter" || ev.key === " ") expand(); },
      },
    },
    el("span", { className: "link-pill-end" }, statusShape(metrics.tierInfo.shape, 10), el("span", { text: shortLabel(link.source.name, 22) })),
    el(
      "span",
      { className: "link-pill-mid mono" },
      el("span", { text: formatDistanceKm(metrics.distKm) }),
      el("span", { text: formatDb(metrics.marginDb, "dB") }),
      badge(metrics.tierInfo.label, metrics.tierInfo.tier)
    ),
    el("span", { className: "link-pill-end is-target" }, el("span", { text: shortLabel(link.target.name, 22) }), icon("expand", 16))
  );
}

function buildExpandedPanel(link, metrics, store, onReevaluate) {
  const s = store.getState();
  const hwOpts = (s.presets.hardware || []).map((h) => ({ value: h.id || h.hardware_id || h, label: h.label || h.name || h.id || h }));
  const presetList = hwOpts.length ? hwOpts : ["RAK4631_SOLAR"];
  const scrubEl = el("div", { className: "fresnel-scrub-readout mono", text: formatScrubReadout(null) });
  const chartBox = el("div", { className: "fresnel-chart-box" });
  renderFresnelSvg(chartBox, link.profile_points || [], {
    tier: metrics.tierInfo.tier,
    onScrub: (pt) => { scrubEl.textContent = formatScrubReadout(pt); },
  });
  const surveyUrl = `/api/survey/${encodeURIComponent(link.source.site_id)}/${encodeURIComponent(link.target.site_id)}`;
  const summary = `${formatDistanceKm(metrics.distKm)} | Margin ${formatDb(metrics.marginDb, "dB")} | Min Clear ${Number(link.fresnel_analysis?.min_clearance_m ?? 0).toFixed(1)} m`;
  return el(
    "div",
    { className: "fresnel-panel" },
    el(
      "div",
      { className: "fresnel-topbar" },
      el("span", { style: { display: "inline-flex", gap: "8px", alignItems: "center" } }, badge(metrics.tierInfo.label, metrics.tierInfo.tier, statusShape(metrics.tierInfo.shape, 10)), el("span", { className: "mono", text: summary })),
      el(
        "div",
        { className: "btn-row" },
        el("a", { href: surveyUrl, target: "_blank", rel: "noopener noreferrer", className: "btn btn-sm", text: "Survey Dossier" }),
        button("Collapse", { className: "btn btn-sm", icon: icon("collapse", 14), onClick: () => store.setState({ fresnelExpanded: false }, "fresnel") }),
        button("", { className: "btn btn-sm", ariaLabel: "Close link", icon: icon("close", 14), onClick: () => store.setState({ activeLink: null, fresnelExpanded: false }, "activeLink") })
      )
    ),
    el(
      "div",
      { className: "fresnel-grid" },
      buildNodeColumn("origin", link.source, link.target, { distKm: metrics.distKm, rxDbm: metrics.rxDbm, preset: link.source_preset || s.preferences.hardware_preset }, presetList, (p) => onReevaluate("source", p)),
      el("div", { className: "fresnel-center" }, el("div", { className: "fresnel-metrics" }, el("span", { className: "section-title", text: "Terrain & 60% Fresnel Profile" }), el("span", { className: "mono field-hint", text: `k=${link.fresnel_analysis?.k_factor ?? 1.33} | ${link.fresnel_analysis?.frequency_mhz ?? 915} MHz` })), chartBox, scrubEl),
      buildNodeColumn("target", link.target, link.source, { distKm: metrics.distKm, rxDbm: metrics.rxDbm, preset: link.target_preset || s.preferences.hardware_preset }, presetList, (p) => onReevaluate("target", p))
    )
  );
}

export function mountFresnelDock(container, store, onReevaluate) {
  function render() {
    clear(container);
    const s = store.getState();
    if (!s.activeLink) {
      container.hidden = true;
      container.classList.remove("is-expanded");
      return;
    }
    container.hidden = false;
    const metrics = extractLinkMetrics(s.activeLink);
    container.classList.toggle("is-expanded", Boolean(s.fresnelExpanded));
    const node = s.fresnelExpanded
      ? buildExpandedPanel(s.activeLink, metrics, store, onReevaluate)
      : buildCollapsedPill(s.activeLink, metrics, store);
    container.appendChild(node);
  }
  render();
  return render;
}
