/**
 * Pure SVG terrain and 60% Fresnel zone profile layout and renderer.
 */
import { clear, svgEl } from "./dom.js";
import { formatDistanceKm, formatElevationM } from "./rf_format.js";

function normalizeProfilePoint(pt) {
  const distKm = Number(pt.distKm ?? pt.distance_km ?? 0);
  const terrainM = Number(pt.terrainM ?? pt.effective_terrain_m ?? pt.terrain_elev_m ?? 0);
  const losM = Number(pt.losM ?? pt.los_height_m ?? terrainM);
  const fresnelRadiusM = Number(pt.fresnelRadiusM ?? pt.fresnel_radius_m ?? 0);
  const f60Lower = Number(pt.fresnel_60pct_lower_m ?? losM - 0.6 * fresnelRadiusM);
  const f60Upper = Number(pt.fresnel_60pct_upper_m ?? losM + 0.6 * fresnelRadiusM);
  const clearanceM = Number(pt.clearance_m ?? f60Lower - terrainM);
  return { distKm, terrainM, losM, fresnelRadiusM, f60Lower, f60Upper, clearanceM };
}

function buildLinePath(pts, xScale, yScale, key) {
  return pts
    .map((p, i) => `${i === 0 ? "M" : "L"}${xScale(p.distKm).toFixed(1)},${yScale(p[key]).toFixed(1)}`)
    .join(" ");
}

function buildBandPath(pts, xScale, yScale, upperKey, lowerKey) {
  const top = pts
    .map((p, i) => `${i === 0 ? "M" : "L"}${xScale(p.distKm).toFixed(1)},${yScale(p[upperKey]).toFixed(1)}`)
    .join(" ");
  const bot = [...pts]
    .reverse()
    .map((p) => `L${xScale(p.distKm).toFixed(1)},${yScale(p[lowerKey]).toFixed(1)}`)
    .join(" ");
  return `${top} ${bot} Z`;
}

export function computeFresnelLayout(rawPoints, width = 640, height = 160, pad = {}) {
  const pLeft = pad.left ?? 42;
  const pRight = pad.right ?? 18;
  const pTop = pad.top ?? 16;
  const pBottom = pad.bottom ?? 26;
  const pts = (rawPoints || []).map(normalizeProfilePoint);
  if (pts.length === 0) {
    return {
      points: [],
      minElev: 0,
      maxElev: 100,
      maxDistKm: 1,
      xScale: () => pLeft,
      yScale: () => height - pBottom,
      pathTerrain: "",
      pathTerrainArea: "",
      pathLos: "",
      pathFresnel: "",
    };
  }
  const maxDistKm = Math.max(0.01, pts[pts.length - 1].distKm);
  let minElev = Infinity;
  let maxElev = -Infinity;
  for (const p of pts) {
    minElev = Math.min(minElev, p.terrainM, p.f60Lower);
    maxElev = Math.max(maxElev, p.terrainM, p.f60Upper, p.losM);
  }
  const span = Math.max(20, maxElev - minElev);
  minElev -= span * 0.1;
  maxElev += span * 0.12;
  const innerW = Math.max(10, width - pLeft - pRight);
  const innerH = Math.max(10, height - pTop - pBottom);
  const xScale = (d) => pLeft + (Math.max(0, Math.min(maxDistKm, d)) / maxDistKm) * innerW;
  const yScale = (e) => pTop + (1 - (e - minElev) / (maxElev - minElev)) * innerH;
  const baseLineY = height - pBottom;
  const pathTerrain = buildLinePath(pts, xScale, yScale, "terrainM");
  const pathTerrainArea = `${pathTerrain} L${xScale(maxDistKm).toFixed(1)},${baseLineY.toFixed(1)} L${xScale(0).toFixed(1)},${baseLineY.toFixed(1)} Z`;
  const pathLos = buildLinePath(pts, xScale, yScale, "losM");
  const pathFresnel = buildBandPath(pts, xScale, yScale, "f60Upper", "f60Lower");
  return { points: pts, minElev, maxElev, maxDistKm, xScale, yScale, pathTerrain, pathTerrainArea, pathLos, pathFresnel };
}

export function findNearestProfilePoint(layout, pointerX) {
  if (!layout.points.length) return null;
  let best = layout.points[0];
  let bestDelta = Math.abs(layout.xScale(best.distKm) - pointerX);
  for (const pt of layout.points) {
    const delta = Math.abs(layout.xScale(pt.distKm) - pointerX);
    if (delta < bestDelta) {
      best = pt;
      bestDelta = delta;
    }
  }
  return best;
}

