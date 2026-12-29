/**
 * MeshScout SVG Terrain & 60% First Fresnel Zone Profile Chart Renderer.
 * Zero-build Browser (globalThis.MeshScoutModules.fresnelChart) + Node CommonJS.
 */

(function () {
  "use strict";

  const CHART_DIMS = {
    width: 920,
    height: 215,
    padL: 52,
    padR: 26,
    padT: 18,
    padB: 26,
  };

  function setTextIfPresent(qsFn, selector, text) {
    const el = qsFn(selector);
    if (el) {
      el.textContent = text;
    }
    return el;
  }

  function resetFresnelSvgAndReadouts(qsFn) {
    const svg = qsFn("#fresnel-svg");
    if (svg) {
      svg.innerHTML = "";
    }
    setTextIfPresent(
      qsFn,
      "#fresnel-link-title",
      "SELECT TARGET SITE OR TOWER TO EVALUATE 1ST FRESNEL ZONE CLEARANCE"
    );
    ["#tel-distance", "#tel-fspl", "#tel-diff", "#tel-rx", "#tel-reachability"].forEach((sel) => {
      setTextIfPresent(qsFn, sel, "--");
    });
    const marginEl = setTextIfPresent(qsFn, "#tel-margin", "--");
    if (marginEl) {
      marginEl.className = "tel-val";
    }
    const dirMarginsEl = setTextIfPresent(qsFn, "#tel-dir-margins", "--");
    if (dirMarginsEl) {
      dirMarginsEl.removeAttribute("title");
    }
    const clearEl = setTextIfPresent(qsFn, "#tel-fresnel-clear", "--");
    if (clearEl) {
      clearEl.className = "tel-val";
    }
    const reachBadge = qsFn("#fresnel-reachability-badge");
    if (reachBadge) {
      reachBadge.style.display = "none";
    }
  }

  function formatLinkHeadline(linkData, state) {
    if (state.linkMode === "backhaul") {
      const sites = state.sites || [];
      const nodeA = sites.find((s) => s.site_id === state.backhaulNodeAId) || linkData.source;
      const nodeB = sites.find((s) => s.site_id === state.backhaulNodeBId) || linkData.target;
      return `BACKHAUL: ${nodeA.name} [${nodeA.site_id}] <───> ${nodeB.name} [${nodeB.site_id}]`;
    }
    return `${linkData.source.site_id} (${linkData.source.name}) → ${linkData.target.site_id} (${linkData.target.name})`;
  }

  function renderFresnelTitleAndCoreReadouts(linkData, ctx) {
    const lb = linkData.link_budget;
    const qsFn = ctx.qs;
    setTextIfPresent(qsFn, "#fresnel-link-title", formatLinkHeadline(linkData, ctx.state));
    setTextIfPresent(qsFn, "#tel-distance", ctx.formatDist(lb.distance_km, 2));
    setTextIfPresent(qsFn, "#tel-fspl", `${lb.free_space_loss_db.toFixed(1)} dB`);
    setTextIfPresent(qsFn, "#tel-diff", `${lb.diffraction_loss_db.toFixed(1)} dB`);
    setTextIfPresent(qsFn, "#tel-rx", `${lb.rx_power_dbm.toFixed(1)} dBm`);
    const sign = lb.link_margin_db >= 0 ? "+" : "";
    setTextIfPresent(qsFn, "#tel-margin", `${sign}${lb.link_margin_db.toFixed(1)} dB`);
  }

  function renderFresnelClearanceReadout(fa, qsFn) {
    const clearEl = qsFn("#tel-fresnel-clear");
    if (!clearEl) {
      return;
    }
    const pct = (fa.min_clearance_ratio * 100).toFixed(0);
    if (fa.fresnel_60pct_clear) {
      clearEl.textContent = `CLEAR (${pct}% F1)`;
      clearEl.style.color = "oklch(0.76 0.17 155)";
    } else if (fa.has_line_of_sight) {
      clearEl.textContent = `GRAZING (${pct}% F1)`;
      clearEl.style.color = "oklch(0.80 0.16 80)";
    } else {
      clearEl.textContent = `OBSTRUCTED (${fa.min_clearance_m.toFixed(1)}m)`;
      clearEl.style.color = "oklch(0.68 0.19 25)";
    }
  }

  function renderDowntiltReadout(lb, qsFn) {
    const dtEl = qsFn("#tel-downtilt");
    if (!dtEl) {
      return;
    }
    const dt = lb ? lb.downtilt_analysis : null;
    if (!dt) {
      dtEl.textContent = "0.0° (Aligned)";
      dtEl.style.color = "oklch(0.76 0.17 155)";
      return;
    }
    dtEl.title = dt.recommendation || "";
    if (dt.is_overshooting) {
      dtEl.textContent = `OVERSHOOT ${dt.look_down_angle_deg}°`;
      dtEl.style.color = "oklch(0.68 0.19 25)";
    } else if (dt.look_down_angle_deg > 1.0) {
      dtEl.textContent = `${dt.look_down_angle_deg}° (HPBW ${dt.vertical_beamwidth_deg}°)`;
      dtEl.style.color = "oklch(0.80 0.16 80)";
    } else {
      dtEl.textContent = `${dt.look_down_angle_deg}° (Aligned)`;
      dtEl.style.color = "oklch(0.76 0.17 155)";
    }
  }

  function computeFresnelPlotScale(pts) {
    const plotW = CHART_DIMS.width - CHART_DIMS.padL - CHART_DIMS.padR;
    const plotH = CHART_DIMS.height - CHART_DIMS.padT - CHART_DIMS.padB;
    const maxDistKm = Math.max(0.01, pts[pts.length - 1].distance_km);
    let minElev = Infinity;
    let maxElev = -Infinity;
    pts.forEach((p) => {
      minElev = Math.min(minElev, p.terrain_elev_m, p.fresnel_60pct_lower_m);
      maxElev = Math.max(maxElev, p.effective_terrain_m, p.los_height_m, p.fresnel_60pct_upper_m);
    });
    const elevSpan = Math.max(30, maxElev - minElev);
    const yMin = Math.max(0, minElev - elevSpan * 0.08);
    const yMax = maxElev + elevSpan * 0.10;
    const xOf = (distKm) => CHART_DIMS.padL + (distKm / maxDistKm) * plotW;
    const yOf = (elevM) => CHART_DIMS.padT + (1 - (elevM - yMin) / (yMax - yMin)) * plotH;
    return { ...CHART_DIMS, plotW, plotH, maxDistKm, yMin, yMax, xOf, yOf };
  }

  function buildFresnelPolygons(pts, scale) {
    const { padT, plotH, maxDistKm, xOf, yOf } = scale;
    const effTop = pts.map((p) => `${xOf(p.distance_km).toFixed(1)},${yOf(p.effective_terrain_m).toFixed(1)}`);
    const effPolyPoints = [
      `${xOf(0).toFixed(1)},${(padT + plotH).toFixed(1)}`,
      ...effTop,
      `${xOf(maxDistKm).toFixed(1)},${(padT + plotH).toFixed(1)}`,
    ].join(" ");
    const rawTerrainPoints = pts
      .map((p) => `${xOf(p.distance_km).toFixed(1)},${yOf(p.terrain_elev_m).toFixed(1)}`)
      .join(" ");
    const fresnelUpper = pts.map((p) => `${xOf(p.distance_km).toFixed(1)},${yOf(p.fresnel_60pct_upper_m).toFixed(1)}`);
    const fresnelLower = pts.map((p) => `${xOf(p.distance_km).toFixed(1)},${yOf(p.fresnel_60pct_lower_m).toFixed(1)}`);
    const fresnelTubePolygon = [...fresnelUpper, ...fresnelLower.slice().reverse()].join(" ");
    const fresnelLowerLine = fresnelLower.join(" ");
    return { effPolyPoints, rawTerrainPoints, fresnelTubePolygon, fresnelLowerLine };
  }

  function buildFresnelAxesSvg(scale, formatDistFn) {
    const { width, height, padL, padR, padT, plotH, maxDistKm, yMin, yMax, xOf, yOf } = scale;
    const gridLines = [];
    for (let i = 0; i <= 4; i++) {
      const val = yMin + (i / 4) * (yMax - yMin);
      const y = yOf(val);
      gridLines.push(
        `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${width - padR}" y2="${y.toFixed(1)}" stroke="oklch(0.22 0.02 155)" stroke-width="0.8" stroke-dasharray="3 3" />` +
        `<text x="${padL - 6}" y="${(y + 3).toFixed(1)}" text-anchor="end" fill="oklch(0.58 0.02 155)" font-family="monospace" font-size="9.5">${Math.round(val)}m</text>`
      );
    }
    const distTicks = [];
    for (let i = 0; i <= 5; i++) {
      const d = (i / 5) * maxDistKm;
      const x = xOf(d);
      distTicks.push(
        `<line x1="${x.toFixed(1)}" y1="${padT}" x2="${x.toFixed(1)}" y2="${padT + plotH}" stroke="oklch(0.20 0.02 155)" stroke-width="0.6" />` +
        `<text x="${x.toFixed(1)}" y="${height - 7}" text-anchor="middle" fill="oklch(0.60 0.02 155)" font-family="monospace" font-size="9.5">${formatDistFn(d)}</text>`
      );
    }
    return gridLines.join("") + distTicks.join("");
  }

  function resolveLosStrokeColor(fa) {
    if (fa.fresnel_60pct_clear) {
      return "oklch(0.78 0.18 155)";
    }
    if (fa.has_line_of_sight) {
      return "oklch(0.80 0.16 80)";
    }
    return "oklch(0.68 0.19 25)";
  }

  function findClosestProfilePoint(pts, targetDistKm) {
    let closest = pts[0];
    let minDiff = Infinity;
    for (let i = 0; i < pts.length; i++) {
      const diff = Math.abs(pts[i].distance_km - targetDistKm);
      if (diff < minDiff) {
        minDiff = diff;
        closest = pts[i];
      }
    }
    return closest;
  }

  function buildHoverOverlaySvg(closestPt, scale, ctx) {
    const { width, padL, padT, plotH, xOf, yOf } = scale;
    const cx = xOf(closestPt.distance_km);
    const cyTerrain = yOf(closestPt.effective_terrain_m);
    const cyLos = yOf(closestPt.los_height_m);
    const clearPct = (closestPt.clearance_ratio * 100).toFixed(0);
    const clearSign = closestPt.clearance_m >= 0 ? "+" : "";
    const clearColor = closestPt.clearance_m >= 0 ? "oklch(0.88 0.16 155)" : "oklch(0.85 0.18 25)";
    const boxX = Math.min(width - 325, Math.max(padL, cx - 160));
    const unitUpper = ctx.formatDistUnit().toUpperCase();
    const distStr = ctx.formatDistVal(closestPt.distance_km);
    return (
      `<line x1="${cx.toFixed(1)}" y1="${padT}" x2="${cx.toFixed(1)}" y2="${padT + plotH}" stroke="oklch(0.76 0.17 155 / 0.75)" stroke-width="1.2" stroke-dasharray="3 2" />` +
      `<circle cx="${cx.toFixed(1)}" cy="${cyTerrain.toFixed(1)}" r="4" fill="oklch(0.80 0.16 80)" stroke="oklch(0.12 0.015 155)" stroke-width="1.5" />` +
      `<circle cx="${cx.toFixed(1)}" cy="${cyLos.toFixed(1)}" r="3.5" fill="oklch(0.76 0.17 155)" stroke="oklch(0.12 0.015 155)" stroke-width="1.5" />` +
      `<g transform="translate(${boxX.toFixed(1)}, ${padT + 4})">` +
      `<rect x="0" y="0" width="318" height="17" fill="oklch(0.11 0.014 155 / 0.94)" stroke="oklch(0.76 0.17 155 / 0.6)" stroke-width="0.9" rx="2" />` +
      `<text x="6" y="12" fill="oklch(0.92 0.015 155)" font-family="monospace" font-size="9" font-weight="600">` +
      `${unitUpper} ${distStr} | Terr: ${Math.round(closestPt.terrain_elev_m)}m | Bulge: +${closestPt.earth_bulge_m.toFixed(1)}m | ` +
      `F1: <tspan fill="${clearColor}">${clearSign}${closestPt.clearance_m.toFixed(1)}m (${clearPct}%)</tspan>` +
      `</text></g>`
    );
  }

  function bindFresnelHoverCursor(svg, pts, scale, ctx) {
    svg.onmousemove = (e) => {
      const rect = svg.getBoundingClientRect();
      const curLayer = ctx.qs("#fresnel-cursor-layer");
      if (!curLayer || !rect.width) {
        return;
      }
      const mouseSvgX = ((e.clientX - rect.left) / rect.width) * scale.width;
      if (mouseSvgX < scale.padL || mouseSvgX > scale.padL + scale.plotW) {
        curLayer.innerHTML = "";
        return;
      }
      const mouseDistKm = ((mouseSvgX - scale.padL) / scale.plotW) * scale.maxDistKm;
      const closestPt = findClosestProfilePoint(pts, mouseDistKm);
      curLayer.innerHTML = buildHoverOverlaySvg(closestPt, scale, ctx);
    };
    svg.onmouseleave = () => {
      const curLayer = ctx.qs("#fresnel-cursor-layer");
      if (curLayer) {
        curLayer.innerHTML = "";
      }
    };
  }

  function renderFresnelProfileSvg(svg, pts, fa, ctx) {
    const scale = computeFresnelPlotScale(pts);
    const polys = buildFresnelPolygons(pts, scale);
    const axesSvg = buildFresnelAxesSvg(scale, ctx.formatDist);
    const pStart = pts[0];
    const pEnd = pts[pts.length - 1];
    const losStroke = resolveLosStrokeColor(fa);
    const x0 = scale.xOf(pStart.distance_km).toFixed(1);
    const x1 = scale.xOf(pEnd.distance_km).toFixed(1);
    const y0Terr = scale.yOf(pStart.terrain_elev_m).toFixed(1);
    const y0Los = scale.yOf(pStart.los_height_m).toFixed(1);
    const y1Terr = scale.yOf(pEnd.terrain_elev_m).toFixed(1);
    const y1Los = scale.yOf(pEnd.los_height_m).toFixed(1);

    svg.innerHTML =
      `<rect x="0" y="0" width="${scale.width}" height="${scale.height}" fill="oklch(0.13 0.014 155)" />` +
      axesSvg +
      `<polygon points="${polys.fresnelTubePolygon}" fill="oklch(0.76 0.17 155 / 0.13)" stroke="oklch(0.76 0.17 155 / 0.45)" stroke-width="1" />` +
      `<polyline points="${polys.fresnelLowerLine}" fill="none" stroke="oklch(0.76 0.13 205)" stroke-width="1.2" stroke-dasharray="4 3" />` +
      `<polygon points="${polys.effPolyPoints}" fill="oklch(0.24 0.035 155 / 0.85)" stroke="oklch(0.52 0.08 155)" stroke-width="1.6" />` +
      `<polyline points="${polys.rawTerrainPoints}" fill="none" stroke="oklch(0.40 0.03 155)" stroke-width="1" stroke-dasharray="2 2" />` +
      `<line x1="${x0}" y1="${y0Los}" x2="${x1}" y2="${y1Los}" stroke="${losStroke}" stroke-width="2.2" />` +
      `<line x1="${x0}" y1="${y0Terr}" x2="${x0}" y2="${y0Los}" stroke="oklch(0.86 0.17 155)" stroke-width="2.5" />` +
      `<circle cx="${x0}" cy="${y0Los}" r="4" fill="oklch(0.86 0.17 155)" />` +
      `<line x1="${x1}" y1="${y1Terr}" x2="${x1}" y2="${y1Los}" stroke="oklch(0.80 0.16 80)" stroke-width="2.5" />` +
      `<circle cx="${x1}" cy="${y1Los}" r="4" fill="oklch(0.80 0.16 80)" />` +
      `<g id="fresnel-cursor-layer" pointer-events="none"></g>`;

    bindFresnelHoverCursor(svg, pts, scale, ctx);
  }

  const fresnelChartApi = {
    CHART_DIMS,
    resetFresnelSvgAndReadouts,
    renderFresnelTitleAndCoreReadouts,
    renderFresnelClearanceReadout,
    renderDowntiltReadout,
    computeFresnelPlotScale,
    buildFresnelPolygons,
    renderFresnelProfileSvg,
  };

  const root = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : {});
  root.MeshScoutModules = root.MeshScoutModules || {};
  root.MeshScoutModules.fresnelChart = fresnelChartApi;

  if (typeof module !== "undefined" && module.exports) {
    module.exports = fresnelChartApi;
  }
})();
