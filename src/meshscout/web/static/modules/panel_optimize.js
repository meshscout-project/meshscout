/**
 * Mode 2: Optimize & Fabric panel (Workflows 3 & 4) plus Topology & Device Table overlays.
 */
import { apiRequest, buildQuery } from "./api.js";
import { badge, button, clear, el, emptyState, fieldRow, kvRow, selectControl, textInput } from "./dom.js";
import { formatStageTiming, statusTone } from "./rf_format.js";
import { setViewMode } from "./state.js";
import { renderTopologySvg } from "./topology_svg.js";

export function buildOptimizePanel(store, ctx) {
  const tab = store.getState().subTab.optimize || "fabric";
  return tab === "advisor" ? renderAdvisorTab(store, ctx) : renderFabricTab(store, ctx);
}

function buildOptimizerCard(store, ctx) {
  const s = store.getState();
  const cfg = { minCov: "0.85", maxRep: "5" };
  const region = s.preferences.last_region || "vt_chittenden";
  const optOut = s.optimizeResult
    ? el("div", { className: "list-stack" }, kvRow("Achieved Coverage", `${Math.round((s.optimizeResult.achieved_coverage_fraction || 0) * 100)}%`), kvRow("Selected Repeaters", String((s.optimizeResult.selected_repeaters || []).length)), el("div", { className: "field-hint mono", text: formatStageTiming(s.optimizeResult.stage_timing_ms) }))
    : emptyState("No optimization run", "Run Backbone Optimizer to compute set-cover placement.");
  const runOpt = async () => {
    const res = await apiRequest(store, "/api/optimize", { method: "POST", body: { min_coverage: Number(cfg.minCov) || 0.85, max_repeaters: Number(cfg.maxRep) || 5 }, progressLabel: "Solving backbone set-cover" });
    if (res.ok) store.setState({ optimizeResult: res.data }, "optimize"); else ctx.notify(res.error);
  };
  const runFabric = async () => {
    const res = await apiRequest(store, "/api/v1/topology/fabric", { method: "POST", body: { region }, progressLabel: "Planning tiered RF fabric" });
    if (res.ok) store.setState({ fabricResult: res.data }, "fabric"); else ctx.notify(res.error);
  };
  const runRes = async () => {
    const res = await apiRequest(store, "/api/v1/topology/resilience", { method: "POST", body: { region }, progressLabel: "Analyzing SPOFs & bridges" });
    if (res.ok) store.setState({ resilienceResult: res.data }, "resilience"); else ctx.notify(res.error);
  };
  return el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "Backbone Set-Cover Optimizer" }),
    el("div", { className: "field-grid-2" }, fieldRow("Target Coverage", textInput({ type: "number", value: cfg.minCov, step: "0.05", min: 0.1, max: 1, onInput: (v) => { cfg.minCov = v; } })), fieldRow("Max Repeaters", textInput({ type: "number", value: cfg.maxRep, min: 1, max: 20, onInput: (v) => { cfg.maxRep = v; } }))),
    el("div", { className: "btn-row" }, button("Optimize Backbone", { className: "btn btn-primary btn-sm", onClick: runOpt }), button("Plan Tiered Fabric", { className: "btn btn-sm", onClick: runFabric }), button("Check Resilience", { className: "btn btn-sm", onClick: runRes })),
    optOut
  );
}

function buildRouteCard(store, ctx) {
  const s = store.getState();
  const siteIds = s.sites.map((x) => x.site_id);
  const picks = { origin: siteIds[0] || "HOME-NODE", dest: siteIds[1] || siteIds[0] || "HOME-NODE" };
  const findRoute = async () => {
    const res = await apiRequest(store, "/api/mesh/route", { method: "POST", body: { origin_site_id: picks.origin, destination_site_id: picks.dest, max_hops: 4 }, progressLabel: "Finding optimal mesh path" });
    if (res.ok) { store.setState((st) => ({ routeResult: res.data.route, layers: { ...st.layers, routes: true } }), "route"); ctx.mapEngine.scheduleRender(); }
    else ctx.notify(res.error);
  };
  const evalCorridor = async () => {
    const res = await apiRequest(store, "/api/backhaul/corridor", { method: "POST", body: { site_ids: [picks.origin, picks.dest].filter(Boolean) }, progressLabel: "Evaluating corridor" });
    if (res.ok) store.setState({ corridorResult: res.data.corridor }, "corridor"); else ctx.notify(res.error);
  };
  const spofs = s.resilienceResult?.spof_site_ids || s.resilienceResult?.articulation_points || [];
  return el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "Multi-Hop Route & Corridor" }),
    el("div", { className: "field-grid-2" }, fieldRow("Origin", selectControl(siteIds.length ? siteIds : ["HOME-NODE"], picks.origin, { onChange: (v) => { picks.origin = v; } })), fieldRow("Destination", selectControl(siteIds.length ? siteIds : ["HOME-NODE"], picks.dest, { onChange: (v) => { picks.dest = v; } }))),
    el("div", { className: "btn-row" }, button("Find Route", { className: "btn btn-primary btn-sm", onClick: findRoute }), button("Evaluate Corridor", { className: "btn btn-sm", onClick: evalCorridor })),
    s.routeResult ? kvRow("Route Hops", String((s.routeResult.hops || []).length)) : null,
    s.resilienceResult ? kvRow("SPOF Nodes", String(spofs.length)) : null
  );
}

