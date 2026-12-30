/**
 * Leaflet map engine with Auto Online-First topographic tiles (OpenTopoMap),
 * multi-region Offline Vector + 2D DEM Contour/Hillshade fallback, screen-space
 * clustering for large region packs, and unified label decluttering.
 */
import { apiRequest, buildQuery } from "./api.js";
import { clusterScreenPoints, declutterLabels } from "./declutter.js";
import { buildContourSegments, buildHillshadeRgba, computeContourLevels } from "./topo_contours.js";
import { shortLabel } from "./rf_format.js";
import { setBasemap } from "./state.js";

const TILE_URLS = {
  opentopomap: "https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png",
  osm: "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
};
const PROBE_URL = "https://a.tile.opentopomap.org/8/76/92.png";

export function deriveStateCode(lastRegion) {
  const raw = String(lastRegion || "vt").trim().toLowerCase();
  if (raw.startsWith("ca_qc") || raw.startsWith("qc")) return "CA_QC";
  if (raw.startsWith("nh")) return "NH";
  if (raw.startsWith("ny")) return "NY";
  if (raw.startsWith("vt")) return "VT";
  const prefix = raw.split("_")[0].toUpperCase();
  return prefix.length >= 2 && prefix.length <= 5 ? prefix : "VT";
}

export function probeOnlineTiles(timeoutMs = 1400) {
  return new Promise((resolve) => {
    const img = new Image();
    img.referrerPolicy = "no-referrer";
    let settled = false;
    const finish = (ok) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      img.onload = null;
      img.onerror = null;
      resolve(ok);
    };
    const timer = setTimeout(() => finish(false), timeoutMs);
    img.onload = () => finish(true);
    img.onerror = () => finish(false);
    img.src = PROBE_URL;
  });
}

function createOfflineHillshadeLayer(L, grid, bounds, isDark) {
  const canvas = document.createElement("canvas");
  canvas.width = 160;
  canvas.height = 160;
  const ctx = canvas.getContext("2d");
  const imgData = ctx.createImageData(160, 160);
  imgData.data.set(buildHillshadeRgba(grid, 160, 160, { dark: isDark, zFactor: 0.022 }));
  ctx.putImageData(imgData, 0, 0);
  return L.imageOverlay(
    canvas.toDataURL("image/png"),
    [[bounds.min_lat, bounds.min_lon], [bounds.max_lat, bounds.max_lon]],
    { opacity: isDark ? 0.30 : 0.34, interactive: false }
  );
}

function addGeoCollection(L, group, items, style) {
  if (!items) return;
  const list = Array.isArray(items) ? items : Object.values(items);
  for (const feat of list) {
    if (feat?.geometry?.type) L.geoJSON(feat.geometry, { style, interactive: false }).addTo(group);
  }
}

function drawVectorFeatures(L, group, layers, isDark) {
  const borderCol = isDark ? "#7c756c" : "#6c645a";
  const waterFill = isDark ? "#233642" : "#c7dce6";
  const waterStroke = isDark ? "#3b5b6e" : "#7ca7bd";
  const roadCol = isDark ? "#5d554c" : "#bfb3a3";
  if (layers.state_border?.geometry?.type) {
    L.geoJSON(layers.state_border.geometry, { style: { color: borderCol, weight: 1.4, fillOpacity: 0.02 }, interactive: false }).addTo(group);
  }
  addGeoCollection(L, group, layers.county_borders, { color: borderCol, weight: 0.6, opacity: 0.22, fillOpacity: 0 });
  if (layers.lake_champlain?.geometry?.type) {
    L.geoJSON(layers.lake_champlain.geometry, { style: { color: waterStroke, weight: 1.0, fillColor: waterFill, fillOpacity: 0.8 }, interactive: false }).addTo(group);
  }
  addGeoCollection(L, group, layers.lakes, { color: waterStroke, weight: 0.8, fillColor: waterFill, fillOpacity: 0.72 });
  addGeoCollection(L, group, layers.rivers, { color: waterStroke, weight: 1.1, opacity: 0.72 });
  addGeoCollection(L, group, layers.highways, { color: roadCol, weight: 0.9, opacity: 0.62 });
}

