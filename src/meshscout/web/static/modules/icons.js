/**
 * MeshScout Monoline Inline SVG Icon Catalog (Zero-Build Browser + Node CommonJS).
 * Zero Unicode emojis; crisp 24x24 technical monoline stroke primitives.
 */

(function () {
  "use strict";

  const ICON_PATHS = {
    antenna: '<path d="M12 20v-9M9 20h6M12 11l-3-4h6l-3 4z"/><path d="M7.5 4.5a6.5 6.5 0 0 0 0 9M16.5 4.5a6.5 6.5 0 0 1 0 9"/>',
    tower: '<path d="M8 21l4-17 4 17M6 21h12M9.2 15h5.6M10.4 10h3.2"/><circle cx="12" cy="4" r="1.3"/>',
    link: '<path d="M10 13a5 5 0 0 0 7.07 0l2.12-2.12a5 5 0 0 0-7.07-7.07L10.7 5.2"/><path d="M14 11a5 5 0 0 0-7.07 0L4.8 13.12a5 5 0 0 0 7.07 7.07l1.41-1.41"/>',
    signal: '<path d="M4 19v-3M9 19v-6M14 19v-9M19 19V5"/>',
    map: '<polygon points="3 6 9 3 15 6 21 3 21 18 15 21 9 18 3 21"/><line x1="9" y1="3" x2="9" y2="18"/><line x1="15" y1="6" x2="15" y2="21"/>',
    compass: '<circle cx="12" cy="12" r="9"/><polygon points="15.8 8.2 13.6 13.6 8.2 15.8 10.4 10.4"/>',
    layers: '<polygon points="12 3 2 8 12 13 22 8 12 3"/><polyline points="2 13 12 18 22 13"/><polyline points="2 17.5 12 22.5 22 17.5"/>',
    viewshed: '<circle cx="12" cy="18" r="2"/><path d="M5 14a9.5 9.5 0 0 1 14 0"/><path d="M2.5 10.5a14 14 0 0 1 19 0"/><line x1="12" y1="18" x2="6" y2="7"/><line x1="12" y1="18" x2="18" y2="7"/>',
    bolt: '<polygon points="13 2 4 14 12 14 11 22 20 10 12 10 13 2"/>',
    power: '<path d="M12 2v10"/><path d="M18.36 6.64a9 9 0 1 1-12.73 0"/>',
    solar: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2.5M12 19.5V22M4.93 4.93l1.77 1.77M17.3 17.3l1.77 1.77M2 12h2.5M19.5 12H22M4.93 19.07l1.77-1.77M17.3 6.7l1.77-1.77"/>',
    shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
    security: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><polyline points="9 12 11 14 15 10"/>',
    lock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    warning: '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
    alert: '<circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12.5"/><line x1="12" y1="16" x2="12.01" y2="16"/>',
    check: '<polyline points="20 6 9 17 4 12"/>',
    status: '<circle cx="12" cy="12" r="9"/><polyline points="8.5 12.5 11 15 15.8 9.5"/>',
    download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/>',
    pack: '<path d="M21 8l-9-5-9 5v8l9 5 9-5V8z"/><polyline points="3.3 8 12 13 20.7 8"/><line x1="12" y1="13" x2="12" y2="21"/>',
    archive: '<rect x="2" y="4" width="20" height="5" rx="1"/><path d="M4 9v10a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1V9"/><line x1="10" y1="13" x2="14" y2="13"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.08a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51h.08a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.08a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>',
    sliders: '<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/>',
    radio: '<circle cx="12" cy="12" r="2"/><path d="M16.24 7.76a6 6 0 0 1 0 8.49M7.76 16.24a6 6 0 0 1 0-8.49M19.07 4.93a10 10 0 0 1 0 14.14M4.93 19.07a10 10 0 0 1 0-14.14"/>',
    telemetry: '<polyline points="22 12 18 12 15 20 9 4 6 12 2 12"/>',
    mesh: '<circle cx="6" cy="6" r="2.2"/><circle cx="18" cy="6" r="2.2"/><circle cx="12" cy="18" r="2.2"/><line x1="8.2" y1="6" x2="15.8" y2="6"/><line x1="7.1" y1="8" x2="10.9" y2="16"/><line x1="16.9" y1="8" x2="13.1" y2="16"/>',
    export: '<path d="M14 3h7v7"/><line x1="10" y1="14" x2="21" y2="3"/><path d="M21 14v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5"/>',
    document: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="14" y2="17"/>',
    refresh: '<polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>',
    sync: '<polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/>',
    search: '<circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.35" y2="16.35"/>',
    info: '<circle cx="12" cy="12" r="9"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/>',
    close: '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
    pin: '<path d="M21 10c0 7-9 13-9 13S3 17 3 10a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/>',
    target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.5"/>',
  };

  const ICON_ALIASES = {
    mast: "tower",
    highsite: "tower",
    chain: "link",
    corridor: "link",
    rf: "radio",
    node: "mesh",
    network: "mesh",
    battery: "power",
    sun: "solar",
    fuzz: "privacy",
    privacy: "shield",
    hazard: "warning",
    ok: "check",
    usb: "archive",
    fieldkit: "pack",
    report: "document",
    brief: "document",
    reload: "refresh",
    help: "info",
    x: "close",
    clear: "close",
  };

  function escapeAttr(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/\x22/g, "&quot;")
      .replace(/\x27/g, "&#39;");
  }

  function resolveIconKey(name) {
    if (!name || typeof name !== "string") {
      return "info";
    }
    const clean = name.trim().toLowerCase().replace(/[\s_-]+/g, "");
    if (ICON_PATHS[clean]) {
      return clean;
    }
    if (ICON_ALIASES[clean] && ICON_PATHS[ICON_ALIASES[clean]]) {
      return ICON_ALIASES[clean];
    }
    return "info";
  }

  function hasIcon(name) {
    if (!name || typeof name !== "string") {
      return false;
    }
    const clean = name.trim().toLowerCase().replace(/[\s_-]+/g, "");
    return Boolean(ICON_PATHS[clean] || (ICON_ALIASES[clean] && ICON_PATHS[ICON_ALIASES[clean]]));
  }

  function listIconNames() {
    return Object.keys(ICON_PATHS).sort();
  }

  function normalizeIconOptions(opts) {
    const raw = opts && typeof opts === "object" ? opts : {};
    const sizeNum = Number(raw.size);
    const size = sizeNum > 0 ? sizeNum : 14;
    const strokeNum = Number(raw.strokeWidth);
    const strokeWidth = strokeNum > 0 ? strokeNum : 1.8;
    const className = raw.className ? `ms-icon ${raw.className}` : "ms-icon";
    const title = typeof raw.title === "string" ? raw.title.trim() : "";
    const color = typeof raw.color === "string" && raw.color.trim() ? raw.color.trim() : "currentColor";
    return { size, strokeWidth, className, title, color };
  }

  function getIconSvg(name, opts) {
    const key = resolveIconKey(name);
    const inner = ICON_PATHS[key];
    const cfg = normalizeIconOptions(opts);
    const ariaAttrs = cfg.title
      ? `role="img" aria-label="${escapeAttr(cfg.title)}"`
      : 'aria-hidden="true" focusable="false"';
    const titleNode = cfg.title ? `<title>${escapeAttr(cfg.title)}</title>` : "";
    return (
      `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" ` +
      `width="${cfg.size}" height="${cfg.size}" fill="none" ` +
      `stroke="${escapeAttr(cfg.color)}" stroke-width="${cfg.strokeWidth}" ` +
      `stroke-linecap="round" stroke-linejoin="round" ` +
      `class="${escapeAttr(cfg.className)}" data-icon="${escapeAttr(key)}" ${ariaAttrs}>` +
      `${titleNode}${inner}</svg>`
    );
  }

  const iconsApi = {
    ICON_PATHS,
    ICON_ALIASES,
    resolveIconKey,
    hasIcon,
    listIconNames,
    getIconSvg,
  };

  const root = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : {});
  root.MeshScoutModules = root.MeshScoutModules || {};
  root.MeshScoutModules.icons = iconsApi;

  if (typeof module !== "undefined" && module.exports) {
    module.exports = iconsApi;
  }
})();
