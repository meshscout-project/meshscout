/**
 * Mode 1: Plan & Link panel (Workflows 1 & 2).
 */
import { apiRequest, buildQuery } from "./api.js";
import { badge, button, el, emptyState, fieldRow, kvRow, selectControl, textInput } from "./dom.js";
import { formatAzimuth, formatCoordPair, formatDb, formatDistanceKm, statusTone } from "./rf_format.js";

const PAGE_SIZE = 12;

export function buildPlanPanel(store, ctx) {
  const tab = store.getState().subTab.plan || "home";
  return tab === "sites" ? renderSitesTab(store, ctx) : renderHomeTab(store, ctx);
}

function buildHomeCard(store, ctx) {
  const s = store.getState();
  const p = s.preferences;
  let geocodeQuery = "";
  let mastVal = String(p.home_height_agl_m ?? 10);
  const runHomeCheck = async () => {
    const res = await apiRequest(store, "/api/home-check", { method: "POST", body: { home_height_agl_m: Number(mastVal) || 10 }, progressLabel: "Evaluating 360 home reach" });
    if (res.ok) store.setState({ homeCheckReport: res.data.report || res.data }, "homeCheck");
    else ctx.notify(res.error);
  };
  return el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "Home QTH & Elevation" }),
    kvRow("Name", p.home_name || "Home Node"),
    kvRow("Coordinates", formatCoordPair(p.home_lat, p.home_lon)),
    kvRow("Maidenhead", s.maidenhead || "--"),
    kvRow("Elevation", `${Math.round(p.home_elev_m || 0)} m ASL`),
    fieldRow("Address / Town / Grid", textInput({ placeholder: "Burlington, VT or FN34", onInput: (v) => { geocodeQuery = v; } })),
    fieldRow("Mast Height (m AGL)", textInput({ type: "number", value: mastVal, min: 1, max: 100, onInput: (v) => { mastVal = v; } })),
    el("div", { className: "btn-row" }, button("Set Home", { className: "btn btn-sm", onClick: () => geocodeQuery.trim() && ctx.onGeocode(geocodeQuery.trim()) }), button("Run 360 Home Check", { className: "btn btn-primary btn-sm", onClick: runHomeCheck }))
  );
}

function mapRegionOpts(items) {
  return (items || []).map((r) => ({ value: r.code || r.state_code || r.name || r.county || r, label: r.name || r.county || r.code || r }));
}

function buildRegionCard(store, ctx) {
  const s = store.getState();
  const sel = { state: "VT", county: "Chittenden" };
  const stateOpts = mapRegionOpts(s.regions);
  const countyOpts = mapRegionOpts(s.counties);
  const switchRegion = async () => {
    const res = await apiRequest(store, "/api/regions/switch", { method: "POST", body: { state: sel.state }, progressLabel: "Switching region" });
    if (res.ok) { ctx.mapEngine.fitBounds(res.data.bounds); await ctx.refreshSites(); }
    else ctx.notify(res.error);
  };
  const switchCounty = async () => {
    const res = await apiRequest(store, "/api/counties/switch", { method: "POST", body: { county: sel.county }, progressLabel: "Loading county sites" });
    if (res.ok) { ctx.mapEngine.fitBounds(res.data.bounds); if (Array.isArray(res.data.sites)) store.setState({ sites: res.data.sites }, "sites"); }
    else ctx.notify(res.error);
  };
  return el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "Region & County Viewport" }),
    el("div", { className: "field-grid-2" }, fieldRow("State / Province", selectControl(stateOpts.length ? stateOpts : ["VT"], sel.state, { onChange: (v) => { sel.state = v; } })), fieldRow("VT County", selectControl(countyOpts.length ? countyOpts : ["Chittenden"], sel.county, { onChange: (v) => { sel.county = v; } }))),
    el("div", { className: "btn-row" }, button("Switch Region", { className: "btn btn-sm", onClick: switchRegion }), button("Switch County", { className: "btn btn-sm", onClick: switchCounty }))
  );
}