function extractOfflinePlaces(layers) {
  const out = [];
  const pushList = (items, kind, basePrio) => {
    if (!items) return;
    for (const feat of Array.isArray(items) ? items : Object.values(items)) {
      const coords = feat?.geometry?.coordinates || feat?.coordinates;
      if (!Array.isArray(coords) || coords.length < 2) continue;
      const name = feat?.name || feat?.properties?.name;
      const elev = Number(feat?.elevation_m ?? feat?.properties?.elevation_m ?? 0);
      if (!name || !Number.isFinite(coords[0]) || !Number.isFinite(coords[1])) continue;
      out.push({ id: `${kind}:${name}`, text: name, lat: coords[1], lon: coords[0], priority: basePrio + elev / 100, muted: true });
    }
  };
  pushList(layers?.summits, "summit", 30);
  pushList(layers?.reference_towns, "town", 18);
  return out;
}

function drawHomeAndLink(L, groups, s, callbacks, candidates) {
  const p = s.preferences;
  if (Number.isFinite(p?.home_lat) && Number.isFinite(p?.home_lon)) {
    const elNode = document.createElement("div");
    elNode.className = "ms-marker-home";
    const m = L.marker([p.home_lat, p.home_lon], { icon: L.divIcon({ className: "", html: elNode, iconSize: [18, 18], iconAnchor: [9, 9] }) });
    m.on("click", () => callbacks.onHomeClick?.());
    m.addTo(groups.home);
    candidates.push({ id: "HOME", text: "Home QTH", lat: p.home_lat, lon: p.home_lon, priority: 100 });
  }
  if (s.activeLink?.source && s.activeLink?.target) {
    const src = s.activeLink.source.location;
    const tgt = s.activeLink.target.location;
    const okLos = s.activeLink.fresnel_analysis?.has_line_of_sight !== false;
    const margin = Number(s.activeLink.link_budget?.link_margin_db ?? 0);
    const col = !okLos || margin < 0 ? "#c84630" : margin < 10 ? "#c8861e" : "#2f8f5b";
    L.polyline([[src.lat, src.lon], [tgt.lat, tgt.lon]], { color: col, weight: 3.2, opacity: 0.92 }).addTo(groups.link);
    L.circleMarker([tgt.lat, tgt.lon], { radius: 7, color: "#fff", weight: 2, fillColor: col, fillOpacity: 1 }).addTo(groups.link);
    candidates.push({ id: s.activeLink.target.site_id, text: s.activeLink.target.name, lat: tgt.lat, lon: tgt.lon, priority: 95 });
  }
}

function drawSitesLayer(L, group, s, callbacks, candidates) {
  if (!s.layers.sites) return;
  for (const site of s.sites) {
    const m = L.circleMarker([site.lat, site.lon], { radius: 5.5, color: "#fff", weight: 1.5, fillColor: "#b85c2b", fillOpacity: 0.92 });
    m.on("click", () => callbacks.onSelectSite?.(site));
    m.addTo(group);
    candidates.push({ id: site.site_id, text: site.name, lat: site.lat, lon: site.lon, priority: 65 + Number(site.composite_score || 0) * 0.2 });
  }
}

