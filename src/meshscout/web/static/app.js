/**
 * MeshScout Workbench v2 entrypoint.
 * Coordinates state, backend bootstrap, map engine, UISP chrome, 4 mode drawers, and shortcuts.
 */
import { apiRequest } from "./modules/api.js";
import { mountHeader } from "./modules/chrome_header.js";
import { mountFloatingTools, mountRail } from "./modules/chrome_rail.js";
import { button, clear, el } from "./modules/dom.js";
import { mountFresnelDock } from "./modules/fresnel_drawer.js";
import { icon } from "./modules/icons.js";
import { createMapEngine } from "./modules/map_engine.js";
import { buildFieldPanel } from "./modules/panel_field.js";
import { buildLivePanel } from "./modules/panel_live.js";
import { buildOptimizePanel, renderViewOverlay } from "./modules/panel_optimize.js";
import { buildPlanPanel } from "./modules/panel_plan.js";
import { createAppState, setActiveLink, setMode, setSubTab, setTheme } from "./modules/state.js";

const MODE_META = {
  plan: { title: "Plan & Link", tabs: [{ id: "home", label: "Home & Reach" }, { id: "sites", label: "Sites & Viewshed" }] },
  optimize: { title: "Optimize & Fabric", tabs: [{ id: "fabric", label: "Optimizer & Fabric" }, { id: "advisor", label: "RF Advisor & EIRP" }] },
  live: { title: "Live Mesh", tabs: [{ id: "telemetry", label: "Telemetry & Ingest" }, { id: "calibration", label: "Calibration & Gaps" }] },
  field: { title: "Field Ops", tabs: [{ id: "solar", label: "Solar & Provision" }, { id: "packs", label: "Packs & Field Kit" }] },
};

