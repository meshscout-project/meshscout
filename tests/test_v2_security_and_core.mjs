import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const STATIC_V2_DIR = path.resolve(__dirname, "../src/meshscout/web/static");

const BANNED_JS_HTML_PATTERNS = [
  { name: "innerHTML", regex: /\binnerHTML\b/ },
  { name: "outerHTML", regex: /\bouterHTML\b/ },
  { name: "insertAdjacentHTML", regex: /\binsertAdjacentHTML\b/ },
  { name: "eval(", regex: /\beval\s*\(/ },
  { name: "new Function", regex: /\bnew\s+Function\b/ },
  {
    name: "external CDN URL",
    regex: /https:\/\/(fonts\.googleapis\.com|unpkg\.com|cdn\.jsdelivr\.net|cdnjs\.cloudflare\.com)/i,
  },
];

const INLINE_EVENT_ATTR_REGEX = /\bon[a-z]+\s*=/i;
const EMOJI_REGEX = /[\p{Extended_Pictographic}]/u;
const ALLOWED_SYMBOLS = new Set(["\u00A9", "\u00AE", "\u2122"]);

function collectFiles(dir) {
  const results = [];
  if (!fs.existsSync(dir)) {
    return results;
  }
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "vendor") continue;
      results.push(...collectFiles(fullPath));
    } else if (/\.(html|js|css)$/i.test(entry.name)) {
      results.push(fullPath);
    }
  }
  return results;
}

test("static_v2_required_files_exist", () => {
  const required = ["index.html", "styles.css", "app.js", "modules/dom.js"];
  for (const rel of required) {
    const target = path.join(STATIC_V2_DIR, rel);
    assert.equal(fs.existsSync(target), true, `Missing required file: ${rel}`);
  }
});

test("static_v2_security_and_anti_slop_scan", () => {
  const files = collectFiles(STATIC_V2_DIR);
  assert.ok(files.length >= 4, `Expected at least 4 static_v2 files, found ${files.length}`);

  for (const filePath of files) {
    const content = fs.readFileSync(filePath, "utf8");
    const rel = path.relative(STATIC_V2_DIR, filePath);

    for (const pattern of BANNED_JS_HTML_PATTERNS) {
      assert.equal(
        pattern.regex.test(content),
        false,
        `Banned pattern ${pattern.name} found in ${rel}`
      );
    }

    if (filePath.endsWith(".html")) {
      assert.equal(
        INLINE_EVENT_ATTR_REGEX.test(content),
        false,
        `Inline event handler attribute found in ${rel}`
      );
    }

    for (const ch of content) {
      if (EMOJI_REGEX.test(ch) && !ALLOWED_SYMBOLS.has(ch)) {
        assert.fail(`Unicode emoji ${JSON.stringify(ch)} found in ${rel}`);
      }
    }
  }
});

test("state_defaults_and_theme_and_layer_toggle", async () => {
  const { createAppState, setTheme, toggleLayer } = await import(
    "../src/meshscout/web/static/modules/state.js"
  );

  const store = createAppState();
  const initial = store.getState();

  assert.equal(initial.theme, "light");
  assert.equal(initial.mode, "plan");
  assert.equal(initial.viewMode, "map");
  assert.equal(initial.airgapOffline, false);
  assert.equal(initial.activeLink, null);

  for (const layer of ["towers", "telemetry", "viewshed", "gaps", "routes", "sites"]) {
    assert.equal(initial.layers[layer], false, `Layer ${layer} should default to false`);
  }

  setTheme(store, "dark");
  assert.equal(store.getState().theme, "dark");

  setTheme(store, "system");
  assert.equal(store.getState().theme, "system");

  setTheme(store, "neon-invalid");
  assert.equal(store.getState().theme, "light");

  let notifications = 0;
  const unsubscribe = store.subscribe(() => {
    notifications += 1;
  });

  toggleLayer(store, "towers");
  assert.equal(store.getState().layers.towers, true);
  assert.ok(Array.isArray(store.getState().sites), "toggleLayer must preserve sites array");
  assert.equal(notifications, 1);

  toggleLayer(store, "towers");
  assert.equal(store.getState().layers.towers, false);
  assert.equal(notifications, 2);

  unsubscribe();
});