function drawClusteredTowersLayer(L, map, group, s, ctx, candidates) {
  if (!s.layers.towers) return;
  const projected = [];
  for (const tw of s.towers) {
    const lat = tw.location?.lat ?? tw.lat;
    const lon = tw.location?.lon ?? tw.lon;
    if (!Number.isFinite(lat) || !Number.isFinite(lon)) continue;
    const pt = map.latLngToContainerPoint([lat, lon]);
    const tier = Number(tw.friction_tier || 3);
    const mast = Number(tw.mast_height_m || 0);
    projected.push({ tw, lat, lon, x: pt.x, y: pt.y, priority: 45 - tier * 5 + mast / 40 });
  }
  const { clusters, singles } = clusterScreenPoints(projected, 42, 120);
  for (const cl of clusters) {
    const badge = document.createElement("div");
    badge.className = "ms-cluster-badge";
    badge.textContent = String(cl.count);
    const cm = L.marker([cl.lat, cl.lon], { icon: L.divIcon({ className: "", html: badge, iconSize: [28, 28], iconAnchor: [14, 14] }) });
    cm.on("click", () => map.setView([cl.lat, cl.lon], Math.min(16, map.getZoom() + 2)));
    cm.addTo(group);
  }
  for (const item of singles) {
    const col = item.tw.friction_tier === 1 ? "#2f8f5b" : item.tw.friction_tier === 2 ? "#c8861e" : "#6c645a";
    const m = L.circleMarker([item.lat, item.lon], { radius: 4.5, color: "#fff", weight: 1, fillColor: col, fillOpacity: 0.85 });
    m.on("click", () => ctx.callbacks.onSelectSite?.({ site_id: item.tw.site_id, name: item.tw.name, lat: item.lat, lon: item.lon }));
    m.addTo(group);
    if (item.tw.name) candidates.push({ id: `tower:${item.tw.site_id}`, text: item.tw.name, lat: item.lat, lon: item.lon, priority: item.priority, muted: true });
  }
}

function drawTelemetryLayer(L, group, s, candidates) {
  if (!s.layers.telemetry) return;
  for (const node of s.telemetryNodes) {
    const lat = node.coordinate?.lat ?? node.lat;
    const lon = node.coordinate?.lon ?? node.lon;
    if (!Number.isFinite(lat) || !Number.isFinite(lon)) continue;
    L.circleMarker([lat, lon], { radius: 4.5, color: "#fff", weight: 1.2, fillColor: node.protocol === "meshcore" ? "#4b729c" : "#2f8f5b", fillOpacity: 0.9 }).addTo(group);
    candidates.push({ id: `telem:${node.node_id}`, text: node.short_name || node.node_id, lat, lon, priority: 55 });
  }
}

function drawRfOverlays(L, groups, s, candidates) {
  drawTelemetryLayer(L, groups.telemetry, s, candidates);
  if (s.layers.viewshed && Array.isArray(s.viewsheds)) {
    for (const vs of s.viewsheds) {
      const poly = vs?.polygon || vs?.boundary_points;
      if (!Array.isArray(poly) || poly.length < 3) continue;
      L.polygon(poly.map((pt) => (Array.isArray(pt) ? [pt[0], pt[1]] : [pt.lat, pt.lon])), { color: "#b85c2b", weight: 1.2, fillColor: "#b85c2b", fillOpacity: 0.16, interactive: false }).addTo(groups.viewshed);
    }
  }
  drawGapsAndRoutes(L, groups, s);
}

function drawGapsAndRoutes(L, groups, s) {
  if (s.layers.gaps && s.gapsReport?.unobserved_towns) {
    for (const town of s.gapsReport.unobserved_towns) {
      const lat = town.coordinate?.lat ?? town.lat;
      const lon = town.coordinate?.lon ?? town.lon;
      if (Number.isFinite(lat) && Number.isFinite(lon)) {
        L.circleMarker([lat, lon], { radius: 8, color: "#c84630", weight: 1.5, fillColor: "#c84630", fillOpacity: 0.22 }).addTo(groups.gaps);
      }
    }
  }
  if (!s.layers.routes || !s.routeResult?.hops) return;
  const coords = [];
  for (const hop of s.routeResult.hops) {
    if (hop.source?.location) coords.push([hop.source.location.lat, hop.source.location.lon]);
    if (hop.target?.location) coords.push([hop.target.location.lat, hop.target.location.lon]);
  }
  if (coords.length >= 2) L.polyline(coords, { color: "#b85c2b", weight: 2.8, dashArray: "6 5" }).addTo(groups.routes);
}

