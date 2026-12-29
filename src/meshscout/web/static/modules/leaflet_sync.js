/**
 * MeshScout Optional Leaflet Tile Overlay & Marker/Polygon/Route Synchronizer.
 * Zero-build Browser (globalThis.MeshScoutModules.leafletSync) + Node CommonJS.
 */

(function () {
  "use strict";

  function ensureLeafletMapInstance(ctx) {
    const { state, L, mapBounds, qs, onBoundsMoved, onDropPinClick } = ctx;
    if (state.leafletMap || !L) {
      return state.leafletMap;
    }
    state.leafletMap = L.map("leaflet-map", {
      center: [(mapBounds.minLat + mapBounds.maxLat) / 2, (mapBounds.minLon + mapBounds.maxLon) / 2],
      zoom: (state.preferences && state.preferences.last_zoom) || 11,
      closePopupOnClick: false,
    });
    if (!state.leafletMap.getPane("coveragePane")) {
      const cp = state.leafletMap.createPane("coveragePane");
      cp.style.zIndex = 350;
      cp.style.pointerEvents = "none";
    }
    const tileLayer = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap contributors",
      maxZoom: 19,
    });
    tileLayer.on("tileerror", () => {
      const ind = qs("#map-mode-indicator");
      if (ind) {
        ind.textContent = "MAP: ONLINE TILES (ERROR / OFFLINE FALLBACK)";
        ind.style.borderColor = "var(--accent-amber)";
      }
    });
    tileLayer.addTo(state.leafletMap);
    state.leafletMap.on("moveend", () => {
      if (!state.leafletMap || !state.useTileOverlay) {
        return;
      }
      const b = state.leafletMap.getBounds();
      onBoundsMoved({ minLat: b.getSouth(), maxLat: b.getNorth(), minLon: b.getWest(), maxLon: b.getEast() });
    });
    state.leafletMap.on("click", (e) => {
      if (state.isDropPinMode && e && e.latlng) {
        onDropPinClick(e.latlng.lat, e.latlng.lng);
      }
    });
    return state.leafletMap;
  }

  function removeLayerArray(arr) {
    if (Array.isArray(arr) && arr.length > 0) {
      arr.forEach((item) => item.remove());
    }
    return [];
  }

  function clearLeafletPolylinesAndPolygons(state) {
    if (state.leafletLinkLine) {
      state.leafletLinkLine.remove();
      state.leafletLinkLine = null;
    }
    state.leafletCorridorLines = removeLayerArray(state.leafletCorridorLines);
    state.leafletRouteLines = removeLayerArray(state.leafletRouteLines);
    state.leafletWhatIfBackhaulLines = removeLayerArray(state.leafletWhatIfBackhaulLines);
    if (state.leafletWhatIfLayer) {
      state.leafletWhatIfLayer.remove();
      state.leafletWhatIfLayer = null;
    }
    if (state.leafletActiveCoverageLayer) {
      state.leafletActiveCoverageLayer.remove();
      state.leafletActiveCoverageLayer = null;
    }
  }

  function retainOnlyActivePopupMarker(list, activeSource) {
    if (!Array.isArray(list)) {
      return [];
    }
    return list.filter((m) => {
      if (m === activeSource) {
        return true;
      }
      m.remove();
      return false;
    });
  }

  function clearLeafletMarkersPreservingPopup(state) {
    const popup = state.leafletMap && state.leafletMap._popup;
    const activeSource = popup && popup.isOpen() ? popup._source : null;
    state.leafletMarkers = retainOnlyActivePopupMarker(state.leafletMarkers, activeSource);
    state.leafletMqttMarkers = retainOnlyActivePopupMarker(state.leafletMqttMarkers, activeSource);
    state.leafletTelemetryMarkers = retainOnlyActivePopupMarker(state.leafletTelemetryMarkers, activeSource);
    state.leafletTowerMarkers = retainOnlyActivePopupMarker(state.leafletTowerMarkers, activeSource);
    if (state.leafletHeatmapCircle) {
      state.leafletHeatmapCircle.remove();
      state.leafletHeatmapCircle = null;
    }
    state.leafletPinMarkers = removeLayerArray(state.leafletPinMarkers);
  }

  function wirePopupButton(container, selector, handler) {
    const btn = container.querySelector(selector);
    if (btn) {
      btn.onclick = (ev) => {
        ev.stopPropagation();
        handler();
      };
    }
  }

  function wireTelemetryMarkerPopup(marker, node, ctx) {
    marker.on("click", (e) => {
      if (ctx.onUniversalPick("telemetry", node) && ctx.L.DomEvent) {
        ctx.L.DomEvent.stopPropagation(e);
      }
    });
    marker.on("popupopen", (e) => {
      marker.closeTooltip();
      const container = e.popup.getElement();
      if (!container) {
        return;
      }
      wirePopupButton(container, ".add-telemetry-candidate-btn", () => ctx.onAddTelemetryCandidate(node));
      wirePopupButton(container, ".tower-pick-node-a-btn", () => ctx.onPopupPickNode("A", "telemetry", node));
      wirePopupButton(container, ".tower-pick-node-b-btn", () => ctx.onPopupPickNode("B", "telemetry", node));
      wirePopupButton(container, ".telemetry-add-chain-btn", () => ctx.onAddSiteToCorridor(node.node_id));
    });
  }

  function syncTelemetryNodesGroup(ctx, nodes, isMeshCore) {
    const { state, L } = ctx;
    nodes.forEach((node) => {
      if (state.leafletTelemetryMarkers.some((m) => m._nodeId === node.node_id)) {
        return;
      }
      const coord = node.coordinate || node;
      const lat = coord.lat != null ? coord.lat : coord.latitude;
      const lon = coord.lon != null ? coord.lon : coord.longitude;
      if (!lat || !lon) {
        return;
      }
      const label = isMeshCore
        ? `[MCORE] ${ctx.escapeHtml(node.long_name || node.name || "Node")}`
        : `[MSH] ${ctx.escapeHtml(node.short_name || node.name || "Node")}`;
      const marker = L.circleMarker([lat, lon], {
        radius: isMeshCore ? 7 : 6.5,
        color: "#ffffff",
        fillColor: isMeshCore ? "oklch(0.70 0.18 300)" : "oklch(0.75 0.16 195)",
        fillOpacity: 0.9,
        weight: 1.5,
        className: isMeshCore ? "leaflet-telemetry-node-meshcore" : "leaflet-telemetry-node-meshtastic",
      })
        .bindPopup(ctx.buildTelemetryNodePopupHtml(node), { autoPan: false, closeButton: true })
        .bindTooltip(label);
      marker._nodeId = node.node_id;
      wireTelemetryMarkerPopup(marker, node, ctx);
      marker.addTo(state.leafletMap);
      state.leafletTelemetryMarkers.push(marker);
    });
  }

  function syncCoverageGapsAndHeatmap(ctx) {
    const { state, L } = ctx;
    if (state.showCoverageGaps || state.layerVisibility.coverageGaps) {
      (ctx.coverageGaps || []).forEach((gap) => {
        const coord = gap.coordinate || gap;
        const lat = coord.lat != null ? coord.lat : coord.latitude;
        const lon = coord.lon != null ? coord.lon : coord.longitude;
        if (!lat || !lon) {
          return;
        }
        const ring = L.circle([lat, lon], {
          pane: "coveragePane", radius: 3500, color: "#f59e0b", fillColor: "#f59e0b",
          fillOpacity: 0.20, dashArray: "6, 6", weight: 2.0, interactive: false,
        }).addTo(state.leafletMap);
        state.leafletMqttMarkers.push(ring);
        const popStr = gap.population ? gap.population.toLocaleString() : "N/A";
        const distStr = gap.nearest_observed_node_distance_km ? ctx.formatDist(gap.nearest_observed_node_distance_km) : "--";
        const dot = L.circleMarker([lat, lon], {
          radius: 6, color: "#b45309", fillColor: "#fbbf24", fillOpacity: 1.0, weight: 2,
        })
          .bindPopup(`<strong>Unobserved Municipality: ${ctx.escapeHtml(gap.town_name || gap.name)}</strong><br>Population: ${popStr}<br>Nearest Node: ${distStr}`, { autoPan: false, closeButton: true })
          .addTo(state.leafletMap);
        state.leafletMqttMarkers.push(dot);
      });
    }
    if (ctx.heatmapSpec) {
      const { origin, vsData, vsDir } = ctx.heatmapSpec;
      const polyColor = vsDir === "uplink" ? "#06b6d4" : "#25d085";
      if (vsData && vsData.los_polygon) {
        state.leafletHeatmapCircle = L.polygon(vsData.los_polygon, {
          pane: "coveragePane", color: polyColor, weight: 2, fillColor: polyColor, fillOpacity: 0.22, interactive: false,
        }).addTo(state.leafletMap);
      } else {
        state.leafletHeatmapCircle = L.circle([origin.lat, origin.lon], {
          pane: "coveragePane", radius: origin.dHorizKm * 1000, color: polyColor, weight: 1.5,
          dashArray: "5, 5", fillColor: polyColor, fillOpacity: 0.12, interactive: false,
        }).addTo(state.leafletMap);
      }
    }
  }

  function wireSiteMarkerPopup(marker, site, ctx) {
    marker.on("click", (e) => {
      if (ctx.onUniversalPick("site", site)) {
        if (ctx.L.DomEvent) {
          ctx.L.DomEvent.stopPropagation(e);
        }
        return;
      }
      ctx.onSiteClick(site.site_id);
    });
    marker.on("popupopen", (e) => {
      marker.closeTooltip();
      const container = e.popup.getElement();
      if (!container) {
        return;
      }
      wirePopupButton(container, ".whatif-toggle-btn", () => ctx.onToggleWhatIf(site.site_id));
      wirePopupButton(container, ".tower-pick-node-a-btn", () => ctx.onPopupPickNode("A", "site", site));
      wirePopupButton(container, ".tower-pick-node-b-btn", () => ctx.onPopupPickNode("B", "site", site));
      wirePopupButton(container, ".tower-add-chain-btn", () => ctx.onAddSiteToCorridor(site.site_id));
      wirePopupButton(container, ".tower-landowner-brief-btn", () => ctx.onOpenLandownerModal(site.site_id, site));
      wirePopupButton(container, ".tower-solar-sizing-btn", () => ctx.onOpenSolarModal(site.site_id, site));
    });
  }

  function syncHomeAndRegistrySiteMarkers(ctx) {
    const { state, L } = ctx;
    const homeMarker = L.circleMarker([state.preferences.home_lat, state.preferences.home_lon], {
      radius: 8, color: "#25d085", weight: 2, fillColor: "#25d085", fillOpacity: 0.9,
    })
      .bindTooltip(`HOME: ${ctx.escapeHtml(state.preferences.home_name)} (${ctx.escapeHtml(state.maidenhead)})`)
      .addTo(state.leafletMap);
    state.leafletMarkers.push(homeMarker);
    if (state.layerVisibility.towers === false) {
      return;
    }
    state.sites.forEach((s) => {
      if (state.leafletMarkers.some((m) => m._siteId === s.site_id)) {
        return;
      }
      const isNodeA = state.linkMode === "backhaul" && s.site_id === state.backhaulNodeAId;
      const isNodeB = state.linkMode === "backhaul" && s.site_id === state.backhaulNodeBId;
      const isSelected = state.linkMode === "backhaul" ? (isNodeA || isNodeB) : s.site_id === state.selectedSiteId;
      const markerColor = isNodeA ? "#25d085" : (isNodeB ? "#00e5ff" : (s.status === "active_on_air" ? "#25d085" : "#e8a838"));
      const roleTag = isNodeA ? " [NODE A]" : (isNodeB ? " [NODE B]" : "");
      const m = L.circleMarker([s.lat, s.lon], {
        radius: isSelected ? 8.5 : 6, color: markerColor, weight: isSelected ? 2.5 : 1.5,
        fillColor: markerColor, fillOpacity: 0.85, className: "site-marker",
      })
        .bindPopup(ctx.buildSitePopupHtml(s), { autoPan: false, closeButton: true })
        .bindTooltip(`${ctx.escapeHtml(s.site_id)}: ${ctx.escapeHtml(s.name)}${roleTag}`);
      m._siteId = s.site_id;
      wireSiteMarkerPopup(m, s, ctx);
      m.addTo(state.leafletMap);
      state.leafletMarkers.push(m);
    });
  }

  function wireCivicTowerPopup(marker, tower, ctx) {
    marker.on("click", (e) => {
      if (ctx.onUniversalPick("tower", tower) && ctx.L.DomEvent) {
        ctx.L.DomEvent.stopPropagation(e);
      }
    });
    marker.on("popupopen", (e) => {
      marker.closeTooltip();
      const container = e.popup.getElement();
      if (!container) {
        return;
      }
      wirePopupButton(container, ".add-tower-candidate-btn", () => ctx.onAddTowerCandidate(tower));
      wirePopupButton(container, ".whatif-toggle-btn", () => ctx.onToggleWhatIf(tower.site_id));
      wirePopupButton(container, ".tower-pick-node-a-btn", () => ctx.onPopupPickNode("A", "tower", tower));
      wirePopupButton(container, ".tower-pick-node-b-btn", () => ctx.onPopupPickNode("B", "tower", tower));
      wirePopupButton(container, ".tower-add-chain-btn", () => ctx.onAddSiteToCorridor(tower.site_id));
      wirePopupButton(container, ".tower-landowner-brief-btn", () => ctx.onOpenLandownerModal(tower.site_id, tower));
      wirePopupButton(container, ".tower-solar-sizing-btn", () => ctx.onOpenSolarModal(tower.site_id, tower));
    });
  }

  function syncCivicTowerMarkers(ctx) {
    const { state, L } = ctx;
    (state.civicTowers || []).forEach((tower) => {
      if (state.leafletTowerMarkers.some((m) => m._towerId === tower.site_id)) {
        return;
      }
      const loc = tower.location || {};
      const lat = loc.lat != null ? loc.lat : (tower.lat || 0);
      const lon = loc.lon != null ? loc.lon : (tower.lon || 0);
      if (!lat || !lon) {
        return;
      }
      const cfg = ctx.getTowerConfig(tower.site_type);
      const m = L.circleMarker([lat, lon], {
        radius: 6.5, color: cfg.color, fillColor: cfg.color, fillOpacity: 0.9, weight: 1.5, className: "tower-marker",
      })
        .bindPopup(ctx.buildTowerPopupHtml(tower), { autoPan: false, closeButton: true })
        .bindTooltip(`${cfg.label} ${ctx.escapeHtml(tower.name)}`);
      m._towerId = tower.site_id;
      wireCivicTowerPopup(m, tower, ctx);
      m.addTo(state.leafletMap);
      state.leafletTowerMarkers.push(m);
    });
  }

  function syncActiveLinkAndRoutePolylines(ctx) {
    const { state, L } = ctx;
    if (state.linkMode === "backhaul") {
      const nodeA = state.sites.find((s) => s.site_id === state.backhaulNodeAId);
      const nodeB = state.sites.find((s) => s.site_id === state.backhaulNodeBId);
      if (nodeA && nodeB) {
        state.leafletLinkLine = L.polyline([[nodeA.lat, nodeA.lon], [nodeB.lat, nodeB.lon]], {
          color: "#00e5ff", weight: 2.8, dashArray: "6, 4",
        }).addTo(state.leafletMap);
      }
      const route = state.currentRoute;
      if (route && route.route_found && Array.isArray(route.legs) && route.legs.length > 1) {
        state.leafletRouteLines = state.leafletRouteLines || [];
        route.legs.forEach((leg, idx) => {
          const legSrc = state.sites.find((s) => s.site_id === leg.source_site_id);
          const legDst = state.sites.find((s) => s.site_id === leg.target_site_id);
          if (legSrc && legDst) {
            const rLine = L.polyline([[legSrc.lat, legSrc.lon], [legDst.lat, legDst.lon]], {
              color: "#38bdf8", weight: 2.6, dashArray: "5, 3",
            }).bindPopup(ctx.formatRouteLegPopupHtml(leg, idx)).addTo(state.leafletMap);
            state.leafletRouteLines.push(rLine);
          }
        });
      }
      return;
    }
    const sel = state.sites.find((s) => s.site_id === state.selectedSiteId);
    if (sel) {
      state.leafletLinkLine = L.polyline([[state.preferences.home_lat, state.preferences.home_lon], [sel.lat, sel.lon]], {
        color: "#25d085", weight: 2.5,
      }).addTo(state.leafletMap);
    }
  }

  function syncCorridorPolylines(ctx) {
    const { state, L } = ctx;
    state.leafletCorridorLines = removeLayerArray(state.leafletCorridorLines);
    const cr = state.corridorResult;
    if (cr && Array.isArray(cr.hops) && cr.hops.length > 0) {
      cr.hops.forEach((hop) => {
        const orig = state.sites.find((s) => s.site_id === hop.origin_site_id);
        const targ = state.sites.find((s) => s.site_id === hop.target_site_id);
        if (!orig || !targ) {
          return;
        }
        const isAlligator = hop.reachability_state === "hear_only_alligator";
        const hopColor = !hop.has_line_of_sight ? "#ef4444" : (isAlligator ? "#f59e0b" : "#25d085");
        const line = L.polyline([[orig.lat, orig.lon], [targ.lat, targ.lon]], {
          color: hopColor, weight: 3.5, opacity: 0.9,
          dashArray: (!hop.has_line_of_sight || isAlligator) ? "6, 4" : undefined,
        }).bindPopup(ctx.formatCorridorHopPopupHtml(hop)).addTo(state.leafletMap);
        state.leafletCorridorLines.push(line);
      });
      return;
    }
    const ids = state.corridorSiteIds || [];
    for (let i = 0; i < ids.length - 1; i++) {
      const orig = state.sites.find((s) => s.site_id === ids[i]);
      const targ = state.sites.find((s) => s.site_id === ids[i + 1]);
      if (orig && targ) {
        const line = L.polyline([[orig.lat, orig.lon], [targ.lat, targ.lon]], {
          color: "#00e5ff", weight: 2.5, opacity: 0.8, dashArray: "4, 4",
        }).addTo(state.leafletMap);
        state.leafletCorridorLines.push(line);
      }
    }
  }

  function convertViewshedRingsToLatLngs(cv) {
    if (!cv) {
      return [];
    }
    const polys = (cv.composite_polygons && cv.composite_polygons.length)
      ? cv.composite_polygons
      : (cv.individual_polygons ? Object.values(cv.individual_polygons) : []);
    return polys.map((ring) => ring.map((pt) => {
      const lon = Math.abs(pt[0]) > Math.abs(pt[1]) ? pt[0] : pt[1];
      const lat = Math.abs(pt[0]) > Math.abs(pt[1]) ? pt[1] : pt[0];
      return [lat, lon];
    }));
  }

  function syncWhatIfBackhaulLinks(ctx, links) {
    const { state, L } = ctx;
    state.leafletWhatIfBackhaulLines = state.leafletWhatIfBackhaulLines || [];
    links.forEach((link) => {
      const posA = ctx.findEntityCoord(link.site_a_id);
      const posB = ctx.findEntityCoord(link.site_b_id);
      if (!posA || !posB) {
        return;
      }
      const isAlligator = link.reachability_state === "hear_only_alligator";
      const linkColor = !link.has_line_of_sight ? "#ef4444" : (isAlligator ? "#f59e0b" : "#25d085");
      const line = L.polyline([[posA.lat, posA.lon], [posB.lat, posB.lon]], {
        color: linkColor, weight: link.has_line_of_sight ? 2.5 : 2,
        dashArray: (!link.has_line_of_sight || isAlligator) ? "4, 4" : null,
      }).bindPopup(ctx.formatWhatIfLinkPopupHtml(link)).addTo(state.leafletMap);
      state.leafletWhatIfBackhaulLines.push(line);
    });
  }

  function syncCompositeViewshedsAndWhatIfBackhaul(ctx) {
    const { state, L } = ctx;
    if (state.showActiveCoverage && state.activeNetworkViewshed) {
      const rings = convertViewshedRingsToLatLngs(state.activeNetworkViewshed);
      if (rings.length) {
        state.leafletActiveCoverageLayer = L.polygon(rings, {
          pane: "coveragePane", color: "#25d085", weight: 1.5, fillColor: "#25d085", fillOpacity: 0.18, interactive: false,
        }).addTo(state.leafletMap);
      }
    }
    if (!state.showWhatIfCoverage || !state.whatIfViewshed) {
      return;
    }
    const cv = state.whatIfViewshed;
    const rings = convertViewshedRingsToLatLngs(cv);
    if (rings.length) {
      state.leafletWhatIfLayer = L.polygon(rings, {
        pane: "coveragePane", color: "#00e5ff", weight: 2, dashArray: "4, 4", fillColor: "#00e5ff", fillOpacity: 0.22, interactive: false,
      }).addTo(state.leafletMap);
    }
    syncWhatIfBackhaulLinks(ctx, cv.intersite_backhaul_links || []);
  }

  function buildAdHocPinPopupHtml(pin, escapeFn) {
    const pid = escapeFn(pin.pin_id);
    return (
      `<div class="tower-popup-card"><div class="tower-popup-header">` +
      `<h4 class="tower-popup-title">[PIN] ${escapeFn(pin.name || "Tactical Pin")}</h4>` +
      `<span class="telemetry-badge whatif-badge">[TACTICAL AD-HOC PIN]</span></div>` +
      `<div class="tower-popup-meta">Ground Elev: <strong>${Math.round(pin.elevation_m || 0)}m ASL</strong> | Mast: <strong>${Math.round(pin.mast_height_m || 10)}m AGL</strong>` +
      `<br>Coords: <code>${pin.lat.toFixed(4)}°N, ${Math.abs(pin.lon).toFixed(4)}°W</code></div>` +
      `<div class="tower-popup-actions">` +
      `<button type="button" class="brutal-btn btn-xs tower-add-chain-btn" data-pin-id="${pid}" title="Add pin to multi-hop backhaul corridor">[+ Chain]</button>` +
      `<button type="button" class="brutal-btn btn-xs tower-pick-node-a-btn" data-pin-id="${pid}">[Node A]</button>` +
      `<button type="button" class="brutal-btn btn-xs tower-pick-node-b-btn" data-pin-id="${pid}">[Node B]</button>` +
      `<button type="button" class="brutal-btn btn-xs edit-adhoc-pin-btn" data-pin-id="${pid}">Edit Pin</button>` +
      `<button type="button" class="brutal-btn btn-xs btn-danger remove-adhoc-pin-btn" data-pin-id="${pid}">Remove</button>` +
      `</div></div>`
    );
  }

  function syncAdHocPinMarkers(ctx) {
    const { state, L } = ctx;
    (state.adHocPins || []).forEach((pin) => {
      const marker = L.circleMarker([pin.lat, pin.lon], {
        radius: 8.5, color: "#00e5ff", weight: 2, fillColor: "#00e5ff", fillOpacity: 0.9, className: "leaflet-adhoc-pin",
      });
      marker.on("click", (e) => {
        if (ctx.onUniversalPick("pin", pin) && L.DomEvent) {
          L.DomEvent.stopPropagation(e);
        }
      });
      marker.bindPopup(buildAdHocPinPopupHtml(pin, ctx.escapeHtml));
      marker.on("popupopen", (e) => {
        const container = e.popup.getElement();
        if (!container) {
          return;
        }
        wirePopupButton(container, ".tower-add-chain-btn", () => ctx.onAddSiteToCorridor(pin.pin_id));
        wirePopupButton(container, ".tower-pick-node-a-btn", () => ctx.onPopupPickNode("A", "pin", pin));
        wirePopupButton(container, ".tower-pick-node-b-btn", () => ctx.onPopupPickNode("B", "pin", pin));
      });
      marker.addTo(state.leafletMap);
      state.leafletPinMarkers.push(marker);
    });
  }

  function addGraticuleLinesToLayer(L, layer, gridSpec) {
    const { minLat, maxLat, minLon, maxLon, firstLat, firstLon, stepLat, stepLon } = gridSpec;
    for (let lat = firstLat; lat <= maxLat + stepLat; lat += stepLat) {
      if (lat >= -90 && lat <= 90) {
        L.polyline([[lat, minLon], [lat, maxLon]], {
          color: "#38bdf8", weight: 1, opacity: 0.35, dashArray: "3, 4", interactive: false,
        }).addTo(layer);
      }
    }
    for (let lon = firstLon; lon <= maxLon + stepLon; lon += stepLon) {
      if (lon >= -180 && lon <= 180) {
        L.polyline([[minLat, lon], [maxLat, lon]], {
          color: "#38bdf8", weight: 1, opacity: 0.35, dashArray: "3, 4", interactive: false,
        }).addTo(layer);
      }
    }
  }

  function syncLeafletCoreLayers(ctx) {
    clearLeafletPolylinesAndPolygons(ctx.state);
    if (!ctx.polygonsOnly) {
      clearLeafletMarkersPreservingPopup(ctx.state);
      if (ctx.mshNodes && ctx.mshNodes.length) {
        syncTelemetryNodesGroup(ctx, ctx.mshNodes, false);
      }
      if (ctx.mcoreNodes && ctx.mcoreNodes.length) {
        syncTelemetryNodesGroup(ctx, ctx.mcoreNodes, true);
      }
      syncCoverageGapsAndHeatmap(ctx);
      syncHomeAndRegistrySiteMarkers(ctx);
      syncCivicTowerMarkers(ctx);
    }
    syncActiveLinkAndRoutePolylines(ctx);
    syncCorridorPolylines(ctx);
    syncCompositeViewshedsAndWhatIfBackhaul(ctx);
    syncAdHocPinMarkers(ctx);
  }

  function hasOsmTileEgressConsent(stateObj) {
    if (stateObj && stateObj.osmTileEgressConsent === true) {
      return true;
    }
    try {
      return typeof localStorage !== "undefined" && localStorage.getItem("meshscout_osm_egress_consent") === "true";
    } catch (_err) {
      return false;
    }
  }

  function requestOsmTileEgressGuard(doc, onConfirm, onCancel) {
    const rootDoc = doc || (typeof document !== "undefined" ? document : null);
    if (!rootDoc || typeof rootDoc.querySelector !== "function") {
      return false;
    }
    const notice = rootDoc.querySelector("#tile-privacy-notice");
    if (!notice) {
      return false;
    }
    const msgEl = rootDoc.querySelector("#tile-privacy-message");
    if (msgEl && !msgEl.textContent.includes("tile.openstreetmap.org")) {
      msgEl.textContent = "Online tiles send map viewport coordinates to tile.openstreetmap.org. Offline Vector Map remains default until you consent.";
    }
    notice.classList.remove("hidden");
    notice.style.display = "";
    const confirmBtn = rootDoc.querySelector("#tile-privacy-confirm-btn");
    const cancelBtn = rootDoc.querySelector("#tile-privacy-cancel-btn");
    if (confirmBtn) {
      confirmBtn.onclick = () => {
        notice.classList.add("hidden");
        notice.style.display = "none";
        try {
          if (typeof localStorage !== "undefined") {
            localStorage.setItem("meshscout_osm_egress_consent", "true");
          }
        } catch (_err) { /* ignore storage errors */ }
        if (typeof onConfirm === "function") onConfirm();
      };
    }
    if (cancelBtn) {
      cancelBtn.onclick = () => {
        notice.classList.add("hidden");
        notice.style.display = "none";
        if (typeof onCancel === "function") onCancel();
      };
    }
    return true;
  }

  const leafletSyncApi = {
    ensureLeafletMapInstance,
    clearLeafletPolylinesAndPolygons,
    clearLeafletMarkersPreservingPopup,
    syncCorridorPolylines,
    addGraticuleLinesToLayer,
    syncLeafletCoreLayers,
    hasOsmTileEgressConsent,
    requestOsmTileEgressGuard,
  };

  const root = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : {});
  root.MeshScoutModules = root.MeshScoutModules || {};
  root.MeshScoutModules.leafletSync = leafletSyncApi;

  if (typeof module !== "undefined" && module.exports) {
    module.exports = leafletSyncApi;
  }
})();
