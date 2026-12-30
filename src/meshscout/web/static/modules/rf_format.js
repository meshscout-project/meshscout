/**
 * Pure RF formatting, geometry, and redundant status-encoding helpers.
 */

const CARDINALS = [
  "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
  "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
];

export function formatAzimuth(deg) {
  const norm = ((Number(deg) || 0) % 360 + 360) % 360;
  const idx = Math.round(norm / 22.5) % 16;
  return `${Math.round(norm)}\u00B0 ${CARDINALS[idx]}`;
}

export function formatTiltDeg(srcElevM, srcMastM, tgtElevM, tgtMastM, distKm) {
  const distM = Math.max(1, (Number(distKm) || 0) * 1000);
  const deltaM = (Number(tgtElevM) + Number(tgtMastM)) - (Number(srcElevM) + Number(srcMastM));
  const deg = (Math.atan2(deltaM, distM) * 180) / Math.PI;
  return `${deg >= 0 ? "+" : ""}${deg.toFixed(2)}\u00B0`;
}

export function bearingDeg(lat1, lon1, lat2, lon2) {
  const r = Math.PI / 180;
  const p1 = lat1 * r;
  const p2 = lat2 * r;
  const dLon = (lon2 - lon1) * r;
  const y = Math.sin(dLon) * Math.cos(p2);
  const x = Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(dLon);
  return (Math.atan2(y, x) / r + 360) % 360;
}

export function formatDistanceKm(km) {
  const val = Number(km);
  if (!Number.isFinite(val)) return "-- km";
  return `${val.toFixed(val < 10 ? 2 : 1)} km`;
}

export function formatDb(val, unit = "dB") {
  const num = Number(val);
  if (!Number.isFinite(num)) return `-- ${unit}`;
  const sign = unit === "dB" && num > 0 ? "+" : "";
  return `${sign}${num.toFixed(1)} ${unit}`;
}

export function formatElevationM(meters) {
  const num = Number(meters);
  if (!Number.isFinite(num)) return "-- m";
  return `${Math.round(num)} m`;
}

export function formatCoordPair(lat, lon) {
  const a = Number(lat);
  const b = Number(lon);
  if (!Number.isFinite(a) || !Number.isFinite(b)) return "--, --";
  return `${a.toFixed(5)}, ${b.toFixed(5)}`;
}

export function classifyLinkTier(input = {}) {
  const marginDb = Number(input.marginDb);
  const hasLos = input.hasLos !== false;
  if (!hasLos || !Number.isFinite(marginDb) || marginDb < 0) {
    return {
      tier: "blocked",
      label: "Blocked / NLOS",
      shape: "diamond",
      colorToken: "--rf-blocked",
    };
  }
  if (marginDb < 10) {
    return {
      tier: "marginal",
      label: "Marginal",
      shape: "triangle",
      colorToken: "--rf-marginal",
    };
  }
  return {
    tier: "clear",
    label: "Clear LOS",
    shape: "circle",
    colorToken: "--rf-clear",
  };
}

export function formatStageTiming(timing) {
  if (!timing || typeof timing !== "object") return "";
  const t = Number(timing.terrain_ms || 0).toFixed(1);
  const l = Number(timing.link_eval_ms || 0).toFixed(1);
  const s = Number(timing.solver_ms || 0).toFixed(1);
  const tot = Number(timing.total_ms || 0).toFixed(1);
  return `Total ${tot} ms (terrain ${t} ms | eval ${l} ms | solver ${s} ms)`;
}

export function statusTone(status) {
  const s = String(status || "").toLowerCase();
  if (s === "active_on_air") return "clear";
  if (s === "testing") return "marginal";
  if (s === "blocked" || s === "dismantled") return "blocked";
  return "neutral";
}

export function signalFillPct(rxDbm) {
  const val = Number(rxDbm);
  if (!Number.isFinite(val)) return 0;
  return Math.max(0, Math.min(100, Math.round(((val + 142) / 72) * 100)));
}

export function shortLabel(text, maxLen = 24) {
  const raw = String(text || "").trim();
  if (!raw) return "";
  const parts = raw.split(",").map((p) => p.trim()).filter(Boolean);
  let candidate = parts[0] || raw;
  if (/^\d+[a-z]?$/i.test(candidate)) {
    candidate = parts[2] || parts[1] || "Home QTH";
  }
  return candidate.length > maxLen ? `${candidate.slice(0, maxLen - 1).trimEnd()}...` : candidate;
}