function drawDeclutteredLabels(L, map, group, candidates, isDark) {
  const screenItems = candidates.map((c) => {
    const labelText = shortLabel(c.text, c.muted ? 18 : 24);
    const pt = map.latLngToContainerPoint([c.lat, c.lon]);
    const w = Math.min(180, Math.max(52, labelText.length * 7 + 16));
    return { ...c, labelText, x: pt.x + 10, y: pt.y - 11, width: w, height: 22 };
  });
  for (const lbl of declutterLabels(screenItems, 8)) {
    if (lbl.muted) {
      const dotCol = isDark ? "#c8b8a4" : "#6c5944";
      L.circleMarker([lbl.lat, lbl.lon], { radius: 2.4, color: dotCol, fillColor: dotCol, fillOpacity: 0.8, weight: 0.8, interactive: false }).addTo(group);
    }
    const div = document.createElement("div");
    div.className = lbl.muted ? "ms-map-label ms-map-label-muted" : "ms-map-label";
    div.textContent = lbl.labelText;
    L.marker([lbl.lat, lbl.lon], {
      interactive: false,
      icon: L.divIcon({ className: "", html: div, iconSize: null, iconAnchor: [lbl.muted ? -7 : -12, 10] }),
    }).addTo(group);
  }
}

function drawContourLines(L, group, gridData, isDark) {
  const levels = computeContourLevels(gridData.min_m, gridData.max_m, 10);
  const segs = buildContourSegments(gridData.grid, gridData.bounds, levels);
  const minorCol = isDark ? "rgba(196,174,146,0.18)" : "rgba(116,92,66,0.20)";
  const majorCol = isDark ? "rgba(222,188,148,0.34)" : "rgba(96,72,44,0.36)";
  for (const seg of segs) {
    L.polyline([seg.from, seg.to], { color: seg.isMajor ? majorCol : minorCol, weight: seg.isMajor ? 1.15 : 0.65, interactive: false }).addTo(group);
  }
}

async function renderOfflineTopo(L, map, groups, store, cache) {
  groups.offline.clearLayers();
  groups.contour.clearLayers();
  const b = map.getBounds();
  const isDark = document.documentElement.dataset.theme === "dark";
  const stateCode = deriveStateCode(store.getState().preferences?.last_region);
  const layerQs = buildQuery({ min_lat: b.getSouth(), max_lat: b.getNorth(), min_lon: b.getWest(), max_lon: b.getEast(), state: stateCode });
  const gridQs = buildQuery({ min_lat: b.getSouth(), max_lat: b.getNorth(), min_lon: b.getWest(), max_lon: b.getEast(), steps: 26 });
  const [vecRes, gridRes] = await Promise.all([
    apiRequest(store, `/api/map/layers${layerQs}`),
    apiRequest(store, `/api/map/topo-grid${gridQs}`),
  ]);
  if (gridRes.ok && gridRes.data?.grid) {
    createOfflineHillshadeLayer(L, gridRes.data.grid, gridRes.data.bounds, isDark).addTo(groups.contour);
    drawContourLines(L, groups.contour, gridRes.data, isDark);
  }
  if (vecRes.ok && vecRes.data?.layers) {
    drawVectorFeatures(L, groups.offline, vecRes.data.layers, isDark);
    cache.places = extractOfflinePlaces(vecRes.data.layers);
  }
}

function createGroups(L, map) {
  const keys = ["offline", "contour", "home", "link", "sites", "towers", "telemetry", "viewshed", "gaps", "routes", "labels"];
  const out = {};
  for (const k of keys) out[k] = L.layerGroup().addTo(map);
  return out;
}

