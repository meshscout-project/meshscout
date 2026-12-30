/**
 * Pure schematic node-link topology SVG layout and renderer (UISP 04 pattern).
 */
import { clear, svgEl } from "./dom.js";

export function computeTopologyLayout(nodes = [], edges = [], width = 800, height = 460) {
  const count = nodes.length;
  if (count === 0) return { nodes: [], edges: [] };
  const padX = Math.min(96, width * 0.14);
  const padY = Math.min(72, height * 0.16);
  const cx = width / 2;
  const cy = height / 2;
  const rx = Math.max(40, width / 2 - padX);
  const ry = Math.max(36, height / 2 - padY);
  const positioned = nodes.map((node, idx) => {
    if (count === 1) return { ...node, x: cx, y: cy };
    if (count === 2) return { ...node, x: idx === 0 ? cx - rx * 0.45 : cx + rx * 0.45, y: cy };
    const angle = (idx / count) * Math.PI * 2 - Math.PI / 2;
    const isHub = idx === 0 && count >= 5;
    const x = isHub ? cx : cx + Math.cos(angle) * rx;
    const y = isHub ? cy : cy + Math.sin(angle) * ry;
    return {
      ...node,
      x: Math.max(padX * 0.4, Math.min(width - padX * 0.4, x)),
      y: Math.max(padY * 0.4, Math.min(height - padY * 0.4, y)),
    };
  });
  const byId = new Map(positioned.map((n) => [n.id, n]));
  const validEdges = edges.filter((e) => byId.has(e.source) && byId.has(e.target));
  return { nodes: positioned, edges: validEdges };
}

function edgeColor(tier) {
  if (tier === "blocked") return "var(--rf-blocked)";
  if (tier === "marginal") return "var(--rf-marginal)";
  return "var(--rf-clear)";
}

export function renderTopologySvg(container, nodes, edges, opts = {}) {
  clear(container);
  const width = opts.width || 900;
  const height = opts.height || 520;
  const layout = computeTopologyLayout(nodes, edges, width, height);
  const byId = new Map(layout.nodes.map((n) => [n.id, n]));
  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "topology-svg",
    role: "img",
    "aria-label": "MeshScout schematic network topology",
  });
  for (const edge of layout.edges) {
    const a = byId.get(edge.source);
    const b = byId.get(edge.target);
    const mx = (a.x + b.x) / 2;
    const my = (a.y + b.y) / 2 - 22;
    const path = svgEl("path", {
      d: `M${a.x},${a.y} Q${mx},${my} ${b.x},${b.y}`,
      fill: "none",
      stroke: edgeColor(edge.tier),
      "stroke-width": "2.2",
      "stroke-dasharray": edge.tier === "marginal" ? "6 4" : edge.tier === "blocked" ? "3 4" : undefined,
      class: "topo-edge",
    });
    svg.appendChild(path);
    if (edge.label) {
      const labelW = Math.max(46, String(edge.label).length * 6.5 + 10);
      svg.appendChild(svgEl("rect", { x: mx - labelW / 2, y: my - 11, width: labelW, height: 17, rx: 4, class: "topo-edge-pill" }));
      svg.appendChild(svgEl("text", { x: mx, y: my + 1, "text-anchor": "middle", class: "topo-edge-label", text: edge.label }));
    }
  }
  for (const node of layout.nodes) {
    const grp = svgEl("g", {
      transform: `translate(${node.x}, ${node.y})`,
      class: `topo-node ${node.isSpof ? "is-spof" : ""}`,
      on: opts.onSelectNode ? { click: () => opts.onSelectNode(node) } : undefined,
    });
    const title = String(node.label || node.id);
    const shortTitle = title.length > 22 ? `${title.slice(0, 21).trimEnd()}...` : title;
    grp.appendChild(svgEl("rect", { x: -78, y: -27, width: 156, height: 54, rx: 10, class: "topo-node-card" }));
    grp.appendChild(svgEl("text", { x: 0, y: -4, "text-anchor": "middle", class: "topo-node-title", text: shortTitle }));
    grp.appendChild(svgEl("text", { x: 0, y: 14, "text-anchor": "middle", class: "topo-node-sub", text: String(node.sublabel || node.role || "").slice(0, 22) }));
    svg.appendChild(grp);
  }
  container.appendChild(svg);
  return layout;
}