function renderFabricTab(store, ctx) {
  const vm = store.getState().viewMode;
  const viewRow = el(
    "div",
    { className: "btn-row" },
    button("Map Canvas", { className: `btn btn-sm ${vm === "map" ? "btn-primary" : ""}`, onClick: () => setViewMode(store, "map") }),
    button("Topology Graph", { className: `btn btn-sm ${vm === "topology" ? "btn-primary" : ""}`, onClick: () => setViewMode(store, "topology") }),
    button("Device Table", { className: `btn btn-sm ${vm === "table" ? "btn-primary" : ""}`, onClick: () => setViewMode(store, "table") })
  );
  return el("div", { className: "list-stack", style: { gap: "10px" } }, el("div", { className: "section-card" }, el("h3", { className: "section-title", text: "Canvas Mode" }), viewRow), buildOptimizerCard(store, ctx), buildRouteCard(store, ctx));
}

function buildAdvisorCards(store, ctx, show) {
  const siteIds = store.getState().sites.map((x) => x.site_id);
  const f = { target: siteIds[0] || "VT-CHIT-MANS-01", tx: "20", gain: "3", channel: "LongFast" };
  const callAndShow = async (url, opts) => {
    const res = await apiRequest(store, url, opts);
    if (res.ok) show(res.data); else ctx.notify(res.error);
  };
  const advisors = el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "Role, Airtime & Co-Site Desense" }),
    fieldRow("Target Site", selectControl(siteIds.length ? siteIds : [f.target], f.target, { onChange: (v) => { f.target = v; } })),
    el(
      "div",
      { className: "btn-row" },
      button("Role & Airtime", { className: "btn btn-sm", onClick: () => callAndShow("/api/advisor/role-airtime", { method: "POST", body: { site_id: f.target } }) }),
      button("Co-Site Desense", { className: "btn btn-sm", onClick: () => callAndShow("/api/v1/rf/cosite-desense", { method: "POST", body: { site_id: f.target } }) }),
      button("Archetype", { className: "btn btn-sm", onClick: () => callAndShow(`/api/v1/archetypes/${encodeURIComponent(f.target)}/evaluate`) })
    )
  );
  const regCard = el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "Regulatory EIRP & Channel Slot" }),
    el("div", { className: "field-grid-2" }, fieldRow("TX Power (dBm)", textInput({ type: "number", value: f.tx, onInput: (v) => { f.tx = v; } })), fieldRow("Antenna Gain (dBi)", textInput({ type: "number", value: f.gain, onInput: (v) => { f.gain = v; } }))),
    fieldRow("Meshtastic Channel", textInput({ value: f.channel, onInput: (v) => { f.channel = v; } })),
    el("div", { className: "btn-row" }, button("Check EIRP", { className: "btn btn-primary btn-sm", onClick: () => callAndShow(`/api/v1/regulatory/eirp${buildQuery({ tx_power_dbm: f.tx, antenna_gain_dbi: f.gain })}`) }), button("Compute Slot", { className: "btn btn-sm", onClick: () => callAndShow(`/api/v1/channel/slot${buildQuery({ channel: f.channel, region: "US" })}`) }))
  );
  return [advisors, regCard];
}

function renderAdvisorTab(store, ctx) {
  const resultBox = el("pre", { className: "code-block", text: "Run an advisor or regulatory check to view structured output." });
  const [advisors, regCard] = buildAdvisorCards(store, ctx, (obj) => { resultBox.textContent = JSON.stringify(obj, null, 2); });
  return el("div", { className: "list-stack", style: { gap: "10px" } }, advisors, regCard, resultBox);
}