function buildReachCard(store, ctx) {
  const ranked = store.getState().homeCheckReport?.ranked_towers || [];
  const reachList = el("div", { className: "list-stack" });
  if (!ranked.length) {
    reachList.appendChild(emptyState("No reach report yet", "Run 360 Home Check to rank nearby high sites."));
  } else {
    for (const item of ranked.slice(0, 10)) {
      const tone = item.link_margin_db >= 10 ? "clear" : item.link_margin_db >= 0 ? "marginal" : "blocked";
      reachList.appendChild(
        el(
          "div",
          { className: "site-card", on: { click: () => ctx.evaluateLinkToSite(item.site_id, true) } },
          el("div", { className: "site-card-head" }, el("span", { className: "site-card-title", text: `#${item.recommended_rank} ${item.name}` }), badge(formatDb(item.link_margin_db, "dB"), tone)),
          el("div", { className: "site-card-meta mono", text: `${formatAzimuth(item.azimuth_deg)} | ${formatDistanceKm(item.distance_km)} | ${item.has_line_of_sight ? "LOS" : "NLOS"}` })
        )
      );
    }
  }
  return el("div", { className: "section-card" }, el("h3", { className: "section-title", text: "Top Reachable Towers" }), reachList);
}

function renderHomeTab(store, ctx) {
  return el("div", { className: "list-stack", style: { gap: "10px" } }, buildHomeCard(store, ctx), buildRegionCard(store, ctx), buildReachCard(store, ctx));
}

function renderSitesTab(store, ctx) {
  const s = store.getState();
  const q = (s.searchQuery || "").trim().toLowerCase();
  const filtered = s.sites.filter((st) => !q || `${st.name} ${st.site_id}`.toLowerCase().includes(q));
  const maxPage = Math.max(0, Math.ceil(filtered.length / PAGE_SIZE) - 1);
  const safePage = Math.min(ctx.sitePage || 0, maxPage);
  const slice = filtered.slice(safePage * PAGE_SIZE, (safePage + 1) * PAGE_SIZE);
  const listWrap = el("div", { className: "list-stack" });
  if (!slice.length) listWrap.appendChild(emptyState("No matching sites", "Adjust search filter or switch region."));
  for (const site of slice) listWrap.appendChild(buildSiteCard(store, ctx, site));
  const pager = el(
    "div",
    { className: "kv-row" },
    button("Prev", { className: "btn btn-sm", disabled: safePage <= 0, onClick: () => ctx.setSitePage(safePage - 1) }),
    el("span", { className: "mono field-hint", text: `Page ${safePage + 1}/${maxPage + 1} (${filtered.length})` }),
    button("Next", { className: "btn btn-sm", disabled: safePage >= maxPage, onClick: () => ctx.setSitePage(safePage + 1) })
  );
  return el("div", { className: "list-stack", style: { gap: "10px" } }, el("div", { className: "section-card" }, el("h3", { className: "section-title", text: "Candidate & Active Sites" }), listWrap, pager), buildCustomSiteForm(store, ctx), buildViewshedCard(store, ctx));
}

function buildSiteCard(store, ctx, site) {
  const statusSel = selectControl(["candidate", "testing", "active_on_air", "blocked"], site.status || "candidate", {
    className: "input-select",
    ariaLabel: `Status for ${site.site_id}`,
    onChange: async (nextStatus) => {
      const res = await apiRequest(store, "/api/sites/status", { method: "POST", body: { site_id: site.site_id, status: nextStatus } });
      if (res.ok) await ctx.refreshSites();
      else ctx.notify(res.error);
    },
  });
  return el(
    "div",
    { className: "site-card" },
    el("div", { className: "site-card-head" }, el("span", { className: "site-card-title", text: site.name }), badge(String(site.status || "candidate").replaceAll("_", " "), statusTone(site.status))),
    el("div", { className: "site-card-meta mono", text: `${site.site_id} | ${Math.round(site.elevation_m || 0)}m | Score ${Math.round(site.composite_score || 0)}` }),
    el("div", { className: "btn-row", style: { marginTop: "4px" } }, button("Link Profile", { className: "btn btn-sm", onClick: () => ctx.evaluateLinkToSite(site.site_id, true) }), button("Viewshed", { className: "btn btn-sm", onClick: () => runSingleViewshed(store, ctx, site.site_id) }), statusSel)
  );
}

