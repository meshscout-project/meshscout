/**
 * 48px slim left mode rail, top-left floating tool pill, and top-right counter pill.
 */
import { button, checkboxControl, clear, el } from "./dom.js";
import { icon } from "./icons.js";
import { setBasemap, setMode, setViewMode, toggleLayer } from "./state.js";

const MODES = [
  { id: "plan", label: "Plan & Link (1)", ico: "plan" },
  { id: "optimize", label: "Optimize & Fabric (2)", ico: "optimize" },
  { id: "live", label: "Live Mesh (3)", ico: "live" },
  { id: "field", label: "Field Ops (4)", ico: "field" },
];

const BASEMAP_OPTIONS = [
  { id: "opentopomap", label: "OpenTopoMap (Online)" },
  { id: "osm", label: "OSM Streets (Online)" },
  { id: "offline", label: "Offline Vector + DEM Topo" },
];

const OVERLAY_OPTIONS = [
  ["sites", "Candidate Sites"],
  ["towers", "FCC / ISED / Civic Towers"],
  ["telemetry", "Live Telemetry Nodes"],
  ["viewshed", "Viewshed Polygons"],
  ["gaps", "MQTT Coverage Gaps"],
  ["routes", "Mesh Routes & Fabric"],
];

export function mountRail(railEl, store) {
  function render() {
    clear(railEl);
    const s = store.getState();
    for (const m of MODES) {
      const active = s.mode === m.id && s.drawerOpen;
      railEl.appendChild(
        button("", {
          className: `rail-btn ${active ? "is-active" : ""}`,
          title: m.label,
          ariaLabel: m.label,
          ariaPressed: active ? "true" : "false",
          icon: icon(m.ico, 18),
          onClick: () => (active ? store.setState({ drawerOpen: false }, "drawer") : setMode(store, m.id, true)),
        })
      );
    }
  }
  render();
  return render;
}

function showLayersPopover(layer, anchor, store, mapEngine, handlers) {
  clear(layer);
  const s = store.getState();
  const card = el("div", { className: "popover-card", role: "dialog", "aria-label": "Map layers" }, el("div", { className: "section-title", text: "Basemap" }));
  for (const bm of BASEMAP_OPTIONS) {
    card.appendChild(
      el("button", {
        type: "button",
        className: `popover-item ${s.basemap === bm.id ? "is-active" : ""}`,
        text: bm.label,
        on: {
          click: () => {
            store.setState({ airgapOffline: bm.id === "offline" }, "airgap");
            setBasemap(store, bm.id);
            mapEngine.applyBasemapMode(bm.id);
            clear(layer);
          },
        },
      })
    );
  }
  card.appendChild(el("div", { className: "section-title", text: "Overlay Layers" }));
  for (const [key, label] of OVERLAY_OPTIONS) {
    card.appendChild(
      checkboxControl(label, s.layers[key], (checked) => {
        toggleLayer(store, key, checked);
        if (checked && key === "towers" && handlers.onLoadTowers) handlers.onLoadTowers();
        if (checked && key === "telemetry" && handlers.onLoadTelemetry) handlers.onLoadTelemetry();
        mapEngine.scheduleRender();
      })
    );
  }
  const r = anchor.getBoundingClientRect();
  card.style.top = `${r.bottom + 6}px`;
  card.style.left = `${Math.max(8, r.left)}px`;
  layer.appendChild(card);
}

function buildToolBtn(icoName, title, active, onClick) {
  return button("", { className: `icon-btn ${active ? "is-active" : ""}`, title, ariaLabel: title, icon: icon(icoName, 16), onClick });
}

function toggleAirgap(store, mapEngine) {
  const nextOffline = !store.getState().airgapOffline;
  store.setState({ airgapOffline: nextOffline }, "airgap");
  if (nextOffline) {
    setBasemap(store, "offline");
    mapEngine.applyBasemapMode("offline");
  } else {
    mapEngine.initBasemap();
  }
}

function buildLeftToolPill(s, store, mapEngine, openLayers) {
  const setTool = (t) => store.setState({ activeTool: s.activeTool === t ? "select" : t }, "tool");
  const layersBtn = buildToolBtn("layers", "Open map layers popover", false, () => openLayers(layersBtn));
  const airgapTitle = s.airgapOffline ? "Airgap Offline Active" : "Toggle airgap offline mode";
  return el(
    "div",
    { className: "tool-pill" },
    buildToolBtn("pin", "Drop Ad-Hoc Pin", s.activeTool === "pin", () => setTool("pin")),
    buildToolBtn("link", "Draw point to point link", s.activeTool === "link", () => setTool("link")),
    buildToolBtn("peak", "Snap coordinate to highpoint", s.activeTool === "highpoint", () => setTool("highpoint")),
    el("span", { className: "tool-sep" }),
    buildToolBtn("plus", "Zoom in", false, () => mapEngine.zoomIn()),
    buildToolBtn("minus", "Zoom out", false, () => mapEngine.zoomOut()),
    buildToolBtn("fit", "Fit home location", false, () => mapEngine.fitHome()),
    el("span", { className: "tool-sep" }),
    layersBtn,
    buildToolBtn(s.airgapOffline ? "offline" : "wifi", airgapTitle, s.airgapOffline, () => toggleAirgap(store, mapEngine))
  );
}

function buildRightControls(s, store) {
  const viewSwitch = el(
    "div",
    { className: "tool-pill" },
    buildToolBtn("map", "Map View", s.viewMode === "map", () => setViewMode(store, "map")),
    buildToolBtn("table", "Site Table View", s.viewMode === "table", () => setViewMode(store, "table"))
  );
  const activeCount = s.sites.filter((x) => x.status === "active_on_air").length;
  const counter = el(
    "button",
    {
      type: "button",
      className: "counter-pill",
      "aria-label": "Open site list table",
      on: { click: () => setViewMode(store, s.viewMode === "table" ? "map" : "table") },
    },
    el("span", { className: "counter-stat" }, "Sites ", el("strong", { className: "mono", text: String(s.sites.length) })),
    el("span", { className: "counter-stat" }, "Active ", el("strong", { className: "mono", text: String(activeCount) })),
    el("span", { className: "counter-stat" }, "Links ", el("strong", { className: "mono", text: s.activeLink ? "1" : "0" }))
  );
  return { viewSwitch, counter };
}

export function mountFloatingTools(leftEl, rightEl, popoverLayer, store, mapEngine, handlers) {
  const openLayersPopover = (anchor) => showLayersPopover(popoverLayer, anchor, store, mapEngine, handlers);
  function render() {
    clear(leftEl);
    clear(rightEl);
    const s = store.getState();
    leftEl.appendChild(buildLeftToolPill(s, store, mapEngine, openLayersPopover));
    const { viewSwitch, counter } = buildRightControls(s, store);
    rightEl.appendChild(viewSwitch);
    rightEl.appendChild(counter);
  }
  render();
  return { render, openLayersPopover };
}
