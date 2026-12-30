/**
 * Central immutable-style reactive state store for MeshScout v2.
 * Pure Layer 0 module: zero DOM or network side effects.
 */

const VALID_THEMES = new Set(["light", "dark", "system"]);
const VALID_MODES = new Set(["plan", "optimize", "live", "field"]);
const VALID_VIEWS = new Set(["map", "topology", "table"]);
const VALID_BASEMAPS = new Set(["opentopomap", "osm", "offline"]);

export function normalizeTheme(value) {
  return VALID_THEMES.has(value) ? value : "light";
}

export function createInitialState() {
  return {
    theme: "light",
    mode: "plan",
    drawerOpen: false,
    subTab: { plan: "home", optimize: "fabric", live: "telemetry", field: "solar" },
    viewMode: "map",
    airgapOffline: false,
    basemap: "offline",
    onlineReachable: null,
    activeTool: "select",
    activeLink: null,
    fresnelExpanded: false,
    selectedSiteId: null,
    searchQuery: "",
    hostedMode: false,
    clubToken: "",
    preferences: {
      home_name: "Home Node",
      home_lat: 44.4759,
      home_lon: -73.2121,
      home_elev_m: 61,
      home_height_agl_m: 10,
      hardware_preset: "RAK4631_SOLAR",
      protocol_profile: "MESHTASTIC_LONGFAST",
      season_profile: "SUMMER_FOLIAGE",
      last_region: "vt_chittenden",
    },
    maidenhead: "FN34jl",
    presets: { hardware: [], protocols: [], seasons: [], client_environments: [] },
    regions: [],
    counties: [],
    sites: [],
    towers: [],
    telemetryNodes: [],
    viewsheds: [],
    gapsReport: null,
    optimizeResult: null,
    fabricResult: null,
    resilienceResult: null,
    routeResult: null,
    corridorResult: null,
    homeCheckReport: null,
    layers: {
      sites: false,
      towers: false,
      telemetry: false,
      viewshed: false,
      gaps: false,
      routes: false,
      contours: true,
    },
    progress: { active: false, label: "", stage: "", percent: 0 },
    toast: null,
  };
}

export function createAppState(overrides = {}) {
  let current = {
    ...createInitialState(),
    ...overrides,
    layers: { ...createInitialState().layers, ...(overrides.layers || {}) },
  };
  const listeners = new Set();

  function emit(reason) {
    for (const fn of listeners) {
      fn(current, reason);
    }
  }

  return {
    getState() {
      return current;
    },
    setState(patch, reason = "update") {
      const next = typeof patch === "function" ? patch(current) : patch;
      current = { ...current, ...next };
      emit(reason);
      return current;
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

export function setTheme(store, theme) {
  const next = normalizeTheme(theme);
  return store.setState({ theme: next }, "theme");
}

export function setMode(store, mode, openDrawer = true) {
  const next = VALID_MODES.has(mode) ? mode : "plan";
  return store.setState({ mode: next, drawerOpen: openDrawer }, "mode");
}

export function setSubTab(store, mode, tab) {
  return store.setState(
    (s) => ({ subTab: { ...s.subTab, [mode]: tab } }),
    "subTab"
  );
}

export function setViewMode(store, viewMode) {
  const next = VALID_VIEWS.has(viewMode) ? viewMode : "map";
  return store.setState({ viewMode: next }, "viewMode");
}

export function setBasemap(store, basemap) {
  const next = VALID_BASEMAPS.has(basemap) ? basemap : "offline";
  return store.setState({ basemap: next }, "basemap");
}

export function toggleLayer(store, layerKey, forcedValue) {
  return store.setState((s) => {
    const cur = Boolean(s.layers[layerKey]);
    const nextVal = typeof forcedValue === "boolean" ? forcedValue : !cur;
    return { layers: { ...s.layers, [layerKey]: nextVal } };
  }, `layer:${layerKey}`);
}

export function setActiveLink(store, linkData, expanded = false) {
  return store.setState(
    { activeLink: linkData || null, fresnelExpanded: Boolean(linkData && expanded) },
    "activeLink"
  );
}

export function setProgress(store, active, label = "", stage = "", percent = 0) {
  return store.setState(
    { progress: { active: Boolean(active), label, stage, percent } },
    "progress"
  );
}