function graphFromRoute(hops, spofs) {
  const nodeMap = new Map();
  const edges = [];
  const addNode = (site) => {
    if (!site?.site_id || nodeMap.has(site.site_id)) return;
    nodeMap.set(site.site_id, { id: site.site_id, label: site.name || site.site_id, sublabel: "hop", role: "relay", isSpof: spofs.includes(site.site_id) });
  };
  for (const hop of hops) {
    addNode(hop.source);
    addNode(hop.target);
    const m = Number(hop.link_margin_db ?? 0);
    edges.push({ source: hop.source?.site_id, target: hop.target?.site_id, tier: m < 0 ? "blocked" : m < 10 ? "marginal" : "clear", label: `${m >= 0 ? "+" : ""}${m.toFixed(1)} dB` });
  }
  return { nodes: [...nodeMap.values()], edges };
}

function graphFromOptimizer(reps, bridgeEdges, spofs) {
  const nodes = reps.map((r, idx) => ({
    id: r.site_id,
    label: r.name || r.site_id,
    sublabel: `${Math.round(r.elevation_m || 0)}m | cov ${Math.round((r.cumulative_coverage_fraction || 0) * 100)}%`,
    role: idx === 0 ? "hub" : "relay",
    isSpof: spofs.includes(r.site_id),
  }));
  const ids = new Set(nodes.map((n) => n.id));
  const edges = [];
  for (const b of bridgeEdges || []) {
    const src = b.source || b[0];
    const tgt = b.target || b[1];
    if (ids.has(src) && ids.has(tgt)) edges.push({ source: src, target: tgt, tier: "marginal", label: "bridge" });
  }
  if (!edges.length) {
    for (let i = 1; i < reps.length; i += 1) edges.push({ source: reps[i - 1].site_id, target: reps[i].site_id, tier: "clear", label: `step ${i}` });
  }
  return { nodes, edges };
}

function extractSolverGraph(s) {
  const spofs = s.resilienceResult?.spof_site_ids || s.resilienceResult?.articulation_points || [];
  if (s.routeResult?.hops?.length) return graphFromRoute(s.routeResult.hops, spofs);
  if (s.optimizeResult?.selected_repeaters?.length) {
    return graphFromOptimizer(s.optimizeResult.selected_repeaters, s.resilienceResult?.bridge_edges, spofs);
  }
  return { nodes: [], edges: [] };
}

function buildTopologyCard(s, ctx) {
  const { nodes, edges } = extractSolverGraph(s);
  if (!nodes.length) {
    return el(
      "div",
      { className: "section-card", style: { flex: "1", justifyContent: "center" } },
      emptyState(
        "No solver topology computed yet",
        "Run Backbone Optimizer, Check Resilience, or Find Route in Optimize & Fabric to inspect computed multi-hop paths, link margins, and single-point-of-failure (SPOF) nodes."
      )
    );
  }
  const svgBox = el("div", { className: "section-card", style: { flex: "1", justifyContent: "center" } });
  renderTopologySvg(svgBox, nodes, edges, { onSelectNode: (node) => ctx.evaluateLinkToSite(node.id, true) });
  return svgBox;
}

function buildSiteTableCard(s, store, ctx) {
  const tbody = el("tbody");
  for (const st of s.sites) {
    tbody.appendChild(
      el("tr", null, el("td", { className: "mono", text: st.site_id }), el("td", { text: st.name }), el("td", null, badge(String(st.status || "candidate").replaceAll("_", " "), statusTone(st.status))), el("td", { className: "mono", text: `${Math.round(st.elevation_m || 0)} m` }), el("td", { className: "mono", text: `${Math.round(st.mast_height_m || 0)} m` }), el("td", { className: "mono", text: String(Math.round(st.composite_score || 0)) }), el("td", null, button("Inspect Link", { className: "btn btn-sm", onClick: () => { setViewMode(store, "map"); ctx.evaluateLinkToSite(st.site_id, true); } })))
    );
  }
  const table = el("table", { className: "data-table" }, el("thead", null, el("tr", null, ...["Site ID", "Name", "Status", "Elev ASL", "Mast", "Score", "Action"].map((h) => el("th", { text: h })))), tbody);
  return el("div", { className: "data-table-wrap" }, table);
}

export function renderViewOverlay(overlayEl, store, ctx) {
  const s = store.getState();
  if (s.viewMode === "map") { overlayEl.hidden = true; return; }
  overlayEl.hidden = false;
  clear(overlayEl);
  overlayEl.appendChild(el("div", { className: "fresnel-metrics", style: { marginBottom: "12px" } }, el("h2", { className: "drawer-title", text: s.viewMode === "topology" ? "Schematic Network Topology" : "Site & Hardware Registry" }), button("Return to Map", { className: "btn btn-sm", onClick: () => setViewMode(store, "map") })));
  overlayEl.appendChild(s.viewMode === "topology" ? buildTopologyCard(s, ctx) : buildSiteTableCard(s, store, ctx));
}