function buildCustomSiteForm(store, ctx) {
  const p = store.getState().preferences;
  const f = { name: "", lat: String(p.home_lat.toFixed(4)), lon: String(p.home_lon.toFixed(4)), mast: "12" };
  const elevOut = el("div", { className: "field-hint mono", text: "Drop pin on map or enter coordinates." });
  const sample = async () => {
    const res = await apiRequest(store, "/api/pins/sample-elevation", { method: "POST", body: { lat: Number(f.lat), lon: Number(f.lon) } });
    if (res.ok) elevOut.textContent = `Sampled: ${Math.round(res.data.elevation_m)} m ASL`; else ctx.notify(res.error);
  };
  const snap = async () => {
    const res = await apiRequest(store, `/api/v1/sites/highpoint${buildQuery({ lat: Number(f.lat), lon: Number(f.lon), radius_m: 500 })}`);
    if (res.ok) { const best = res.data.highpoint || res.data; elevOut.textContent = `Peak: ${Math.round(best.elevation_m || 0)} m`; } else ctx.notify(res.error);
  };
  const save = async () => {
    if (!f.name.trim()) return ctx.notify("Enter a site name first.");
    const res = await apiRequest(store, "/api/sites/custom", { method: "POST", body: { name: f.name.trim(), lat: Number(f.lat), lon: Number(f.lon), mast_height_m: Number(f.mast) || 10 } });
    if (res.ok) await ctx.refreshSites(); else ctx.notify(res.error);
  };
  return el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "Add Site / Highpoint Snap" }),
    fieldRow("Site Name", textInput({ placeholder: "Ridge Relay", onInput: (v) => { f.name = v; } })),
    el("div", { className: "field-grid-2" }, fieldRow("Latitude", textInput({ value: f.lat, onInput: (v) => { f.lat = v; } })), fieldRow("Longitude", textInput({ value: f.lon, onInput: (v) => { f.lon = v; } }))),
    fieldRow("Mast AGL (m)", textInput({ type: "number", value: f.mast, min: 1, max: 100, onInput: (v) => { f.mast = v; } })),
    elevOut,
    el("div", { className: "btn-row" }, button("Sample Elev", { className: "btn btn-sm", onClick: sample }), button("Snap Highpoint", { className: "btn btn-sm", onClick: snap }), button("Save Site", { className: "btn btn-primary btn-sm", onClick: save }))
  );
}

function buildViewshedCard(store, ctx) {
  let maxRange = "40";
  let direction = "downlink";
  const run = async () => {
    const res = await apiRequest(store, "/api/viewshed/composite", { method: "POST", body: { include_active_nodes: true, max_range_km: Number(maxRange) || 40, num_radials: 36, direction }, progressLabel: "Computing composite viewshed" });
    if (res.ok) {
      const vs = res.data.composite || res.data.composite_viewshed;
      store.setState((st) => ({ viewsheds: vs?.individual_viewsheds || [vs], layers: { ...st.layers, viewshed: true } }), "viewshed");
      ctx.mapEngine.scheduleRender();
    } else ctx.notify(res.error);
  };
  return el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "Composite Viewshed" }),
    el("div", { className: "field-grid-2" }, fieldRow("Max Range (km)", textInput({ type: "number", value: maxRange, min: 5, max: 120, onInput: (v) => { maxRange = v; } })), fieldRow("Direction", selectControl(["downlink", "uplink", "two_way"], direction, { onChange: (v) => { direction = v; } }))),
    button("Compute Active Composite", { className: "btn btn-primary btn-sm", onClick: run })
  );
}

async function runSingleViewshed(store, ctx, siteId) {
  const res = await apiRequest(store, "/api/viewshed", { method: "POST", body: { site_id: siteId, max_range_km: 40, num_radials: 48 }, progressLabel: `Computing viewshed for ${siteId}` });
  if (res.ok && res.data?.viewshed) {
    store.setState((st) => ({ viewsheds: [res.data.viewshed], layers: { ...st.layers, viewshed: true } }), "viewshed");
    ctx.mapEngine.scheduleRender();
  } else ctx.notify(res.error);
}