function applyThemeAttr(themeChoice) {
  let resolved = themeChoice;
  if (themeChoice === "system") {
    resolved = window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  document.documentElement.dataset.theme = resolved === "dark" ? "dark" : "light";
}

function renderProgressToast(toastEl, store) {
  const { progress, toast } = store.getState();
  if (progress.active) {
    toastEl.hidden = false;
    clear(toastEl);
    toastEl.appendChild(el("span", { text: progress.label || "Working" }));
    toastEl.appendChild(el("span", { className: "progress-track" }, el("span", { className: "progress-bar", style: { width: `${Math.max(15, progress.percent || 45)}%` } })));
    return;
  }
  if (toast) {
    toastEl.hidden = false;
    clear(toastEl);
    toastEl.appendChild(el("span", { text: toast }));
    return;
  }
  toastEl.hidden = true;
}

function renderDrawer(drawerEl, store, ctx) {
  const s = store.getState();
  if (!s.drawerOpen) { drawerEl.hidden = true; return; }
  drawerEl.hidden = false;
  clear(drawerEl);
  const meta = MODE_META[s.mode] || MODE_META.plan;
  const activeTab = s.subTab[s.mode] || meta.tabs[0].id;
  const head = el("div", { className: "drawer-header" }, el("h2", { className: "drawer-title", text: meta.title }), button("", { className: "icon-btn", ariaLabel: "Close drawer", icon: icon("close", 16), onClick: () => store.setState({ drawerOpen: false }, "drawer") }));
  const tabs = el("div", { className: "subtab-bar", role: "tablist" }, ...meta.tabs.map((t) => el("button", { type: "button", role: "tab", className: `subtab-btn ${activeTab === t.id ? "is-active" : ""}`, text: t.label, on: { click: () => setSubTab(store, s.mode, t.id) } })));
  const body = el("div", { className: "drawer-body" });
  const panelMap = { plan: buildPlanPanel, optimize: buildOptimizePanel, live: buildLivePanel, field: buildFieldPanel };
  body.appendChild((panelMap[s.mode] || buildPlanPanel)(store, ctx));
  drawerEl.appendChild(head);
  drawerEl.appendChild(tabs);
  drawerEl.appendChild(body);
}

function createContext(store, drawerEl, notify) {
  let sitePage = 0;
  const ctx = {
    get sitePage() { return sitePage; },
    setSitePage: (p) => { sitePage = Math.max(0, p); renderDrawer(drawerEl, store, ctx); },
    notify,
    refreshSites: async () => {
      const res = await apiRequest(store, "/api/sites");
      if (res.ok) store.setState({ sites: res.data.sites || [] }, "sites");
    },
    evaluateLinkPayload: async (payload, expanded = false) => {
      const res = await apiRequest(store, "/api/link", { method: "POST", body: payload, progressLabel: "Computing ITM & Fresnel profile" });
      if (res.ok) { setActiveLink(store, res.data, expanded); ctx.mapEngine.scheduleRender(); }
      else notify(res.error);
    },
    evaluateLinkToSite: (siteId, expanded = false) => ctx.evaluateLinkPayload({ target_site_id: siteId }, expanded),
    onGeocode: async (query) => {
      const res = await apiRequest(store, "/api/geocode", { method: "POST", body: { query, set_as_home: true }, progressLabel: "Geocoding location" });
      if (!res.ok) return notify(res.error);
      store.setState({ preferences: res.data.preferences || store.getState().preferences, maidenhead: res.data.maidenhead || "" }, "prefs");
      const loc = res.data.location?.coordinate;
      if (loc) ctx.mapEngine.setView(loc.lat, loc.lon, 11);
      ctx.mapEngine.scheduleRender();
    },
    onLoadTowers: async () => {
      const b = ctx.mapEngine?.map?.getBounds?.();
      const qs = b ? `?min_lat=${b.getSouth()}&max_lat=${b.getNorth()}&min_lon=${b.getWest()}&max_lon=${b.getEast()}&limit=500` : "?limit=500";
      const res = await apiRequest(store, `/api/towers/search${qs}`);
      if (res.ok) store.setState({ towers: res.data.towers || [] }, "towers");
    },
    onViewportTowers: (() => {
      let timer = null;
      return (bounds) => {
        clearTimeout(timer);
        timer = setTimeout(async () => {
          const qs = `?min_lat=${bounds.getSouth()}&max_lat=${bounds.getNorth()}&min_lon=${bounds.getWest()}&max_lon=${bounds.getEast()}&limit=500`;
          const res = await apiRequest(store, `/api/towers/search${qs}`);
          if (res.ok) store.setState({ towers: res.data.towers || [] }, "towers");
        }, 350);
      };
    })(),
    onLoadTelemetry: async () => {
      const res = await apiRequest(store, "/api/telemetry/nodes");
      if (res.ok) store.setState({ telemetryNodes: res.data.nodes || [] }, "telemetry");
    },
  };
  return ctx;
}

function handleMapClick(latlng, store, ctx) {
  const tool = store.getState().activeTool;
  if (tool === "link" || tool === "pin") {
    ctx.evaluateLinkPayload({ target_lat: latlng.lat, target_lon: latlng.lng }, tool === "link");
    store.setState({ activeTool: "select" }, "tool");
  } else if (tool === "highpoint") {
    apiRequest(store, `/api/v1/sites/highpoint?lat=${latlng.lat}&lon=${latlng.lng}&radius_m=500`).then((res) => {
      ctx.notify(res.ok ? `Highpoint: ${Math.round(res.data.elevation_m || res.data.highpoint?.elevation_m || 0)} m ASL` : res.error);
    });
    store.setState({ activeTool: "select" }, "tool");
  }
}

function bindGlobalShortcuts(store, popoverLayer, headerApi, tools, mapEngine) {
  const modeKeys = { 1: "plan", 2: "optimize", 3: "live", 4: "field" };
  document.addEventListener("keydown", (ev) => {
    if (["INPUT", "TEXTAREA", "SELECT"].includes(ev.target.tagName)) { if (ev.key === "Escape") ev.target.blur(); return; }
    if (ev.key === "Escape") { clear(popoverLayer); store.setState({ drawerOpen: false }, "drawer"); }
    else if (ev.key === "/") { ev.preventDefault(); headerApi.focusSearch(); }
    else if (modeKeys[ev.key]) setMode(store, modeKeys[ev.key], true);
    else if (ev.key.toLowerCase() === "t") {
      const next = store.getState().theme === "dark" ? "light" : "dark";
      setTheme(store, next); localStorage.setItem("meshscout_v2_theme", next); applyThemeAttr(next); mapEngine.applyBasemapMode(store.getState().basemap);
    } else if (ev.key.toLowerCase() === "f" && store.getState().activeLink) {
      store.setState({ fresnelExpanded: !store.getState().fresnelExpanded }, "fresnel");
    } else if (ev.key.toLowerCase() === "l") {
      const btn = document.querySelector("[aria-label='Open map layers popover']");
      if (btn) tools.openLayersPopover(btn);
    }
  });
  document.addEventListener("click", (ev) => {
    if (!ev.target.closest(".popover-card") && !ev.target.closest("[aria-label*='theme'], [aria-label*='RF profile'], [aria-label*='export'], [aria-label*='layers']")) clear(popoverLayer);
  });
}

async function loadBootstrapState(store, mapEngine) {
  const [statusRes, stateRes, presetRes, regRes, ctyRes, sitesRes] = await Promise.all([
    apiRequest(store, "/api/status"),
    apiRequest(store, "/api/state"),
    apiRequest(store, "/api/presets"),
    apiRequest(store, "/api/regions"),
    apiRequest(store, "/api/counties"),
    apiRequest(store, "/api/sites"),
  ]);
  store.setState({
    hostedMode: Boolean(statusRes.data?.hosted_mode),
    preferences: stateRes.data?.preferences || store.getState().preferences,
    maidenhead: stateRes.data?.maidenhead || store.getState().maidenhead,
    presets: presetRes.ok ? presetRes.data : store.getState().presets,
    regions: regRes.ok ? regRes.data.states || [] : [],
    counties: ctyRes.ok ? ctyRes.data.counties || [] : [],
    sites: sitesRes.ok ? sitesRes.data.sites || [] : [],
  }, "sites");
  const p = store.getState().preferences;
  mapEngine.setView(p.home_lat || 44.4759, p.home_lon || -73.2121, 9);
  await mapEngine.initBasemap();
}

function handleFresnelReeval(store, ctx, side, patch) {
  const link = store.getState().activeLink;
  if (!link) return;
  ctx.evaluateLinkPayload({
    source_site_id: link.source.site_id,
    target_site_id: link.target.site_id,
    source_mast_m: side === "source" && patch.mast_m ? patch.mast_m : link.source.mast_height_m,
    target_mast_m: side === "target" && patch.mast_m ? patch.mast_m : link.target.mast_height_m,
    source_preset: side === "source" && patch.preset ? patch.preset : link.source_preset,
    target_preset: side === "target" && patch.preset ? patch.preset : link.target_preset,
  }, true);
}

async function boot() {
  const store = createAppState();
  setTheme(store, localStorage.getItem("meshscout_v2_theme") || "light");
  applyThemeAttr(store.getState().theme);
  const popoverLayer = document.getElementById("popover-layer");
  const drawerEl = document.getElementById("mode-drawer");
  const overlayEl = document.getElementById("view-overlay");
  const toastEl = document.getElementById("progress-toast");
  let toastTimer = null;
  const notify = (msg) => {
    clearTimeout(toastTimer);
    store.setState({ toast: String(msg) }, "toast");
    toastTimer = setTimeout(() => store.setState({ toast: null }, "toast"), 3200);
  };
  const ctx = createContext(store, drawerEl, notify);
  const mapEngine = createMapEngine(document.getElementById("map-canvas"), store, {
    onSelectSite: (site) => ctx.evaluateLinkToSite(site.site_id, false),
    onHomeClick: () => setMode(store, "plan", true),
    onViewportTowers: (bounds) => ctx.onViewportTowers(bounds),
    onMapClick: (latlng) => handleMapClick(latlng, store, ctx),
  });
  ctx.mapEngine = mapEngine;
  const headerApi = mountHeader(document.getElementById("top-header"), popoverLayer, store, {
    onGeocode: ctx.onGeocode,
    onThemeApplied: (id) => { localStorage.setItem("meshscout_v2_theme", id); applyThemeAttr(id); mapEngine.applyBasemapMode(store.getState().basemap); },
    onExportCot: async () => {
      const res = await apiRequest(store, "/api/v1/export/cot", { method: "POST", body: { region: store.getState().preferences.last_region || "vt_chittenden" } });
      notify(res.ok ? "ATAK CoT 2.0 XML generated." : res.error);
    },
  });
  const renderRail = mountRail(document.getElementById("left-rail"), store);
  const tools = mountFloatingTools(document.getElementById("floating-top-left"), document.getElementById("floating-top-right"), popoverLayer, store, mapEngine, ctx);
  const renderFresnel = mountFresnelDock(document.getElementById("fresnel-dock"), store, (s, p) => handleFresnelReeval(store, ctx, s, p));
  store.subscribe((_s, reason) => {
    renderRail(); tools.render(); renderFresnel(); renderProgressToast(toastEl, store);
    if (reason !== "progress" && reason !== "toast") { renderDrawer(drawerEl, store, ctx); renderViewOverlay(overlayEl, store, ctx); }
    if (reason.startsWith("layer:") || ["sites", "towers", "telemetry", "prefs", "activeLink"].includes(reason)) mapEngine.scheduleRender();
  });
  bindGlobalShortcuts(store, popoverLayer, headerApi, tools, mapEngine);
  await loadBootstrapState(store, mapEngine);
}

boot();