test("rf_format_azimuth_distance_tier_and_timing", async () => {
  const { formatAzimuth, formatDistanceKm, classifyLinkTier, formatStageTiming } = await import(
    "../src/meshscout/web/static/modules/rf_format.js"
  );

  assert.ok(formatAzimuth(0).includes("N"));
  assert.ok(formatAzimuth(90).includes("E"));
  assert.ok(formatAzimuth(270).includes("W"));

  const dist = formatDistanceKm(12.345);
  assert.ok(dist.includes("12.3"), `Expected formatted distance to include 12.3, got ${dist}`);

  const clear = classifyLinkTier({ marginDb: 14, hasLos: true });
  const marginal = classifyLinkTier({ marginDb: 4, hasLos: true });
  const blockedNeg = classifyLinkTier({ marginDb: -2, hasLos: true });
  const blockedLos = classifyLinkTier({ marginDb: 15, hasLos: false });

  for (const res of [clear, marginal, blockedNeg, blockedLos]) {
    assert.ok(res.tier);
    assert.ok(res.label);
    assert.ok(res.shape);
    assert.ok(res.colorToken);
  }

  assert.notEqual(clear.tier, marginal.tier);
  assert.notEqual(marginal.tier, blockedNeg.tier);
  assert.equal(blockedNeg.tier, blockedLos.tier);
  assert.notEqual(clear.shape, blockedNeg.shape);
  assert.notEqual(clear.colorToken, marginal.colorToken);

  const timing = formatStageTiming({
    terrain_ms: 12.4,
    link_eval_ms: 8.1,
    solver_ms: 5.5,
    total_ms: 26.0,
  });
  assert.ok(timing.includes("26"));
  assert.ok(timing.includes("12.4") || timing.includes("12"));
  assert.ok(timing.includes("8.1") || timing.includes("8"));
  assert.ok(timing.includes("5.5") || timing.includes("6"));
});

test("declutter_keeps_priority_and_guarantees_zero_overlap", async () => {
  const { declutterLabels } = await import(
    "../src/meshscout/web/static/modules/declutter.js"
  );

  const items = [
    { id: "low", x: 100, y: 100, width: 60, height: 20, priority: 1 },
    { id: "high", x: 110, y: 105, width: 60, height: 20, priority: 10 },
    { id: "far", x: 300, y: 240, width: 50, height: 20, priority: 5 },
  ];

  const kept = declutterLabels(items);
  const keptIds = kept.map((i) => i.id);
  assert.ok(keptIds.includes("high"), "Higher priority label must be kept");
  assert.ok(!keptIds.includes("low"), "Overlapping lower priority label must be dropped");
  assert.ok(keptIds.includes("far"), "Non-overlapping label must be kept");

  for (let i = 0; i < kept.length; i += 1) {
    for (let j = i + 1; j < kept.length; j += 1) {
      const a = kept[i];
      const b = kept[j];
      const overlapX = a.x < b.x + b.width && a.x + a.width > b.x;
      const overlapY = a.y < b.y + b.height && a.y + a.height > b.y;
      assert.equal(overlapX && overlapY, false, `AABB overlap detected between ${a.id} and ${b.id}`);
    }
  }
});

test("topo_contours_and_hillshade_rgba", async () => {
  const { buildContourSegments, buildHillshadeRgba } = await import(
    "../src/meshscout/web/static/modules/topo_contours.js"
  );

  const size = 8;
  const grid = [];
  for (let r = 0; r < size; r += 1) {
    const row = [];
    for (let c = 0; c < size; c += 1) {
      const dx = c - 3.5;
      const dy = r - 3.5;
      row.push(1000 * Math.exp(-(dx * dx + dy * dy) / 6));
    }
    grid.push(row);
  }

  const bounds = { minLat: 44.0, maxLat: 44.1, minLon: -73.1, maxLon: -73.0 };
  const levels = [200, 400, 600, 800];
  const segments = buildContourSegments(grid, bounds, levels);

  assert.ok(Array.isArray(segments) && segments.length > 0, "Expected non-empty contour segments");

  const rgba = buildHillshadeRgba(grid, size, size);
  assert.ok(rgba instanceof Uint8ClampedArray, "Expected Uint8ClampedArray");
  assert.equal(rgba.length, size * size * 4);
  for (let i = 0; i < rgba.length; i += 1) {
    assert.ok(rgba[i] >= 0 && rgba[i] <= 255, `Pixel value out of bounds at ${i}: ${rgba[i]}`);
  }
});

