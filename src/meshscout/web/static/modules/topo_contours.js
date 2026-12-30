/**
 * Pure marching-squares contour extractor and directional hillshade generator
 * for offline DEM topographic relief rendering.
 */

const EDGE_TABLE = {
  1: [[3, 2]],
  2: [[2, 1]],
  3: [[3, 1]],
  4: [[0, 1]],
  5: [[3, 0], [2, 1]],
  6: [[0, 2]],
  7: [[3, 0]],
  8: [[0, 3]],
  9: [[0, 2]],
  10: [[0, 1], [3, 2]],
  11: [[0, 1]],
  12: [[1, 3]],
  13: [[1, 2]],
  14: [[2, 3]],
};

function interp(v1, v2, level) {
  const denom = v2 - v1;
  if (Math.abs(denom) < 1e-6) return 0.5;
  return Math.max(0, Math.min(1, (level - v1) / denom));
}

function edgePoint(edge, r, c, corners, level) {
  const [tl, tr, br, bl] = corners;
  if (edge === 0) return [r, c + interp(tl, tr, level)];
  if (edge === 1) return [r + interp(tr, br, level), c + 1];
  if (edge === 2) return [r + 1, c + interp(bl, br, level)];
  return [r + interp(tl, bl, level), c];
}

function gridToLatLon(rFrac, cFrac, rows, cols, bounds) {
  const minLat = bounds.minLat ?? bounds.min_lat ?? 0;
  const maxLat = bounds.maxLat ?? bounds.max_lat ?? 1;
  const minLon = bounds.minLon ?? bounds.min_lon ?? 0;
  const maxLon = bounds.maxLon ?? bounds.max_lon ?? 1;
  const lat = minLat + (rFrac / Math.max(1, rows - 1)) * (maxLat - minLat);
  const lon = minLon + (cFrac / Math.max(1, cols - 1)) * (maxLon - minLon);
  return [lat, lon];
}

export function computeContourLevels(minM, maxM, targetSteps = 10) {
  const span = Math.max(10, Number(maxM) - Number(minM));
  const raw = span / targetSteps;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const nice = [1, 2, 2.5, 5, 10].find((m) => m * mag >= raw) * mag;
  const start = Math.ceil(minM / nice) * nice;
  const levels = [];
  for (let v = start; v < maxM; v += nice) {
    levels.push(Math.round(v));
  }
  return levels;
}

export function buildContourSegments(grid, bounds, levels) {
  if (!Array.isArray(grid) || grid.length < 2 || !Array.isArray(levels)) return [];
  const rows = grid.length;
  const cols = grid[0].length;
  const segments = [];
  for (const level of levels) {
    for (let r = 0; r < rows - 1; r += 1) {
      for (let c = 0; c < cols - 1; c += 1) {
        const tl = Number(grid[r][c]);
        const tr = Number(grid[r][c + 1]);
        const br = Number(grid[r + 1][c + 1]);
        const bl = Number(grid[r + 1][c]);
        const mask =
          (tl >= level ? 8 : 0) |
          (tr >= level ? 4 : 0) |
          (br >= level ? 2 : 0) |
          (bl >= level ? 1 : 0);
        const pairs = EDGE_TABLE[mask];
        if (!pairs) continue;
        const corners = [tl, tr, br, bl];
        for (const [e1, e2] of pairs) {
          const p1 = edgePoint(e1, r, c, corners, level);
          const p2 = edgePoint(e2, r, c, corners, level);
          segments.push({
            level,
            isMajor: level % 200 === 0,
            from: gridToLatLon(p1[0], p1[1], rows, cols, bounds),
            to: gridToLatLon(p2[0], p2[1], rows, cols, bounds),
          });
        }
      }
    }
  }
  return segments;
}

function sampleBilinear(grid, rFrac, cFrac) {
  const rows = grid.length;
  const cols = grid[0].length;
  const r0 = Math.max(0, Math.min(rows - 1, Math.floor(rFrac)));
  const c0 = Math.max(0, Math.min(cols - 1, Math.floor(cFrac)));
  const r1 = Math.min(rows - 1, r0 + 1);
  const c1 = Math.min(cols - 1, c0 + 1);
  const dr = rFrac - r0;
  const dc = cFrac - c0;
  const top = grid[r0][c0] * (1 - dc) + grid[r0][c1] * dc;
  const bot = grid[r1][c0] * (1 - dc) + grid[r1][c1] * dc;
  return top * (1 - dr) + bot * dr;
}

export function buildHillshadeRgba(grid, width, height, opts = {}) {
  const rgba = new Uint8ClampedArray(width * height * 4);
  if (!Array.isArray(grid) || grid.length < 2) return rgba;
  const rows = grid.length;
  const cols = grid[0].length;
  const zFactor = opts.zFactor || 0.015;
  const isDark = Boolean(opts.dark);
  const lx = -0.6;
  const ly = 0.6;
  const lz = 0.52;
  for (let y = 0; y < height; y += 1) {
    const rFrac = (1 - y / Math.max(1, height - 1)) * (rows - 1);
    for (let x = 0; x < width; x += 1) {
      const cFrac = (x / Math.max(1, width - 1)) * (cols - 1);
      const dzdx = (sampleBilinear(grid, rFrac, Math.min(cols - 1, cFrac + 0.25)) - sampleBilinear(grid, rFrac, Math.max(0, cFrac - 0.25))) * zFactor;
      const dzdy = (sampleBilinear(grid, Math.min(rows - 1, rFrac + 0.25), cFrac) - sampleBilinear(grid, Math.max(0, rFrac - 0.25), cFrac)) * zFactor;
      const norm = Math.sqrt(dzdx * dzdx + dzdy * dzdy + 1);
      const dot = Math.max(0, (-dzdx * lx - dzdy * ly + lz) / norm);
      const idx = (y * width + x) * 4;
      const base = isDark ? 28 + Math.round(dot * 34) : 185 + Math.round(dot * 58);
      rgba[idx] = Math.min(255, base + (isDark ? 3 : 2));
      rgba[idx + 1] = Math.min(255, base);
      rgba[idx + 2] = Math.max(0, base - (isDark ? 3 : 8));
      rgba[idx + 3] = isDark ? 115 : 88;
    }
  }
  return rgba;
}