function setBasemapTileLayer(L, map, container, groups, ctx) {
  const { mode, store, attrEl, cache, onOfflineLoaded } = ctx;
  const isOnline = (mode === "opentopomap" || mode === "osm") && !store.getState().airgapOffline;
  container.classList.toggle("is-online", isOnline);
  if (isOnline) {
    groups.offline.clearLayers();
    groups.contour.clearLayers();
    if (attrEl) attrEl.textContent = mode === "opentopomap" ? "Online Topo: OpenTopoMap (CC-BY-SA) | OSM (ODbL 1.0)" : "Online Map: OpenStreetMap (ODbL 1.0)";
    return L.tileLayer(TILE_URLS[mode], { maxZoom: 17, referrerPolicy: "no-referrer" }).addTo(map);
  }
  if (attrEl) attrEl.textContent = "Offline Vector + 2D DEM Topo | Civic sites: OSM (ODbL 1.0)";
  renderOfflineTopo(L, map, groups, store, cache).then(() => onOfflineLoaded());
  return null;
}

function renderAllOverlays(L, map, groups, store, ctx) {
  for (const k of ["home", "link", "sites", "towers", "telemetry", "viewshed", "gaps", "routes", "labels"]) groups[k].clearLayers();
  const s = store.getState();
  const isOffline = s.basemap === "offline" || s.airgapOffline;
  const isDark = document.documentElement.dataset.theme === "dark";
  const candidates = isOffline ? [...ctx.cache.places] : [];
  drawHomeAndLink(L, groups, s, ctx.callbacks, candidates);
  drawSitesLayer(L, groups.sites, s, ctx.callbacks, candidates);
  drawClusteredTowersLayer(L, map, groups.towers, s, ctx, candidates);
  drawRfOverlays(L, groups, s, candidates);
  drawDeclutteredLabels(L, map, groups.labels, candidates, isDark);
}

export function createMapEngine(container, store, callbacks = {}) {
  const L = window.L;
  const map = L.map(container, { center: [44.4759, -73.2121], zoom: 9, zoomControl: false, preferCanvas: true, attributionControl: false });
  const groups = createGroups(L, map);
  const attrEl = document.getElementById("map-attribution-chip");
  const cache = { places: [] };
  let tileLayer = null;
  let rafId = null;
  let basemapReady = false;

  const scheduleRender = () => {
    if (rafId !== null) return;
    rafId = requestAnimationFrame(() => { rafId = null; renderAllOverlays(L, map, groups, store, { callbacks, cache }); });
  };
  const applyBasemapMode = (mode) => {
    if (tileLayer) { map.removeLayer(tileLayer); tileLayer = null; }
    tileLayer = setBasemapTileLayer(L, map, container, groups, { mode, store, attrEl, cache, onOfflineLoaded: scheduleRender });
  };
  const initBasemap = async () => {
    const airgap = store.getState().airgapOffline;
    const chosen = airgap ? "offline" : (await probeOnlineTiles(1400)) ? "opentopomap" : "offline";
    if (!airgap) store.setState({ onlineReachable: chosen === "opentopomap" }, "online");
    basemapReady = true;
    setBasemap(store, chosen);
    applyBasemapMode(chosen);
  };

  map.on("moveend zoomend", () => {
    scheduleRender();
    const s = store.getState();
    if (basemapReady && (s.basemap === "offline" || s.airgapOffline)) renderOfflineTopo(L, map, groups, store, cache).then(scheduleRender);
    if (s.layers.towers && callbacks.onViewportTowers) callbacks.onViewportTowers(map.getBounds());
  });
  map.on("click", (ev) => callbacks.onMapClick?.(ev.latlng));

  return {
    map, initBasemap, applyBasemapMode, scheduleRender,
    zoomIn: () => map.zoomIn(),
    zoomOut: () => map.zoomOut(),
    fitHome: () => { const p = store.getState().preferences; map.setView([p.home_lat || 44.4759, p.home_lon || -73.2121], 10); },
    fitBounds: (b) => { if (b) map.fitBounds([[b.min_lat, b.min_lon], [b.max_lat, b.max_lon]], { padding: [32, 32] }); },
    setView: (lat, lon, zoom = 11) => map.setView([lat, lon], zoom),
  };
}
