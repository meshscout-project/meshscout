/**
 * Inline stroke SVG icon factory. Zero Unicode emojis or external icon fonts.
 */
import { svgEl } from "./dom.js";

const ICON_PATHS = {
  brand: [
    ["path", { d: "M4 17l4.5-9 3.5 5 3.5-7 4.5 11" }],
    ["circle", { cx: "12", cy: "17", r: "1.6" }],
  ],
  plan: [
    ["path", { d: "M12 21s-6-5.2-6-10a6 6 0 1 1 12 0c0 4.8-6 10-6 10z" }],
    ["circle", { cx: "12", cy: "11", r: "2.2" }],
  ],
  optimize: [
    ["circle", { cx: "6", cy: "6", r: "2.2" }],
    ["circle", { cx: "18", cy: "6", r: "2.2" }],
    ["circle", { cx: "12", cy: "18", r: "2.2" }],
    ["path", { d: "M8.2 6h7.6M7.2 7.9l3.6 8.2M16.8 7.9l-3.6 8.2" }],
  ],
  live: [
    ["circle", { cx: "12", cy: "12", r: "2" }],
    ["path", { d: "M8.5 8.5a5 5 0 0 0 0 7M15.5 8.5a5 5 0 0 1 0 7" }],
    ["path", { d: "M5.5 5.5a9.2 9.2 0 0 0 0 13M18.5 5.5a9.2 9.2 0 0 1 0 13" }],
  ],
  field: [
    ["rect", { x: "4", y: "5", width: "16", height: "14", rx: "2" }],
    ["path", { d: "M8 9h8M8 13h5M8 17h3" }],
  ],
  search: [
    ["circle", { cx: "11", cy: "11", r: "6.5" }],
    ["path", { d: "M16 16l4.2 4.2" }],
  ],
  sun: [
    ["circle", { cx: "12", cy: "12", r: "4" }],
    ["path", { d: "M12 2.5v2.2M12 19.3v2.2M4.7 4.7l1.6 1.6M17.7 17.7l1.6 1.6M2.5 12h2.2M19.3 12h2.2M4.7 19.3l1.6-1.6M17.7 6.3l1.6-1.6" }],
  ],
  moon: [["path", { d: "M20 14.5A8 8 0 0 1 9.5 4a7 7 0 1 0 10.5 10.5z" }]],
  theme: [
    ["circle", { cx: "12", cy: "12", r: "8.5" }],
    ["path", { d: "M12 3.5a8.5 8.5 0 0 1 0 17z", fill: "currentColor", stroke: "none" }],
  ],
  sliders: [
    ["path", { d: "M4 7h10M18 7h2M4 17h4M12 17h8" }],
    ["circle", { cx: "16", cy: "7", r: "2" }],
    ["circle", { cx: "10", cy: "17", r: "2" }],
  ],
  download: [
    ["path", { d: "M12 4v11M7.5 11l4.5 4.5 4.5-4.5M5 19h14" }],
  ],
  pin: [
    ["path", { d: "M12 20v-6" }],
    ["circle", { cx: "12", cy: "8", r: "4" }],
  ],
  link: [
    ["circle", { cx: "6", cy: "17", r: "2.5" }],
    ["circle", { cx: "18", cy: "7", r: "2.5" }],
    ["path", { d: "M8 15.4L16 8.6" }],
  ],
  peak: [["path", { d: "M3 19l6.5-11 4 6.5 2.5-3.5 5 8z" }]],
  plus: [["path", { d: "M12 5v14M5 12h14" }]],
  minus: [["path", { d: "M5 12h14" }]],
  fit: [["path", { d: "M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" }]],
  layers: [
    ["path", { d: "M12 4l9 5-9 5-9-5 9-5z" }],
    ["path", { d: "M3 13l9 5 9-5" }],
    ["path", { d: "M3 17l9 5 9-5" }],
  ],
  wifi: [
    ["path", { d: "M4 9.5a12 12 0 0 1 16 0" }],
    ["path", { d: "M7.5 13a7 7 0 0 1 9 0" }],
    ["circle", { cx: "12", cy: "17", r: "1.2", fill: "currentColor", stroke: "none" }],
  ],
  offline: [
    ["path", { d: "M3 3l18 18" }],
    ["path", { d: "M6.5 11.5a9 9 0 0 1 10-1.5" }],
    ["circle", { cx: "12", cy: "17", r: "1.2", fill: "currentColor", stroke: "none" }],
  ],
  close: [["path", { d: "M6 6l12 12M18 6L6 18" }]],
  expand: [["path", { d: "M8 14l4-4 4 4" }]],
  collapse: [["path", { d: "M8 10l4 4 4-4" }]],
  table: [
    ["rect", { x: "3.5", y: "4.5", width: "17", height: "15", rx: "1.5" }],
    ["path", { d: "M3.5 9.5h17M9 9.5v10" }],
  ],
  map: [
    ["path", { d: "M3 6l6-2 6 2 6-2v14l-6 2-6-2-6 2z" }],
    ["path", { d: "M9 4v14M15 6v14" }],
  ],
  sites: [
    ["circle", { cx: "12", cy: "12", r: "3" }],
    ["path", { d: "M12 3v3M12 18v3M3 12h3M18 12h3" }],
  ],
  shield: [["path", { d: "M12 3l7 3v5.5c0 4.5-3 7.8-7 9.5-4-1.7-7-5-7-9.5V6l7-3z" }]],
  alert: [
    ["path", { d: "M12 4L3.5 19h17L12 4z" }],
    ["path", { d: "M12 10v4.5M12 17h.01" }],
  ],
};

export function icon(name, size = 18, className = "ico") {
  const primitives = ICON_PATHS[name] || ICON_PATHS.sites;
  const svg = svgEl("svg", {
    viewBox: "0 0 24 24",
    width: size,
    height: size,
    class: className,
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "1.75",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": "true",
  });
  for (const [tag, attrs] of primitives) {
    svg.appendChild(svgEl(tag, attrs));
  }
  return svg;
}

export function statusShape(shape, size = 12) {
  const svg = svgEl("svg", {
    viewBox: "0 0 12 12",
    width: size,
    height: size,
    class: "status-shape",
    "aria-hidden": "true",
  });
  if (shape === "circle") {
    svg.appendChild(svgEl("circle", { cx: 6, cy: 6, r: 4.5, fill: "currentColor" }));
  } else if (shape === "triangle") {
    svg.appendChild(svgEl("polygon", { points: "6,1.5 11,10.5 1,10.5", fill: "currentColor" }));
  } else {
    svg.appendChild(svgEl("polygon", { points: "6,1 11,6 6,11 1,6", fill: "currentColor" }));
  }
  return svg;
}
