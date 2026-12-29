/**
 * MeshScout Geodetic Vector Map, PiP Minimap, Screen-Space Grid Clustering, and Pan/Zoom Engine.
 * Zero-build Browser (globalThis.MeshScoutModules.vectorMap) + Node CommonJS.
 */

(function () {
  "use strict";

  const FALLBACK_STATE_BORDER = [
    [-73.348, 45.006], [-73.08, 45.006], [-72.85, 45.006], [-72.6, 45.006], [-72.4, 45.006],
    [-72.2, 45.006], [-72.099, 45.006], [-71.95, 45.006], [-71.79, 45.006], [-71.6, 45.006],
    [-71.503, 45.013], [-71.538, 44.992], [-71.632, 44.75], [-71.565, 44.565], [-71.68, 44.46],
    [-71.91, 44.35], [-72.05, 44.3], [-72.043, 44.152], [-72.06, 44.08], [-72.122, 43.99],
    [-72.148, 43.905], [-72.22, 43.82], [-72.302, 43.715], [-72.315, 43.648], [-72.383, 43.48],
    [-72.428, 43.29], [-72.443, 43.132], [-72.518, 42.97], [-72.553, 42.85], [-72.458, 42.727],
    [-72.6, 42.727], [-72.75, 42.728], [-72.85, 42.73], [-72.98, 42.733], [-73.08, 42.736],
    [-73.268, 42.739], [-73.268, 42.77], [-73.26, 42.89], [-73.255, 43.08], [-73.25, 43.26],
    [-73.245, 43.35], [-73.24, 43.52], [-73.395, 43.55], [-73.37, 43.68], [-73.38, 43.84],
    [-73.42, 44.03], [-73.38, 44.2], [-73.33, 44.31], [-73.32, 44.47], [-73.33, 44.57],
    [-73.37, 44.7], [-73.35, 44.82], [-73.365, 44.92], [-73.35, 44.995], [-73.348, 45.006],
  ];

  const FALLBACK_CHAMPLAIN_COORDS = [
    [-73.41, 43.55], [-73.4, 43.59], [-73.385, 43.64], [-73.37, 43.68], [-73.355, 43.74],
    [-73.34, 43.82], [-73.38, 43.84], [-73.4, 43.91], [-73.415, 43.98], [-73.42, 44.03],
    [-73.41, 44.08], [-73.385, 44.15], [-73.34, 44.22], [-73.325, 44.25], [-73.3, 44.29],
    [-73.28, 44.31], [-73.285, 44.35], [-73.26, 44.38], [-73.235, 44.39], [-73.22, 44.42],
    [-73.225, 44.46], [-73.245, 44.49], [-73.26, 44.52], [-73.28, 44.545], [-73.25, 44.545],
    [-73.21, 44.54], [-73.19, 44.55], [-73.205, 44.59], [-73.24, 44.625], [-73.2, 44.67],
    [-73.18, 44.73], [-73.14, 44.8], [-73.125, 44.81], [-73.145, 44.825], [-73.16, 44.855],
    [-73.2, 44.91], [-73.18, 44.95], [-73.15, 44.985], [-73.12, 45.02], [-73.16, 45.02],
    [-73.22, 45.01], [-73.27, 45.005], [-73.31, 45.01], [-73.35, 45.01], [-73.36, 44.98],
    [-73.37, 44.93], [-73.36, 44.88], [-73.37, 44.82], [-73.4, 44.75], [-73.41, 44.7],
    [-73.425, 44.64], [-73.435, 44.57], [-73.44, 44.51], [-73.43, 44.44], [-73.39, 44.41],
    [-73.41, 44.35], [-73.425, 44.28], [-73.435, 44.22], [-73.44, 44.15], [-73.45, 44.07],
    [-73.43, 44.03], [-73.41, 43.96], [-73.39, 43.88], [-73.4, 43.84], [-73.385, 43.78],
    [-73.37, 43.7], [-73.39, 43.64], [-73.42, 43.59], [-73.41, 43.55],
  ];

  const FALLBACK_ISLANDS = {
    "Grand Isle": {
      name: "Grand Isle",
      coordinates: [[-73.31, 44.68], [-73.28, 44.71], [-73.27, 44.75], [-73.29, 44.78], [-73.33, 44.77], [-73.35, 44.73], [-73.34, 44.695], [-73.31, 44.68]],
    },
    "South Hero": {
      name: "South Hero",
      coordinates: [[-73.32, 44.61], [-73.29, 44.63], [-73.285, 44.66], [-73.32, 44.675], [-73.35, 44.66], [-73.34, 44.62], [-73.32, 44.61]],
    },
    "North Hero": {
      name: "North Hero",
      coordinates: [[-73.3, 44.78], [-73.28, 44.82], [-73.26, 44.88], [-73.28, 44.91], [-73.31, 44.89], [-73.32, 44.83], [-73.3, 44.78]],
    },
    "Isle La Motte": {
      name: "Isle La Motte",
      coordinates: [[-73.35, 44.84], [-73.33, 44.87], [-73.33, 44.91], [-73.35, 44.92], [-73.36, 44.89], [-73.36, 44.86], [-73.35, 44.84]],
    },
  };

  const DEFAULT_SPINE_COORDS = [
    { lat: 44.93, lon: -72.52, name: "JAY PEAK", elevation_m: 1176 },
    { lat: 44.54, lon: -72.81, name: "MT MANSFIELD", elevation_m: 1339 },
    { lat: 44.32, lon: -72.89, name: "CAMELS HUMP", elevation_m: 1244 },
    { lat: 44.12, lon: -72.93, name: "LINCOLN PEAK", elevation_m: 1212 },
    { lat: 43.60, lon: -72.82, name: "KILLINGTON", elevation_m: 1293 },
    { lat: 42.96, lon: -72.92, name: "MT SNOW", elevation_m: 1093 },
  ];

  const DEFAULT_REFERENCE_TOWNS = [
    { name: "BURLINGTON", lat: 44.4759, lon: -73.2121 },
    { name: "ESSEX JCT (05452)", lat: 44.4906, lon: -73.1112 },
    { name: "ESSEX CENTER", lat: 44.5260, lon: -73.0450 },
    { name: "COLCHESTER", lat: 44.5439, lon: -73.1479 },
    { name: "WILLISTON", lat: 44.4375, lon: -73.0685 },
    { name: "RICHMOND", lat: 44.4053, lon: -72.9926 },
    { name: "UNDERHILL", lat: 44.5275, lon: -72.8950 },
    { name: "MONTPELIER", lat: 44.2601, lon: -72.5754 },
    { name: "RUTLAND", lat: 43.6106, lon: -72.9726 },
    { name: "STOWE", lat: 44.4654, lon: -72.6874 },
  ];

  function normalizeMapBounds(rawBounds, width, height) {
    const w = width || 900;
    const h = height || 440;
    const usableW = w - 84;
    const usableH = h - 56;
    const minLat = rawBounds.minLat != null ? rawBounds.minLat : rawBounds.min_lat;
    const maxLat = rawBounds.maxLat != null ? rawBounds.maxLat : rawBounds.max_lat;
    const minLon = rawBounds.minLon != null ? rawBounds.minLon : rawBounds.min_lon;
    const maxLon = rawBounds.maxLon != null ? rawBounds.maxLon : rawBounds.max_lon;
    const centerLat = (minLat + maxLat) / 2;
    const centerLon = (minLon + maxLon) / 2;
    const cosPhi = Math.cos((centerLat * Math.PI) / 180);
    const spanLat = Math.max(0.01, maxLat - minLat);
    const spanLonEq = Math.max(0.01, (maxLon - minLon) * cosPhi);
    const scale = Math.min(usableW / spanLonEq, usableH / spanLat);
    const visibleSpanLat = usableH / scale;
    const visibleSpanLon = usableW / (scale * cosPhi);
    return {
      minLat: centerLat - visibleSpanLat / 2,
      maxLat: centerLat + visibleSpanLat / 2,
      minLon: centerLon - visibleSpanLon / 2,
      maxLon: centerLon + visibleSpanLon / 2,
    };
  }

  function projectLatLonWithBounds(bounds, lat, lon, dims) {
    const w = (dims && dims.width) || 900;
    const h = (dims && dims.height) || 440;
    const clamp = Boolean(dims && dims.clamp);
    const usableW = w - 84;
    const usableH = h - 56;
    const xFrac = (lon - bounds.minLon) / (bounds.maxLon - bounds.minLon);
    const yFrac = (bounds.maxLat - lat) / (bounds.maxLat - bounds.minLat);
    const x = 42 + xFrac * usableW;
    const y = 28 + yFrac * usableH;
    if (clamp) {
      return { x: Math.max(12, Math.min(w - 12, x)), y: Math.max(12, Math.min(h - 12, y)) };
    }
    return { x, y };
  }

  function unprojectSvgXyWithBounds(bounds, x, y, width, height) {
    const w = width || 900;
    const h = height || 440;
    const xFrac = (x - 42) / (w - 84);
    const yFrac = (y - 28) / (h - 56);
    return {
      lon: bounds.minLon + xFrac * (bounds.maxLon - bounds.minLon),
      lat: bounds.maxLat - yFrac * (bounds.maxLat - bounds.minLat),
    };
  }

  function isCoordInsideBounds(bounds, lat, lon) {
    return lat >= bounds.minLat && lat <= bounds.maxLat && lon >= bounds.minLon && lon <= bounds.maxLon;
  }

  function projectLonLatRing(ctx, coords) {
    return coords.map((pt) => {
      const p = ctx.project(pt[1], pt[0]);
      return `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
    }).join(" ");
  }

  function extractPolygonCoords(feature, fallback) {
    if (!feature) {
      return fallback || [];
    }
    if (feature.geometry && feature.geometry.coordinates && feature.geometry.coordinates[0]) {
      return feature.geometry.coordinates[0];
    }
    return feature.coordinates || feature.exterior || fallback || [];
  }

  function extractLineCoords(feature) {
    if (!feature) {
      return [];
    }
    if (feature.geometry && feature.geometry.coordinates) {
      return feature.geometry.coordinates;
    }
    return feature.coordinates || [];
  }

  function renderBackdropAndClipSvg(w, h) {
    return (
      `<defs>` +
      `<pattern id="tactical-grid" width="45" height="44" patternUnits="userSpaceOnUse">` +
      `<path d="M 45 0 L 0 0 0 44" fill="none" stroke="oklch(0.22 0.02 155)" stroke-width="0.7" />` +
      `</pattern>` +
      `<clipPath id="map-canvas-clip"><rect x="0" y="0" width="${w}" height="${h}" /></clipPath>` +
      `</defs>` +
      `<rect x="0" y="0" width="${w}" height="${h}" fill="oklch(0.12 0.015 155)" />` +
      `<rect x="0" y="0" width="${w}" height="${h}" fill="url(#tactical-grid)" />`
    );
  }

  function renderStateBorderSvg(ctx) {
    const layers = ctx.state.mapLayers;
    const useVtFallback = !ctx.state.selectedState || ctx.state.selectedState === "VT";
    const borderFeature = (layers && layers.state_border) || (useVtFallback ? { coordinates: FALLBACK_STATE_BORDER } : null);
    const coords = extractPolygonCoords(borderFeature, null);
    if (!coords || !coords.length) {
      return "";
    }
    const pts = projectLonLatRing(ctx, coords);
    return `<polygon points="${pts}" fill="none" stroke="oklch(0.42 0.03 155)" stroke-width="1.4" stroke-dasharray="6 4" opacity="0.85" />`;
  }

  function renderGraticuleLinesSvg(ctx) {
    if (!ctx.state.layerVisibility.graticule) {
      return "";
    }
    const b = ctx.bounds;
    const isDetail = b.maxLon - b.minLon < 1.8;
    const stepLon = isDetail ? 5 / 60 : 1.0;
    const stepLat = isDetail ? 2.5 / 60 : 0.5;
    const firstLon = Math.floor(b.minLon / stepLon) * stepLon;
    const firstLat = Math.floor(b.minLat / stepLat) * stepLat;
    const lines = [];
    for (let lon = firstLon; lon <= b.maxLon + stepLon; lon += stepLon) {
      const topPt = ctx.project(b.maxLat, lon);
      const botPt = ctx.project(b.minLat, lon);
      lines.push(`<line x1="${topPt.x.toFixed(1)}" y1="${topPt.y.toFixed(1)}" x2="${botPt.x.toFixed(1)}" y2="${botPt.y.toFixed(1)}" stroke="oklch(0.35 0.04 155 / 0.35)" stroke-width="0.8" stroke-dasharray="2 3" />`);
    }
    for (let lat = firstLat; lat <= b.maxLat + stepLat; lat += stepLat) {
      const leftPt = ctx.project(lat, b.minLon);
      const rightPt = ctx.project(lat, b.maxLon);
      lines.push(`<line x1="${leftPt.x.toFixed(1)}" y1="${leftPt.y.toFixed(1)}" x2="${rightPt.x.toFixed(1)}" y2="${rightPt.y.toFixed(1)}" stroke="oklch(0.35 0.04 155 / 0.35)" stroke-width="0.8" stroke-dasharray="2 3" />`);
    }
    return lines.join("");
  }

  function renderChamplainAndIslandsSvg(ctx) {
    const layers = ctx.state.mapLayers;
    const lc = (layers && layers.lake_champlain) || { coordinates: FALLBACK_CHAMPLAIN_COORDS, islands: FALLBACK_ISLANDS };
    const lcCoords = extractPolygonCoords(lc, FALLBACK_CHAMPLAIN_COORDS);
    if (!lcCoords.length) {
      return "";
    }
    const out = [`<polygon points="${projectLonLatRing(ctx, lcCoords)}" fill="oklch(0.15 0.03 220 / 0.55)" stroke="oklch(0.32 0.05 215)" stroke-width="1.2" />`];
    const islands = lc.islands || FALLBACK_ISLANDS;
    Object.values(islands).forEach((isl) => {
      const islCoords = extractPolygonCoords(isl, []);
      if (!islCoords.length) {
        return;
      }
      out.push(`<polygon points="${projectLonLatRing(ctx, islCoords)}" fill="oklch(0.12 0.015 155)" stroke="oklch(0.28 0.04 215)" stroke-width="0.9" />`);
      const mid = islCoords[Math.floor(islCoords.length / 2)];
      if (mid && isCoordInsideBounds(ctx.bounds, mid[1], mid[0])) {
        const p = ctx.project(mid[1], mid[0]);
        out.push(`<text x="${p.x.toFixed(1)}" y="${p.y.toFixed(1)}" text-anchor="middle" fill="oklch(0.48 0.02 155)" font-family="monospace" font-size="7.5" font-weight="600">${ctx.escapeHtml(isl.name.toUpperCase())}</text>`);
      }
    });
    if (ctx.bounds.minLon <= -73.15 && ctx.bounds.maxLon >= -73.45) {
      const lp = ctx.project(44.52, -73.33);
      out.push(`<text x="${lp.x.toFixed(1)}" y="${lp.y.toFixed(1)}" fill="oklch(0.48 0.05 215)" font-family="monospace" font-size="10" letter-spacing="2" transform="rotate(-75 ${lp.x.toFixed(1)} ${lp.y.toFixed(1)})">LAKE CHAMPLAIN</text>`);
    }
    return out.join("");
  }

  function collectWaterFeatures(layers, targetType, geomType) {
    const base = targetType === "lake" ? (layers && layers.lakes) : (layers && layers.rivers);
    const merged = { ...(base || {}) };
    const waterways = (layers && layers.waterways) || {};
    Object.entries(waterways).forEach(([key, val]) => {
      if (!val) {
        return;
      }
      const gType = val.geometry ? val.geometry.type : "";
      const wType = val.properties ? val.properties.water_type : "";
      if (gType === geomType || wType === targetType) {
        merged[key] = val;
      }
    });
    return Object.values(merged);
  }

  function renderInlandLakesAndRiversSvg(ctx) {
    const out = [];
    const layers = ctx.state.mapLayers;
    collectWaterFeatures(layers, "lake", "Polygon").forEach((lake) => {
      const coords = extractPolygonCoords(lake, []);
      if (!coords.length) {
        return;
      }
      out.push(`<polygon points="${projectLonLatRing(ctx, coords)}" fill="oklch(0.15 0.03 220 / 0.55)" stroke="oklch(0.30 0.05 215)" stroke-width="1.0" />`);
      const mid = coords[0];
      if (mid && isCoordInsideBounds(ctx.bounds, mid[1], mid[0]) && lake.name) {
        const p = ctx.project(mid[1], mid[0]);
        out.push(`<text x="${p.x.toFixed(1)}" y="${(p.y - 4).toFixed(1)}" text-anchor="middle" fill="oklch(0.44 0.04 215)" font-family="monospace" font-size="8" font-weight="600" stroke="oklch(0.12 0.015 155)" stroke-width="2" paint-order="stroke fill">${ctx.escapeHtml(lake.name.toUpperCase())}</text>`);
      }
    });
    collectWaterFeatures(layers, "river", "LineString").forEach((river) => {
      const coords = extractLineCoords(river);
      if (!coords.length) {
        return;
      }
      out.push(`<polyline points="${projectLonLatRing(ctx, coords)}" fill="none" stroke="oklch(0.38 0.06 210)" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round" />`);
      const vis = coords.filter((pt) => isCoordInsideBounds(ctx.bounds, pt[1], pt[0]));
      if (vis.length && river.name) {
        const mid = vis[Math.floor(vis.length / 2)];
        const p = ctx.project(mid[1], mid[0]);
        out.push(`<text x="${p.x.toFixed(1)}" y="${(p.y - 4).toFixed(1)}" fill="oklch(0.42 0.06 210)" font-family="monospace" font-size="8" font-weight="600" letter-spacing="1" stroke="oklch(0.12 0.015 155)" stroke-width="2" paint-order="stroke fill">${ctx.escapeHtml(river.name.toUpperCase())}</text>`);
      }
    });
    return out.join("");
  }

  function renderWaterLayerSvg(ctx) {
    if (!ctx.state.layerVisibility.water) {
      return "";
    }
    return renderChamplainAndIslandsSvg(ctx) + renderInlandLakesAndRiversSvg(ctx);
  }

  function renderCountyAndHighwayLayersSvg(ctx) {
    const out = [];
    const layers = ctx.state.mapLayers;
    if (ctx.state.layerVisibility.counties && layers && layers.county_borders) {
      Object.values(layers.county_borders).forEach((cb) => {
        const coords = extractLineCoords(cb);
        if (coords.length) {
          out.push(`<polyline points="${projectLonLatRing(ctx, coords)}" fill="none" stroke="oklch(0.24 0.02 155)" stroke-width="1.0" stroke-dasharray="3 4" />`);
        }
      });
    }
    if (ctx.state.layerVisibility.corridors && layers && layers.highways) {
      Object.values(layers.highways).forEach((hwy) => {
        const coords = extractLineCoords(hwy);
        if (!coords.length) {
          return;
        }
        out.push(`<polyline points="${projectLonLatRing(ctx, coords)}" fill="none" stroke="oklch(0.30 0.03 80)" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" />`);
        const vis = coords.filter((pt) => isCoordInsideBounds(ctx.bounds, pt[1], pt[0]));
        if (vis.length) {
          const mid = vis[Math.floor(vis.length / 2)];
          const p = ctx.project(mid[1], mid[0]);
          const refName = hwy.ref || hwy.name || "";
          out.push(`<g class="hwy-badge" transform="translate(${p.x.toFixed(1)}, ${p.y.toFixed(1)})"><rect x="-14" y="-7" width="28" height="14" rx="2" fill="oklch(0.14 0.02 80 / 0.92)" stroke="oklch(0.40 0.04 80)" stroke-width="0.8" /><text x="0" y="3.5" text-anchor="middle" fill="oklch(0.85 0.04 80)" font-family="monospace" font-size="8" font-weight="700">${ctx.escapeHtml(refName)}</text></g>`);
        }
      });
    }
    return out.join("");
  }

  function renderMountainSpineSvg(ctx) {
    if (!ctx.state.layerVisibility.spine) {
      return "";
    }
    const out = [];
    const b = ctx.bounds;
    DEFAULT_SPINE_COORDS.forEach((summit) => {
      if (summit.lat >= b.minLat - 0.2 && summit.lat <= b.maxLat + 0.2 && summit.lon >= b.minLon - 0.2 && summit.lon <= b.maxLon + 0.2) {
        const pt = ctx.project(summit.lat, summit.lon);
        const rx = Math.max(18, (0.09 / (b.maxLon - b.minLon)) * (ctx.width - 84));
        const ry = Math.max(28, (0.16 / (b.maxLat - b.minLat)) * (ctx.height - 56));
        out.push(`<ellipse cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" rx="${rx.toFixed(1)}" ry="${ry.toFixed(1)}" fill="oklch(0.18 0.03 155 / 0.40)" stroke="oklch(0.28 0.04 155)" stroke-dasharray="4 3" pointer-events="none" />`);
        out.push(`<ellipse cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" rx="${(rx * 0.55).toFixed(1)}" ry="${(ry * 0.6).toFixed(1)}" fill="oklch(0.22 0.04 155 / 0.45)" stroke="oklch(0.34 0.05 155)" stroke-dasharray="2 2" pointer-events="none" />`);
      }
    });
    const spinePts = DEFAULT_SPINE_COORDS.map((c) => {
      const p = ctx.project(c.lat, c.lon);
      return `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
    }).join(" ");
    out.push(`<polyline points="${spinePts}" fill="none" stroke="oklch(0.36 0.06 155)" stroke-width="1.4" stroke-dasharray="5 4" opacity="0.75" pointer-events="none" />`);
    const summitsMap = ctx.state.mapLayers && ctx.state.mapLayers.summits;
    if (summitsMap) {
      Object.values(summitsMap).forEach((s) => {
        if (isCoordInsideBounds(b, s.lat, s.lon)) {
          const pt = ctx.project(s.lat, s.lon);
          const glyph = s.type === "pass" || s.type === "gap" ? "⋀" : "▲";
          out.push(`<g class="map-summit-node"><text x="${pt.x.toFixed(1)}" y="${(pt.y + 4).toFixed(1)}" text-anchor="middle" fill="oklch(0.72 0.12 155)" font-size="10">${glyph}</text><text x="${(pt.x + 8).toFixed(1)}" y="${(pt.y - 1).toFixed(1)}" fill="oklch(0.85 0.08 155)" font-family="monospace" font-size="8.5" font-weight="700" stroke="oklch(0.12 0.015 155)" stroke-width="2" paint-order="stroke fill">${ctx.escapeHtml(s.name.toUpperCase())}</text><text x="${(pt.x + 8).toFixed(1)}" y="${(pt.y + 8).toFixed(1)}" fill="oklch(0.55 0.03 155)" font-family="monospace" font-size="7.5" stroke="oklch(0.12 0.015 155)" stroke-width="2" paint-order="stroke fill">${Math.round(s.elevation_m)}m</text></g>`);
        }
      });
    }
    return out.join("");
  }

  function renderHeatmapRangeRingsSvg(originPt, origin, pxPerKm, ctx) {
    const rPx = origin.dHorizKm * pxPerKm;
    const r10Px = 10 * pxPerKm;
    const r25Px = 25 * pxPerKm;
    const isMi = ctx.state.distanceUnit === "mi";
    const out = [];
    if (origin.dHorizKm >= 10) {
      out.push(`<circle cx="${originPt.x.toFixed(1)}" cy="${originPt.y.toFixed(1)}" r="${r10Px.toFixed(1)}" fill="none" stroke="oklch(0.76 0.17 155 / 0.60)" stroke-width="1.0" stroke-dasharray="4 3" /><g class="heatmap-range-label"><rect x="${(originPt.x + 8).toFixed(1)}" y="${(originPt.y - r10Px - 8).toFixed(1)}" width="112" height="14" fill="oklch(0.12 0.015 155 / 0.88)" stroke="oklch(0.76 0.17 155 / 0.45)" stroke-width="0.7" rx="1.5" /><text x="${(originPt.x + 12).toFixed(1)}" y="${(originPt.y - r10Px + 2.5).toFixed(1)}" fill="oklch(0.88 0.15 155)" font-family="monospace" font-size="8" font-weight="700">${isMi ? "6.2 mi" : "10 km"} | &gt;15dB LOS</text></g>`);
    }
    if (origin.dHorizKm > 25) {
      out.push(`<circle cx="${originPt.x.toFixed(1)}" cy="${originPt.y.toFixed(1)}" r="${r25Px.toFixed(1)}" fill="none" stroke="oklch(0.75 0.14 205 / 0.55)" stroke-width="1.0" stroke-dasharray="4 4" /><g class="heatmap-range-label"><rect x="${(originPt.x + 8).toFixed(1)}" y="${(originPt.y - r25Px - 8).toFixed(1)}" width="124" height="14" fill="oklch(0.12 0.015 155 / 0.88)" stroke="oklch(0.75 0.14 205 / 0.45)" stroke-width="0.7" rx="1.5" /><text x="${(originPt.x + 12).toFixed(1)}" y="${(originPt.y - r25Px + 2.5).toFixed(1)}" fill="oklch(0.85 0.13 205)" font-family="monospace" font-size="8" font-weight="700">${isMi ? "15.5 mi" : "25 km"} | 6-15dB NLOS</text></g>`);
    }
    out.push(`<circle cx="${originPt.x.toFixed(1)}" cy="${originPt.y.toFixed(1)}" r="${rPx.toFixed(1)}" fill="none" stroke="oklch(0.80 0.16 80 / 0.65)" stroke-width="1.2" stroke-dasharray="6 4" /><g class="heatmap-range-label"><rect x="${(originPt.x + 8).toFixed(1)}" y="${(originPt.y - rPx - 8).toFixed(1)}" width="170" height="14" fill="oklch(0.12 0.015 155 / 0.88)" stroke="oklch(0.80 0.16 80 / 0.45)" stroke-width="0.7" rx="1.5" /><text x="${(originPt.x + 12).toFixed(1)}" y="${(originPt.y - rPx + 2.5).toFixed(1)}" fill="oklch(0.85 0.14 80)" font-family="monospace" font-size="8" font-weight="700">${ctx.formatDist(origin.dHorizKm)} | Radio Horizon (0dB)</text></g>`);
    return out.join("");
  }

  function renderHeatmapViewshedSvg(ctx, heatmapSpec) {
    if (!heatmapSpec) {
      return "";
    }
    const { origin, vsData, vsDirTag, gradId } = heatmapSpec;
    const originPt = ctx.project(origin.lat, origin.lon);
    const latKm = Math.max(0.001, (ctx.bounds.maxLat - ctx.bounds.minLat) * 111.13);
    const pxPerKm = (ctx.height - 56) / latKm;
    const rPx = origin.dHorizKm * pxPerKm;
    const defs =
      `<defs><radialGradient id="${gradId}" cx="${originPt.x.toFixed(1)}" cy="${originPt.y.toFixed(1)}" r="${rPx.toFixed(1)}" gradientUnits="userSpaceOnUse">` +
      `<stop offset="0%" stop-color="oklch(0.76 0.17 155 / 0.40)" stop-opacity="0.40" />` +
      `<stop offset="35%" stop-color="oklch(0.76 0.17 155 / 0.28)" stop-opacity="0.28" />` +
      `<stop offset="65%" stop-color="oklch(0.75 0.14 205 / 0.20)" stop-opacity="0.20" />` +
      `<stop offset="85%" stop-color="oklch(0.80 0.16 80 / 0.12)" stop-opacity="0.12" />` +
      `<stop offset="100%" stop-color="oklch(0.68 0.19 25 / 0.0)" stop-opacity="0.0" /></radialGradient></defs>`;
    let body = `<circle cx="${originPt.x.toFixed(1)}" cy="${originPt.y.toFixed(1)}" r="${rPx.toFixed(1)}" fill="url(#${gradId})" />`;
    if (vsData && vsData.los_polygon && vsData.diffracted_polygon) {
      const diffPts = vsData.diffracted_polygon.map((pt) => {
        const p = ctx.project(pt[0], pt[1]);
        return `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
      }).join(" ");
      const losPts = vsData.los_polygon.map((pt) => {
        const p = ctx.project(pt[0], pt[1]);
        return `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
      }).join(" ");
      body =
        `<polygon points="${diffPts}" fill="oklch(0.75 0.14 205 / 0.18)" stroke="oklch(0.75 0.14 205 / 0.55)" stroke-width="1.2" stroke-dasharray="4 3" />` +
        `<polygon points="${losPts}" fill="oklch(0.76 0.17 155 / 0.32)" stroke="oklch(0.76 0.17 155 / 0.85)" stroke-width="1.5" />` +
        `<g class="heatmap-range-label"><rect x="${(originPt.x + 8).toFixed(1)}" y="${(originPt.y - 12).toFixed(1)}" width="305" height="15" fill="oklch(0.12 0.015 155 / 0.90)" stroke="oklch(0.76 0.17 155 / 0.60)" stroke-width="0.8" rx="2" /><text x="${(originPt.x + 12).toFixed(1)}" y="${(originPt.y - 1.5).toFixed(1)}" fill="oklch(0.88 0.15 155)" font-family="monospace" font-size="8.5" font-weight="700">VIEWSHED [${ctx.escapeHtml(vsDirTag)}]: ${vsData.los_area_sq_km.toFixed(0)} km² LOS | ${vsData.diffracted_area_sq_km.toFixed(0)} km² TOTAL</text></g>`;
    }
    return `${defs}<g id="heatmap-layer" class="heatmap-layer" pointer-events="none">${body}${renderHeatmapRangeRingsSvg(originPt, origin, pxPerKm, ctx)}</g>`;
  }

  function extractCompositePolygons(cv) {
    if (!cv) {
      return [];
    }
    if (cv.composite_polygons && cv.composite_polygons.length) {
      return cv.composite_polygons;
    }
    return cv.individual_polygons ? Object.values(cv.individual_polygons) : [];
  }

  function renderCompositeCoverageRingSvg(ctx, ring, attrs) {
    if (!ring || !ring.length) {
      return "";
    }
    const pts = ring.map((pt) => {
      const lon = Math.abs(pt[0]) > Math.abs(pt[1]) ? pt[0] : pt[1];
      const lat = Math.abs(pt[0]) > Math.abs(pt[1]) ? pt[1] : pt[0];
      const p = ctx.project(lat, lon);
      return `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
    }).join(" ");
    const dashAttr = attrs.dash ? ` stroke-dasharray="${attrs.dash}"` : "";
    return `<polygon points="${pts}" fill="${attrs.color}" fill-opacity="${attrs.opacity}" stroke="${attrs.color}" stroke-width="${attrs.strokeWidth}"${dashAttr} class="${attrs.className}" />`;
  }

  function renderCompositeViewshedsSvg(ctx) {
    const out = [];
    if (ctx.state.showActiveCoverage && ctx.state.activeNetworkViewshed) {
      extractCompositePolygons(ctx.state.activeNetworkViewshed).forEach((ring) => {
        out.push(renderCompositeCoverageRingSvg(ctx, ring, {
          color: "#25d085", opacity: "0.18", strokeWidth: "1.4", dash: "", className: "active-coverage-polygon",
        }));
      });
    }
    if (ctx.state.showWhatIfCoverage && ctx.state.whatIfViewshed) {
      const cv = ctx.state.whatIfViewshed;
      extractCompositePolygons(cv).forEach((ring) => {
        out.push(renderCompositeCoverageRingSvg(ctx, ring, {
          color: "#00e5ff", opacity: "0.22", strokeWidth: "1.6", dash: "4 4", className: "whatif-coverage-polygon",
        }));
      });
      const links = cv.intersite_backhaul_links || [];
      links.forEach((link) => {
        const posA = ctx.findEntityCoord(link.site_a_id);
        const posB = ctx.findEntityCoord(link.site_b_id);
        if (posA && posB) {
          const ptA = ctx.project(posA.lat, posA.lon);
          const ptB = ctx.project(posB.lat, posB.lon);
          const col = link.has_line_of_sight ? "#25d085" : "#ef4444";
          const sw = link.has_line_of_sight ? "2.2" : "1.8";
          const dash = link.has_line_of_sight ? "none" : "5 3";
          out.push(`<line x1="${ptA.x.toFixed(1)}" y1="${ptA.y.toFixed(1)}" x2="${ptB.x.toFixed(1)}" y2="${ptB.y.toFixed(1)}" stroke="${col}" stroke-width="${sw}" stroke-dasharray="${dash}" class="whatif-backhaul-line" />`);
        }
      });
    }
    return out.join("");
  }

  function renderEdgeCoordinateTicksSvg(ctx) {
    const out = [];
    const b = ctx.bounds;
    const latSpan = b.maxLat - b.minLat;
    const lonSpan = b.maxLon - b.minLon;
    [0.20, 0.45, 0.70, 0.90].forEach((frac) => {
      const lat = b.minLat + latSpan * frac;
      const py = ctx.project(lat, b.minLon);
      out.push(`<line x1="0" y1="${py.y.toFixed(1)}" x2="${ctx.width}" y2="${py.y.toFixed(1)}" stroke="oklch(0.20 0.02 155)" stroke-width="0.6" stroke-dasharray="3 3" /><text x="6" y="${(py.y - 3).toFixed(1)}" fill="oklch(0.48 0.02 155)" font-family="monospace" font-size="9">${lat.toFixed(2)}°N</text>`);
      const lon = b.minLon + lonSpan * frac;
      const px = ctx.project(b.minLat, lon);
      out.push(`<line x1="${px.x.toFixed(1)}" y1="0" x2="${px.x.toFixed(1)}" y2="${ctx.height}" stroke="oklch(0.20 0.02 155)" stroke-width="0.6" stroke-dasharray="3 3" /><text x="${(px.x + 4).toFixed(1)}" y="${ctx.height - 6}" fill="oklch(0.48 0.02 155)" font-family="monospace" font-size="9">${lon.toFixed(2)}°W</text>`);
    });
    return out.join("");
  }

  function renderTownsAndGapsSvg(ctx) {
    const out = [];
    const layers = ctx.state.mapLayers;
    if (ctx.state.layerVisibility.towns) {
      const towns = (layers && layers.reference_towns) ? Object.values(layers.reference_towns) : DEFAULT_REFERENCE_TOWNS;
      towns.forEach((t) => {
        if (isCoordInsideBounds(ctx.bounds, t.lat, t.lon)) {
          const pt = ctx.project(t.lat, t.lon);
          out.push(`<g class="map-town-node"><circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="2" fill="oklch(0.52 0.02 155)" stroke="oklch(0.12 0.01 155)" stroke-width="0.8" /><text x="${(pt.x + 5).toFixed(1)}" y="${(pt.y + 3).toFixed(1)}" fill="oklch(0.52 0.02 155)" font-family="monospace" font-size="8.5" stroke="oklch(0.12 0.015 155)" stroke-width="2" paint-order="stroke fill">${ctx.escapeHtml(t.name.toUpperCase())}</text></g>`);
        }
      });
    }
    if (ctx.state.showCoverageGaps || ctx.state.layerVisibility.coverageGaps) {
      (ctx.coverageGaps || []).forEach((gap) => {
        const coord = gap.coordinate || gap;
        const lat = coord.lat != null ? coord.lat : coord.latitude;
        const lon = coord.lon != null ? coord.lon : coord.longitude;
        if (isCoordInsideBounds(ctx.bounds, lat, lon)) {
          const pt = ctx.project(lat, lon);
          const name = ctx.escapeHtml(gap.town_name || gap.name || "GAP");
          out.push(`<g class="mqtt-unobserved-gap"><circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="20" fill="oklch(0.75 0.20 50 / 0.22)" stroke="oklch(0.75 0.20 50)" stroke-width="2" stroke-dasharray="4,3" /><circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="7" fill="oklch(0.75 0.20 50 / 0.45)" stroke="#fff" stroke-width="1" /><circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="3" fill="#ff4d4d" /><text x="${pt.x.toFixed(1)}" y="${(pt.y + 22).toFixed(1)}" fill="#ffb84d" font-family="monospace" font-size="9" font-weight="900" text-anchor="middle" stroke="oklch(0.12 0.015 155)" stroke-width="2.5" paint-order="stroke fill">GAP: ${name}</text></g>`);
        }
      });
    }
    return out.join("");
  }

  function renderTelemetryNodesSvg(ctx, nodes, isMeshCore) {
    const out = [];
    nodes.forEach((node) => {
      const coord = node.coordinate || node;
      const lat = coord.lat != null ? coord.lat : coord.latitude;
      const lon = coord.lon != null ? coord.lon : coord.longitude;
      if (!isCoordInsideBounds(ctx.bounds, lat, lon)) {
        return;
      }
      const pt = ctx.project(lat, lon);
      const nid = ctx.escapeHtml(node.node_id || "");
      const longName = ctx.escapeHtml(node.long_name || "");
      if (isMeshCore) {
        const alias = ctx.escapeHtml(node.short_name || node.name || "MCORE");
        out.push(`<g class="telemetry-node-meshcore" data-node-id="${nid}" data-protocol="meshcore" transform="translate(${pt.x.toFixed(1)}, ${pt.y.toFixed(1)})" style="cursor:pointer;"><polygon points="0,-6.5 6.5,0 0,6.5 -6.5,0" fill="oklch(0.70 0.18 300)" stroke="#ffffff" stroke-width="1.2" /><polygon points="0,-11 11,0 0,11 -11,0" fill="none" stroke="oklch(0.70 0.18 300 / 0.7)" stroke-width="1.2" class="pulsing-ring" /><text x="0" y="-12" fill="oklch(0.85 0.15 300)" font-family="monospace" font-size="8.5" font-weight="bold" text-anchor="middle" stroke="oklch(0.12 0.015 155)" stroke-width="2" paint-order="stroke fill">${alias} [MCORE]</text><title>${alias} [MCORE] — ${longName}</title></g>`);
      } else {
        const alias = ctx.escapeHtml(node.short_name || node.node_id || "MSH");
        out.push(`<g class="telemetry-node-meshtastic" data-node-id="${nid}" data-protocol="meshtastic" transform="translate(${pt.x.toFixed(1)}, ${pt.y.toFixed(1)})" style="cursor:pointer;"><circle cx="0" cy="0" r="4.8" fill="oklch(0.75 0.16 195)" stroke="#ffffff" stroke-width="1.2" /><circle cx="0" cy="0" r="9.5" fill="none" stroke="oklch(0.75 0.16 195 / 0.7)" stroke-width="1.2" class="pulsing-ring" /><text x="0" y="-10" fill="oklch(0.85 0.14 195)" font-family="monospace" font-size="8.5" font-weight="bold" text-anchor="middle" stroke="oklch(0.12 0.015 155)" stroke-width="2" paint-order="stroke fill">${alias} [MSH]</text><title>${alias} [MSH] — ${longName}</title></g>`);
      }
    });
    return out.join("");
  }

  function buildLinkRayBadgeSvg(ptA, ptB, isClear, distLabel, boxHalfW, escapeFn) {
    const rayStroke = isClear ? "oklch(0.78 0.18 155)" : "oklch(0.78 0.16 80)";
    const midX = (ptA.x + ptB.x) / 2;
    const midY = (ptA.y + ptB.y) / 2;
    return (
      `<line x1="${ptA.x.toFixed(1)}" y1="${ptA.y.toFixed(1)}" x2="${ptB.x.toFixed(1)}" y2="${ptB.y.toFixed(1)}" stroke="${rayStroke}" stroke-width="2.5" stroke-dasharray="${isClear ? "none" : "6 4"}" />` +
      `<rect x="${(midX - boxHalfW).toFixed(1)}" y="${(midY - 18).toFixed(1)}" width="${boxHalfW * 2}" height="16" fill="oklch(0.14 0.02 155 / 0.94)" stroke="${rayStroke}" stroke-width="1.0" />` +
      `<text x="${midX.toFixed(1)}" y="${(midY - 6.5).toFixed(1)}" text-anchor="middle" fill="${rayStroke}" font-family="monospace" font-size="9.5" font-weight="700">${escapeFn(distLabel)}</text>`
    );
  }

  function renderBackhaulRouteLegsSvg(ctx) {
    const route = ctx.state.currentRoute;
    if (!route || !route.route_found || !route.legs || route.legs.length <= 1) {
      return "";
    }
    const out = [];
    route.legs.forEach((leg) => {
      const legSrc = ctx.state.sites.find((s) => s.site_id === leg.source_site_id);
      const legDst = ctx.state.sites.find((s) => s.site_id === leg.target_site_id);
      if (legSrc && legDst) {
        const pSrc = ctx.project(legSrc.lat, legSrc.lon);
        const pDst = ctx.project(legDst.lat, legDst.lon);
        const legTitle = ctx.formatRouteLegTitle(leg);
        out.push(`<line x1="${pSrc.x.toFixed(1)}" y1="${pSrc.y.toFixed(1)}" x2="${pDst.x.toFixed(1)}" y2="${pDst.y.toFixed(1)}" stroke="oklch(0.78 0.18 215)" stroke-width="2.2" stroke-dasharray="5 3"><title>${ctx.escapeHtml(legTitle)}</title></line>`);
      }
    });
    return out.join("");
  }

  function renderActiveLinkAndCorridorSvg(ctx, homePt) {
    const out = [];
    const curLink = ctx.state.currentLink;
    const isClear = Boolean(curLink && curLink.fresnel_analysis && curLink.fresnel_analysis.has_line_of_sight);
    const lb = curLink ? curLink.link_budget : null;
    if (ctx.state.linkMode === "backhaul") {
      const nodeA = ctx.state.sites.find((s) => s.site_id === ctx.state.backhaulNodeAId);
      const nodeB = ctx.state.sites.find((s) => s.site_id === ctx.state.backhaulNodeBId);
      if (nodeA && nodeB) {
        const label = lb ? `BACKHAUL: ${ctx.formatDist(lb.distance_km)} | ${lb.link_margin_db >= 0 ? "+" : ""}${lb.link_margin_db.toFixed(1)}dB` : `${nodeA.site_id} <───> ${nodeB.site_id}`;
        out.push(buildLinkRayBadgeSvg(ctx.project(nodeA.lat, nodeA.lon), ctx.project(nodeB.lat, nodeB.lon), isClear, label, 75, ctx.escapeHtml));
        out.push(renderBackhaulRouteLegsSvg(ctx));
      }
    } else {
      const sel = ctx.state.sites.find((s) => s.site_id === ctx.state.selectedSiteId);
      if (sel) {
        const label = lb ? `${ctx.formatDist(lb.distance_km)} | ${lb.link_margin_db >= 0 ? "+" : ""}${lb.link_margin_db.toFixed(1)}dB` : sel.site_id;
        out.push(buildLinkRayBadgeSvg(homePt, ctx.project(sel.lat, sel.lon), isClear, label, 52, ctx.escapeHtml));
      }
    }
    out.push(renderCorridorLinesSvg(ctx));
    return out.join("");
  }

  function renderCorridorLinesSvg(ctx) {
    const out = [];
    const cr = ctx.state.corridorResult;
    if (cr && cr.hops && cr.hops.length > 0) {
      cr.hops.forEach((hop) => {
        const orig = ctx.state.sites.find((s) => s.site_id === hop.origin_site_id);
        const targ = ctx.state.sites.find((s) => s.site_id === hop.target_site_id);
        if (orig && targ) {
          const p1 = ctx.project(orig.lat, orig.lon);
          const p2 = ctx.project(targ.lat, targ.lon);
          const col = hop.has_line_of_sight ? "oklch(0.78 0.18 155)" : "oklch(0.65 0.22 25)";
          out.push(`<line x1="${p1.x.toFixed(1)}" y1="${p1.y.toFixed(1)}" x2="${p2.x.toFixed(1)}" y2="${p2.y.toFixed(1)}" stroke="${col}" stroke-width="3.2" stroke-dasharray="${hop.has_line_of_sight ? "none" : "6 4"}" />`);
        }
      });
      return out.join("");
    }
    const ids = ctx.state.corridorSiteIds || [];
    for (let i = 0; i < ids.length - 1; i++) {
      const orig = ctx.state.sites.find((s) => s.site_id === ids[i]);
      const targ = ctx.state.sites.find((s) => s.site_id === ids[i + 1]);
      if (orig && targ) {
        const p1 = ctx.project(orig.lat, orig.lon);
        const p2 = ctx.project(targ.lat, targ.lon);
        out.push(`<line x1="${p1.x.toFixed(1)}" y1="${p1.y.toFixed(1)}" x2="${p2.x.toFixed(1)}" y2="${p2.y.toFixed(1)}" stroke="oklch(0.78 0.18 215)" stroke-width="2.5" stroke-dasharray="4 4" />`);
      }
    }
    return out.join("");
  }

  function resolveSiteNodeFlags(ctx, site) {
    const isDismantled = site.status === "dismantled";
    const isBackhaul = !isDismantled && ctx.state.linkMode === "backhaul";
    const isNodeA = isBackhaul && site.site_id === ctx.state.backhaulNodeAId;
    const isNodeB = isBackhaul && site.site_id === ctx.state.backhaulNodeBId;
    const isSelected = !isDismantled && (isBackhaul ? (isNodeA || isNodeB) : site.site_id === ctx.state.selectedSiteId);
    const radius = isSelected ? 7.5 : (site.status === "active_on_air" ? 6.2 : (isDismantled ? 4.2 : 4.8));
    return { isDismantled, isNodeA, isNodeB, isSelected, radius };
  }

  function renderSiteNodeHaloSvg(pt, flags) {
    if (flags.isNodeA) {
      return `<circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="13" fill="none" stroke="oklch(0.76 0.17 155)" stroke-width="1.8" stroke-dasharray="3 2" /><text x="${(pt.x + 8).toFixed(1)}" y="${(pt.y - 7).toFixed(1)}" fill="oklch(0.76 0.17 155)" font-family="monospace" font-size="8.5" font-weight="700">[NODE A]</text>`;
    }
    if (flags.isNodeB) {
      return `<circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="13" fill="none" stroke="oklch(0.76 0.13 205)" stroke-width="1.8" stroke-dasharray="3 2" /><text x="${(pt.x + 8).toFixed(1)}" y="${(pt.y - 7).toFixed(1)}" fill="oklch(0.76 0.13 205)" font-family="monospace" font-size="8.5" font-weight="700">[NODE B]</text>`;
    }
    if (flags.isSelected) {
      return `<circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="12" fill="none" stroke="oklch(0.86 0.17 155)" stroke-width="1.5" stroke-dasharray="3 2" />`;
    }
    return "";
  }

  function renderSingleSiteNodeSvg(ctx, site) {
    const flags = resolveSiteNodeFlags(ctx, site);
    const pt = ctx.project(site.lat, site.lon);
    const color = flags.isDismantled ? "oklch(0.50 0.04 30)" : (ctx.statusColors[site.status] || ctx.statusColors.candidate);
    const halo = renderSiteNodeHaloSvg(pt, flags);
    const showLabel = !flags.isDismantled && (flags.isSelected || site.status === "active_on_air" || site.elevation_m >= 600);
    const labelSvg = showLabel ? `<text x="${(pt.x + 8).toFixed(1)}" y="${(pt.y + 3).toFixed(1)}" fill="oklch(0.90 0.02 155)" font-family="monospace" font-size="9.5" font-weight="700">${ctx.escapeHtml(site.site_id)}</text>` : "";
    const statusText = flags.isDismantled ? "[DISMANTLED]" : ctx.escapeHtml(site.status);
    return (
      halo +
      `<g class="map-site-node ${flags.isDismantled ? "site-dismantled" : ""}" data-site-id="${ctx.escapeHtml(site.site_id)}" style="${flags.isDismantled ? "cursor:not-allowed; opacity:0.55;" : "cursor:pointer;"}">` +
      `<circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="${flags.radius}" fill="${color}" stroke="${flags.isDismantled ? "oklch(0.35 0.02 30)" : "oklch(0.12 0.01 155)"}" stroke-width="${flags.isDismantled ? "1.0" : "1.4"}">` +
      `<title>${ctx.escapeHtml(site.site_id)} — ${ctx.escapeHtml(site.name)} (${site.elevation_m}m ASL | ${statusText})</title></circle>${labelSvg}</g>`
    );
  }

  function renderRegistrySitesSvg(ctx) {
    if (ctx.state.layerVisibility.towers === false) {
      return "";
    }
    const out = [];
    ctx.state.sites.forEach((site) => {
      if (isCoordInsideBounds(ctx.bounds, site.lat, site.lon)) {
        out.push(renderSingleSiteNodeSvg(ctx, site));
      }
    });
    return out.join("");
  }

  function buildTowerScreenGrid(ctx, visibleTowers, cellSize) {
    const grid = new Map();
    const size = cellSize || 40;
    visibleTowers.forEach((item) => {
      const pt = ctx.project(item.lat, item.lon);
      const key = `${Math.floor(pt.x / size)}:${Math.floor(pt.y / size)}`;
      let cell = grid.get(key);
      if (!cell) {
        cell = {
          xSum: 0, ySum: 0, count: 0,
          minLat: item.lat, maxLat: item.lat, minLon: item.lon, maxLon: item.lon,
          items: [],
        };
        grid.set(key, cell);
      }
      cell.xSum += pt.x;
      cell.ySum += pt.y;
      cell.count += 1;
      cell.items.push({ item, pt });
      cell.minLat = Math.min(cell.minLat, item.lat);
      cell.maxLat = Math.max(cell.maxLat, item.lat);
      cell.minLon = Math.min(cell.minLon, item.lon);
      cell.maxLon = Math.max(cell.maxLon, item.lon);
    });
    return Array.from(grid.values());
  }

  function renderSingleTowerMarkerSvg(pt, tower, loc, ctx) {
    const cfg = ctx.getTowerConfig(tower.site_type);
    const tier = ctx.resolveTowerFrictionTier(tower);
    const elev = loc.elevation_m != null ? loc.elevation_m : (tower.elevation_m || 0);
    const mast = tower.mast_height_m != null ? tower.mast_height_m : 10;
    return (
      `<g class="tower-marker" data-tower-id="${ctx.escapeHtml(tower.site_id)}" transform="translate(${pt.x.toFixed(1)}, ${pt.y.toFixed(1)})" style="cursor:pointer;">` +
      `<circle cx="0" cy="0" r="5.5" fill="${cfg.color}" stroke="oklch(0.12 0.015 155)" stroke-width="1.2" opacity="0.95" />` +
      `<polygon points="0,-8 2.5,-3.5 -2.5,-3.5" fill="${cfg.color}" />` +
      `<text x="7" y="3" fill="${cfg.color}" font-family="monospace" font-size="8" font-weight="700" stroke="oklch(0.12 0.015 155)" stroke-width="2" paint-order="stroke fill">${ctx.escapeHtml(cfg.label)}</text>` +
      `<title>${ctx.escapeHtml(tower.name)} — ${ctx.escapeHtml(cfg.label)} ${ctx.escapeHtml(cfg.name)} (${Math.round(elev)}m ASL + ${Math.round(mast)}m AGL | Tier ${tier})</title></g>`
    );
  }

  function renderAdHocPinsHomeAndScaleSvg(ctx, homePt) {
    const out = [];
    (ctx.state.adHocPins || []).forEach((pin) => {
      if (isCoordInsideBounds(ctx.bounds, pin.lat, pin.lon)) {
        const pt = ctx.project(pin.lat, pin.lon);
        const pinName = pin.name || "Tactical Pin";
        const textWidth = Math.min(180, Math.max(70, pinName.length * 6.5 + 24));
        out.push(`<g class="adhoc-pin-marker" data-pin-id="${ctx.escapeHtml(pin.pin_id)}" transform="translate(${pt.x.toFixed(1)}, ${pt.y.toFixed(1)})" style="cursor: pointer;"><line x1="0" y1="0" x2="0" y2="-20" stroke="#00e5ff" stroke-width="2" /><polygon points="0,-20 12,-15 0,-10" fill="#00e5ff" stroke="oklch(0.12 0.015 155)" stroke-width="0.8" /><circle cx="0" cy="0" r="3.5" fill="#00e5ff" stroke="oklch(0.12 0.015 155)" stroke-width="1.2" /><rect x="10" y="-22" width="${textWidth}" height="16" fill="oklch(0.12 0.015 155 / 0.90)" stroke="#00e5ff" stroke-width="0.9" rx="2" /><text x="14" y="-10" fill="#00e5ff" font-family="monospace" font-size="9" font-weight="700">[PIN] ${ctx.escapeHtml(pinName)}</text><title>${ctx.escapeHtml(pinName)} (${pin.lat.toFixed(4)}°N, ${Math.abs(pin.lon).toFixed(4)}°W | ${Math.round(pin.elevation_m || 0)}m ASL + ${Math.round(pin.mast_height_m || 10)}m AGL)</title></g>`);
      }
    });
    out.push(renderHomeCrosshairSvg(ctx, homePt));
    out.push(renderScaleBarSvg(ctx));
    return out.join("");
  }

  function renderHomeCrosshairSvg(ctx, homePt) {
    const inView = homePt.x >= 0 && homePt.x <= ctx.width && homePt.y >= 0 && homePt.y <= ctx.height;
    if (inView) {
      return `<g class="map-home-node" transform="translate(${homePt.x.toFixed(1)}, ${homePt.y.toFixed(1)})"><circle cx="0" cy="0" r="10" fill="oklch(0.76 0.17 155 / 0.20)" stroke="oklch(0.76 0.17 155)" stroke-width="1.5" /><line x1="-14" y1="0" x2="14" y2="0" stroke="oklch(0.76 0.17 155)" stroke-width="1.5" /><line x1="0" y1="-14" x2="0" y2="14" stroke="oklch(0.76 0.17 155)" stroke-width="1.5" /><circle cx="0" cy="0" r="3.5" fill="oklch(0.95 0.05 155)" /><text x="12" y="-8" fill="oklch(0.84 0.17 155)" font-family="monospace" font-size="10" font-weight="700">HOME [${ctx.escapeHtml(ctx.state.maidenhead)}]</text></g>`;
    }
    const edgeX = Math.max(18, Math.min(ctx.width - 18, homePt.x));
    const edgeY = Math.max(18, Math.min(ctx.height - 18, homePt.y));
    const alignRight = edgeX > ctx.width - 120;
    return `<g class="map-home-node-offscreen" transform="translate(${edgeX.toFixed(1)}, ${edgeY.toFixed(1)})"><circle cx="0" cy="0" r="7" fill="oklch(0.76 0.17 155 / 0.25)" stroke="oklch(0.76 0.17 155)" stroke-width="1.2" stroke-dasharray="2 2" /><text x="${alignRight ? -8 : 8}" y="3" text-anchor="${alignRight ? "end" : "start"}" fill="oklch(0.76 0.17 155)" font-family="monospace" font-size="8.5" font-weight="700">HOME (${ctx.escapeHtml(ctx.state.maidenhead)})</text></g>`;
  }

  function renderScaleBarSvg(ctx) {
    const b = ctx.bounds;
    const midLat = (b.minLat + b.maxLat) / 2;
    const kmPerDegLon = 111.32 * Math.cos((midLat * Math.PI) / 180);
    const kmPerPx = (Math.abs(b.maxLon - b.minLon) * kmPerDegLon) / (ctx.width - 84);
    const isMiles = ctx.state.distanceUnit === "mi";
    const distPerPx = isMiles ? kmPerPx * 0.621371 : kmPerPx;
    const targetRawDist = 90 * distPerPx;
    const steps = isMiles
      ? [0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 20, 25, 50, 100, 150]
      : [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 25, 50, 100, 200];
    let niceDist = steps[0];
    let minDiff = Math.abs(steps[0] - targetRawDist);
    for (let i = 1; i < steps.length; i++) {
      const diff = Math.abs(steps[i] - targetRawDist);
      if (diff < minDiff) {
        minDiff = diff;
        niceDist = steps[i];
      }
    }
    const barPx = Math.max(30, Math.min(220, niceDist / distPerPx));
    const unit = isMiles ? "mi" : "km";
    return `<g class="map-scale-bar" transform="translate(42, ${ctx.height - 24})"><rect x="-6" y="-18" width="${(barPx + 12).toFixed(1)}" height="24" fill="oklch(0.12 0.015 155 / 0.88)" stroke="oklch(0.26 0.03 155)" stroke-width="0.8" /><line x1="0" y1="-4" x2="0" y2="4" stroke="oklch(0.76 0.17 155)" stroke-width="1.4" /><line x1="0" y1="0" x2="${barPx.toFixed(1)}" y2="0" stroke="oklch(0.76 0.17 155)" stroke-width="1.4" /><line x1="${barPx.toFixed(1)}" y1="-4" x2="${barPx.toFixed(1)}" y2="4" stroke="oklch(0.76 0.17 155)" stroke-width="1.4" /><line x1="${(barPx / 2).toFixed(1)}" y1="-2" x2="${(barPx / 2).toFixed(1)}" y2="2" stroke="oklch(0.76 0.17 155)" stroke-width="0.8" /><text x="${(barPx / 2).toFixed(1)}" y="-6" text-anchor="middle" fill="oklch(0.85 0.15 155)" font-family="monospace" font-size="9" font-weight="700">|───── ${niceDist} ${unit} ─────|</text></g>`;
  }

  function renderVectorMapBaseLayersSvg(ctx, heatmapSpec) {
    const parts = [
      renderBackdropAndClipSvg(ctx.width, ctx.height),
      `<g id="cartographic-layers" clip-path="url(#map-canvas-clip)">`,
      renderStateBorderSvg(ctx),
      renderGraticuleLinesSvg(ctx),
      renderWaterLayerSvg(ctx),
      renderCountyAndHighwayLayersSvg(ctx),
      renderMountainSpineSvg(ctx),
      renderHeatmapViewshedSvg(ctx, heatmapSpec),
      renderCompositeViewshedsSvg(ctx),
      renderEdgeCoordinateTicksSvg(ctx),
      renderTownsAndGapsSvg(ctx),
    ];
    if (ctx.mshNodes && ctx.mshNodes.length) {
      parts.push(renderTelemetryNodesSvg(ctx, ctx.mshNodes, false));
    }
    if (ctx.mcoreNodes && ctx.mcoreNodes.length) {
      parts.push(renderTelemetryNodesSvg(ctx, ctx.mcoreNodes, true));
    }
    parts.push(`</g>`);
    return parts.join("\n");
  }

  function computeMinimapFrame(rawBounds, boxSpec) {
    const bounds = rawBounds || { min_lat: 42.7269, max_lat: 45.0131, min_lon: -73.4379, max_lon: -71.5033 };
    const cosPhi = Math.cos((43.87 * Math.PI) / 180);
    const spanLat = bounds.max_lat - bounds.min_lat;
    const spanLonEq = (bounds.max_lon - bounds.min_lon) * cosPhi;
    const scale = Math.min(boxSpec.uW / spanLonEq, boxSpec.uH / spanLat);
    const offsetX = boxSpec.baseX + (boxSpec.uW - spanLonEq * scale) / 2;
    const offsetY = boxSpec.baseY + (boxSpec.uH - spanLat * scale) / 2;
    return { bounds, cosPhi, scale, offsetX, offsetY };
  }

  function unprojectMinimapClick(rawBounds, clickX, clickY, boxSpec) {
    const f = computeMinimapFrame(rawBounds, boxSpec);
    const targetLon = f.bounds.min_lon + (clickX - f.offsetX) / (f.scale * f.cosPhi);
    const targetLat = f.bounds.max_lat - (clickY - f.offsetY) / f.scale;
    return {
      lat: Math.max(f.bounds.min_lat, Math.min(f.bounds.max_lat, targetLat)),
      lon: Math.max(f.bounds.min_lon, Math.min(f.bounds.max_lon, targetLon)),
    };
  }

  function renderMinimapSvg(miniSvg, state, mapBounds) {
    if (!miniSvg) {
      return;
    }
    const f = computeMinimapFrame(state.minimapData && state.minimapData.bounds, { baseX: 6, baseY: 6, uW: 88, uH: 128 });
    const proj = (lat, lon) => ({
      x: f.offsetX + (lon - f.bounds.min_lon) * f.cosPhi * f.scale,
      y: f.offsetY + (f.bounds.max_lat - lat) * f.scale,
    });
    const parts = [`<rect x="0" y="0" width="100" height="140" fill="oklch(0.10 0.015 155)" />`];
    const borderSrc = (state.minimapData && state.minimapData.state_border) || (state.mapLayers && state.mapLayers.state_border);
    const borderCoords = extractPolygonCoords(borderSrc, FALLBACK_STATE_BORDER);
    if (borderCoords.length) {
      const bPts = borderCoords.map((pt) => {
        const p = proj(pt[1], pt[0]);
        return `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
      }).join(" ");
      parts.push(`<polygon points="${bPts}" fill="oklch(0.16 0.025 155)" stroke="oklch(0.42 0.05 155)" stroke-width="1.2" />`);
    }
    const lcCoords = (state.mapLayers && state.mapLayers.lake_champlain && state.mapLayers.lake_champlain.coordinates) || FALLBACK_CHAMPLAIN_COORDS;
    if (lcCoords.length) {
      const lcPts = lcCoords.map((pt) => {
        const p = proj(pt[1], pt[0]);
        return `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
      }).join(" ");
      parts.push(`<polygon points="${lcPts}" fill="oklch(0.20 0.05 220 / 0.6)" stroke="oklch(0.30 0.05 220)" stroke-width="0.6" />`);
    }
    const tl = proj(Math.min(f.bounds.max_lat, Math.max(f.bounds.min_lat, mapBounds.maxLat)), Math.max(f.bounds.min_lon, Math.min(f.bounds.max_lon, mapBounds.minLon)));
    const br = proj(Math.max(f.bounds.min_lat, Math.min(f.bounds.max_lat, mapBounds.minLat)), Math.min(f.bounds.max_lon, Math.max(f.bounds.min_lon, mapBounds.maxLon)));
    const rx = Math.min(tl.x, br.x);
    const ry = Math.min(tl.y, br.y);
    const rw = Math.max(4, Math.abs(br.x - tl.x));
    const rh = Math.max(4, Math.abs(br.y - tl.y));
    parts.push(`<rect x="${rx.toFixed(1)}" y="${ry.toFixed(1)}" width="${rw.toFixed(1)}" height="${rh.toFixed(1)}" fill="oklch(0.76 0.17 155 / 0.28)" stroke="oklch(0.85 0.17 155)" stroke-width="1.4" stroke-dasharray="2 1" />`);
    parts.push(`<circle cx="${(rx + rw / 2).toFixed(1)}" cy="${(ry + rh / 2).toFixed(1)}" r="2" fill="oklch(0.95 0.05 155)" />`);
    miniSvg.innerHTML = parts.join("\n");
  }

  function attachPanDragListeners(svg, dragState, hooks) {
    svg.style.cursor = "grab";
    svg.addEventListener("mousedown", (e) => {
      if (e.button !== 0) {
        return;
      }
      const rect = svg.getBoundingClientRect();
      if (rect.width && rect.height) {
        const clickSvgX = (e.clientX - rect.left) * (900 / rect.width);
        const clickSvgY = (e.clientY - rect.top) * (440 / rect.height);
        if (clickSvgX >= 770 && clickSvgX <= 885 && clickSvgY >= 275 && clickSvgY <= 425) {
          hooks.onEmbeddedMinimapClick(clickSvgX, clickSvgY);
          return;
        }
      }
      dragState.isDragging = true;
      hooks.setHasDragged(false);
      dragState.distance = 0;
      dragState.startX = e.clientX;
      dragState.startY = e.clientY;
      svg.style.cursor = "grabbing";
    });

    window.addEventListener("mousemove", (e) => {
      if (!dragState.isDragging) {
        return;
      }
      const dxClient = e.clientX - dragState.startX;
      const dyClient = e.clientY - dragState.startY;
      dragState.distance += Math.hypot(dxClient, dyClient);
      if (dragState.distance > 4) {
        hooks.setHasDragged(true);
      }
      dragState.startX = e.clientX;
      dragState.startY = e.clientY;
      const rect = svg.getBoundingClientRect();
      if (!rect.width || !rect.height) {
        return;
      }
      const b = hooks.getBounds();
      const dLon = ((dxClient * (900 / rect.width)) / 816) * (b.maxLon - b.minLon);
      const dLat = ((dyClient * (440 / rect.height)) / 384) * (b.maxLat - b.minLat);
      b.minLon -= dLon;
      b.maxLon -= dLon;
      b.minLat += dLat;
      b.maxLat += dLat;
      hooks.onViewportChanged(b);
    });

    window.addEventListener("mouseup", () => {
      if (!dragState.isDragging) {
        return;
      }
      dragState.isDragging = false;
      svg.style.cursor = "grab";
      if (hooks.getHasDragged()) {
        setTimeout(() => hooks.setHasDragged(false), 60);
      }
    });
  }

  function attachCursorAndZoomListeners(svg, cursorPill, hooks) {
    svg.addEventListener("mousemove", (e) => {
      if (!cursorPill) {
        return;
      }
      const rect = svg.getBoundingClientRect();
      if (!rect.width || !rect.height) {
        return;
      }
      const svgX = (e.clientX - rect.left) * (900 / rect.width);
      const svgY = (e.clientY - rect.top) * (440 / rect.height);
      const b = hooks.getBounds();
      const pt = unprojectSvgXyWithBounds(b, svgX, svgY, 900, 440);
      if (pt.lat >= -90 && pt.lat <= 90 && pt.lon >= -180 && pt.lon <= 180) {
        cursorPill.style.opacity = "1";
        const grid = hooks.calcSquare(pt.lat, pt.lon, 6);
        cursorPill.textContent = `CURSOR: ${pt.lat.toFixed(4)}°N, ${Math.abs(pt.lon).toFixed(4)}°W | ${grid}`;
      }
    });
    svg.addEventListener("mouseleave", () => {
      if (cursorPill) {
        cursorPill.textContent = "CURSOR: --";
        cursorPill.style.opacity = "0.5";
      }
    });
    svg.addEventListener("wheel", (e) => {
      e.preventDefault();
      const rect = svg.getBoundingClientRect();
      if (!rect.width || !rect.height) {
        return;
      }
      const b = hooks.getBounds();
      const zoomFactor = e.deltaY < 0 ? 0.85 : 1.18;
      const curLatSpan = b.maxLat - b.minLat;
      const curLonSpan = b.maxLon - b.minLon;
      const newLatSpan = Math.max(0.015, Math.min(8.0, curLatSpan * zoomFactor));
      const newLonSpan = curLonSpan * (newLatSpan / curLatSpan);
      const svgX = (e.clientX - rect.left) * (900 / rect.width);
      const svgY = (e.clientY - rect.top) * (440 / rect.height);
      const xFrac = Math.max(0, Math.min(1, (svgX - 42) / 816));
      const yFrac = Math.max(0, Math.min(1, (svgY - 28) / 384));
      const mouseLon = b.minLon + xFrac * curLonSpan;
      const mouseLat = b.maxLat - yFrac * curLatSpan;
      b.minLon = mouseLon - xFrac * newLonSpan;
      b.maxLon = b.minLon + newLonSpan;
      b.maxLat = mouseLat + yFrac * newLatSpan;
      b.minLat = b.maxLat - newLatSpan;
      hooks.onViewportChanged(b);
    }, { passive: false });
  }

  function attachMapClickAndDblClickListeners(svg, hooks) {
    svg.addEventListener("click", (e) => {
      if (hooks.getHasDragged() || !hooks.isDropPinMode()) {
        return;
      }
      e.stopPropagation();
      e.preventDefault();
      const rect = svg.getBoundingClientRect();
      if (!rect.width || !rect.height) {
        return;
      }
      const svgX = (e.clientX - rect.left) * (900 / rect.width);
      const svgY = (e.clientY - rect.top) * (440 / rect.height);
      const pt = unprojectSvgXyWithBounds(hooks.getBounds(), svgX, svgY, 900, 440);
      hooks.onDropPin(pt.lat, pt.lon);
    });
    svg.addEventListener("dblclick", (e) => {
      const rect = svg.getBoundingClientRect();
      if (!rect.width || !rect.height) {
        return;
      }
      const svgX = (e.clientX - rect.left) * (900 / rect.width);
      const svgY = (e.clientY - rect.top) * (440 / rect.height);
      const pt = unprojectSvgXyWithBounds(hooks.getBounds(), svgX, svgY, 900, 440);
      hooks.onOpenCustomSite(pt.lat, pt.lon);
    });
  }

  function bindVectorMapPanZoom(svg, cursorPill, hooks) {
    if (!svg) {
      return;
    }
    const dragState = { isDragging: false, startX: 0, startY: 0, distance: 0 };
    attachPanDragListeners(svg, dragState, hooks);
    attachCursorAndZoomListeners(svg, cursorPill, hooks);
    attachMapClickAndDblClickListeners(svg, hooks);
  }

  const vectorMapApi = {
    FALLBACK_STATE_BORDER,
    FALLBACK_CHAMPLAIN_COORDS,
    FALLBACK_ISLANDS,
    DEFAULT_SPINE_COORDS,
    DEFAULT_REFERENCE_TOWNS,
    normalizeMapBounds,
    projectLatLonWithBounds,
    unprojectSvgXyWithBounds,
    renderVectorMapBaseLayersSvg,
    renderActiveLinkAndCorridorSvg,
    renderRegistrySitesSvg,
    buildTowerScreenGrid,
    renderSingleTowerMarkerSvg,
    renderAdHocPinsHomeAndScaleSvg,
    renderMinimapSvg,
    unprojectMinimapClick,
    bindVectorMapPanZoom,
  };

  const root = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : {});
  root.MeshScoutModules = root.MeshScoutModules || {};
  root.MeshScoutModules.vectorMap = vectorMapApi;

  if (typeof module !== "undefined" && module.exports) {
    module.exports = vectorMapApi;
  }
})();