test("fresnel_svg_layout_computes_finite_paths_and_scales", async () => {
  const { computeFresnelLayout } = await import(
    "../src/meshscout/web/static/modules/fresnel_svg.js"
  );

  const points = [
    { distKm: 0, terrainM: 120, losM: 150, fresnelRadiusM: 0 },
    { distKm: 2.5, terrainM: 165, losM: 175, fresnelRadiusM: 18 },
    { distKm: 5.0, terrainM: 140, losM: 200, fresnelRadiusM: 0 },
  ];

  const layout = computeFresnelLayout(points, 640, 240);
  assert.equal(typeof layout.xScale, "function");
  assert.equal(typeof layout.yScale, "function");
  assert.ok(Number.isFinite(layout.minElev));
  assert.ok(Number.isFinite(layout.maxElev));
  assert.ok(layout.maxElev > layout.minElev);

  const xMid = layout.xScale(2.5);
  const yMid = layout.yScale(165);
  assert.ok(Number.isFinite(xMid) && xMid >= 0 && xMid <= 640);
  assert.ok(Number.isFinite(yMid) && yMid >= 0 && yMid <= 240);

  for (const key of ["pathTerrain", "pathLos", "pathFresnel"]) {
    assert.equal(typeof layout[key], "string");
    assert.ok(layout[key].length > 0, `${key} should be a non-empty SVG path string`);
    assert.equal(layout[key].includes("NaN"), false, `${key} must not contain NaN`);
  }
});

test("topology_svg_layout_bounds_and_valid_edges", async () => {
  const { computeTopologyLayout } = await import(
    "../src/meshscout/web/static/modules/topology_svg.js"
  );

  const width = 500;
  const height = 400;
  const nodes = [
    { id: "n1", label: "Gateway" },
    { id: "n2", label: "Relay-A" },
    { id: "n3", label: "Relay-B" },
  ];
  const edges = [
    { source: "n1", target: "n2", tier: "clear" },
    { source: "n2", target: "n3", tier: "marginal" },
  ];

  const layout = computeTopologyLayout(nodes, edges, width, height);
  assert.ok(Array.isArray(layout.nodes) && layout.nodes.length === 3);
  assert.ok(Array.isArray(layout.edges) && layout.edges.length === 2);

  const nodeIds = new Set(layout.nodes.map((n) => n.id));
  for (const node of layout.nodes) {
    assert.ok(Number.isFinite(node.x) && node.x >= 0 && node.x <= width);
    assert.ok(Number.isFinite(node.y) && node.y >= 0 && node.y <= height);
  }

  for (const edge of layout.edges) {
    assert.ok(nodeIds.has(edge.source), `Invalid edge source ${edge.source}`);
    assert.ok(nodeIds.has(edge.target), `Invalid edge target ${edge.target}`);
  }
});

test("cluster_screen_points_conserves_counts_across_regions", async () => {
  const { clusterScreenPoints, declutterLabels } = await import(
    "../src/meshscout/web/static/modules/declutter.js"
  );
  const { deriveStateCode } = await import(
    "../src/meshscout/web/static/modules/map_engine.js"
  );
  assert.equal(deriveStateCode("nh_grafton"), "NH");
  assert.equal(deriveStateCode("ca_qc"), "CA_QC");
  assert.equal(deriveStateCode("ny_essex"), "NY");
  assert.equal(deriveStateCode("vt_chittenden"), "VT");
  assert.equal(deriveStateCode("co_boulder"), "CO");

  const pts = [];
  for (let i = 0; i < 1500; i += 1) {
    pts.push({
      id: `tw-${i}`,
      x: (i * 37) % 1200,
      y: (i * 23) % 700,
      lat: 40 + (i % 100) * 0.02,
      lon: -105 + (i % 80) * 0.02,
      priority: 30 + (i % 15),
    });
  }
  const { clusters, singles } = clusterScreenPoints(pts, 42, 120);
  const total = clusters.reduce((acc, c) => acc + c.count, 0) + singles.length;
  assert.equal(total, 1500, "Clustered + unclustered counts must equal total points");
  assert.ok(clusters.length > 0, "Expected clusters to form on 1500 dense points");

  const labels = declutterLabels([
    { id: "home", x: 100, y: 100, width: 90, height: 22, priority: 100 },
    { id: "site", x: 104, y: 102, width: 90, height: 22, priority: 70 },
    { id: "telem", x: 106, y: 104, width: 90, height: 22, priority: 55 },
    { id: "tower", x: 108, y: 106, width: 90, height: 22, priority: 40 },
    { id: "summit", x: 110, y: 108, width: 90, height: 22, priority: 35 },
    { id: "town", x: 112, y: 110, width: 90, height: 22, priority: 18 },
  ], 8);
  assert.deepEqual(labels.map((l) => l.id), ["home"]);
});