export function renderFresnelSvg(container, rawPoints, opts = {}) {
  clear(container);
  const width = opts.width || 620;
  const height = opts.height || 148;
  const layout = computeFresnelLayout(rawPoints, width, height);
  const tierColor = opts.tier === "blocked" ? "var(--rf-blocked)" : opts.tier === "marginal" ? "var(--rf-marginal)" : "var(--rf-clear)";
  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "fresnel-svg",
    role: "img",
    "aria-label": "Terrain elevation and 60 percent Fresnel clearance profile",
  });
  appendAxes(svg, layout, width, height);
  if (layout.pathFresnel) {
    svg.appendChild(svgEl("path", { d: layout.pathFresnel, fill: tierColor, "fill-opacity": "0.18", stroke: tierColor, "stroke-opacity": "0.55", "stroke-width": "1", "stroke-dasharray": "4 3" }));
  }
  if (layout.pathTerrainArea) {
    svg.appendChild(svgEl("path", { d: layout.pathTerrainArea, class: "fresnel-terrain-fill" }));
    svg.appendChild(svgEl("path", { d: layout.pathTerrain, class: "fresnel-terrain-line" }));
  }
  if (layout.pathLos) {
    svg.appendChild(svgEl("path", { d: layout.pathLos, stroke: tierColor, "stroke-width": "2", fill: "none" }));
  }
  appendEndpointsAndScrub(svg, layout, height, tierColor, opts.onScrub);
  container.appendChild(svg);
  return layout;
}

function appendAxes(svg, layout, width, height) {
  const ticks = [0, 0.5, 1];
  for (const frac of ticks) {
    const elev = layout.minElev + (layout.maxElev - layout.minElev) * frac;
    const y = layout.yScale(elev);
    svg.appendChild(svgEl("line", { x1: 42, y1: y, x2: width - 18, y2: y, class: "fresnel-grid-line" }));
    svg.appendChild(svgEl("text", { x: 38, y: y + 3.5, "text-anchor": "end", class: "fresnel-axis-text", text: `${Math.round(elev)}m` }));
  }
  for (const frac of [0, 0.5, 1]) {
    const d = layout.maxDistKm * frac;
    svg.appendChild(svgEl("text", { x: layout.xScale(d), y: height - 8, "text-anchor": frac === 0 ? "start" : frac === 1 ? "end" : "middle", class: "fresnel-axis-text", text: formatDistanceKm(d) }));
  }
}

function appendEndpointsAndScrub(svg, layout, height, tierColor, onScrub) {
  if (!layout.points.length) return;
  const first = layout.points[0];
  const last = layout.points[layout.points.length - 1];
  svg.appendChild(svgEl("circle", { cx: layout.xScale(first.distKm), cy: layout.yScale(first.losM), r: 4.5, fill: "var(--brand)", stroke: "var(--surface)", "stroke-width": 1.5 }));
  svg.appendChild(svgEl("circle", { cx: layout.xScale(last.distKm), cy: layout.yScale(last.losM), r: 4.5, fill: tierColor, stroke: "var(--surface)", "stroke-width": 1.5 }));
  const cursorLine = svgEl("line", { x1: 0, y1: 14, x2: 0, y2: height - 26, class: "fresnel-scrub-line", opacity: "0" });
  const cursorDot = svgEl("circle", { cx: 0, cy: 0, r: 4, fill: "var(--brand)", stroke: "var(--surface)", "stroke-width": 1.5, opacity: "0" });
  const hitRect = svgEl("rect", { x: 42, y: 12, width: 560, height: height - 38, fill: "transparent", style: { cursor: "crosshair" } });
  const handleMove = (ev) => {
    const rect = svg.getBoundingClientRect();
    const vbW = svg.viewBox.baseVal.width || 620;
    const clientX = ev.touches ? ev.touches[0].clientX : ev.clientX;
    const pt = findNearestProfilePoint(layout, ((clientX - rect.left) / rect.width) * vbW);
    if (!pt) return;
    const x = layout.xScale(pt.distKm);
    cursorLine.setAttribute("x1", x);
    cursorLine.setAttribute("x2", x);
    cursorLine.setAttribute("opacity", "1");
    cursorDot.setAttribute("cx", x);
    cursorDot.setAttribute("cy", layout.yScale(pt.terrainM));
    cursorDot.setAttribute("opacity", "1");
    if (onScrub) onScrub(pt);
  };
  hitRect.addEventListener("pointermove", handleMove);
  hitRect.addEventListener("touchmove", handleMove, { passive: true });
  hitRect.addEventListener("pointerleave", () => {
    cursorLine.setAttribute("opacity", "0");
    cursorDot.setAttribute("opacity", "0");
    if (onScrub) onScrub(null);
  });
  svg.appendChild(cursorLine);
  svg.appendChild(cursorDot);
  svg.appendChild(hitRect);
}

export function formatScrubReadout(pt) {
  if (!pt) return "Hover profile to inspect terrain and 60% Fresnel clearance.";
  return `${formatDistanceKm(pt.distKm)} | Terrain ${formatElevationM(pt.terrainM)} | LOS ${formatElevationM(pt.losM)} | Clear ${pt.clearanceM.toFixed(1)} m`;
}
