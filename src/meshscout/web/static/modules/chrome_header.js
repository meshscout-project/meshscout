/**
 * Slim 44px top header: subtle brand mark, centered search bar, right utility popovers.
 */
import { apiRequest } from "./api.js";
import { button, clear, el, fieldRow, selectControl, textInput } from "./dom.js";
import { icon } from "./icons.js";
import { setTheme } from "./state.js";

function positionPopover(card, anchor) {
  const rect = anchor.getBoundingClientRect();
  card.style.top = `${rect.bottom + 6}px`;
  card.style.right = `${Math.max(8, window.innerWidth - rect.right)}px`;
}

function mapPresetOptions(list, fallback) {
  const items = (list || []).map((h) => {
    const id = h.id || h.hardware_id || h.protocol_id || h.season_id || h;
    return { value: id, label: h.label || h.name || id };
  });
  return items.length ? items : [fallback];
}

function openThemePopover(layer, anchor, store, handlers) {
  clear(layer);
  const cur = store.getState().theme;
  const card = el("div", { className: "popover-card", role: "menu" });
  const options = [
    { id: "light", label: "Light (Default)", ico: "sun" },
    { id: "dark", label: "Dark (Basalt)", ico: "moon" },
    { id: "system", label: "System", ico: "theme" },
  ];
  for (const opt of options) {
    card.appendChild(
      el(
        "button",
        {
          type: "button",
          className: `popover-item ${cur === opt.id ? "is-active" : ""}`,
          on: {
            click: () => {
              setTheme(store, opt.id);
              handlers.onThemeApplied(opt.id);
              clear(layer);
            },
          },
        },
        el("span", { style: { display: "inline-flex", gap: "8px", alignItems: "center" } }, icon(opt.ico, 15), opt.label)
      )
    );
  }
  positionPopover(card, anchor);
  layer.appendChild(card);
}

async function saveProfile(store, next, layer) {
  store.setState({ clubToken: next.token }, "token");
  const body = { hardware_preset: next.hw, protocol_profile: next.proto, season_profile: next.season };
  const res = await apiRequest(store, "/api/state", { method: "POST", body, progressLabel: "Saving RF profile" });
  const prefs = res.ok && res.data?.preferences ? res.data.preferences : { ...store.getState().preferences, ...body };
  store.setState({ preferences: prefs }, "prefs");
  clear(layer);
}

function openProfilePopover(layer, anchor, store) {
  clear(layer);
  const s = store.getState();
  const p = s.preferences;
  const next = { hw: p.hardware_preset, proto: p.protocol_profile, season: p.season_profile, token: s.clubToken || "" };
  const tokRow = s.hostedMode
    ? fieldRow("Coordinator Token", textInput({ type: "password", value: next.token, placeholder: "X-Club-Token", onInput: (v) => { next.token = v; } }))
    : null;
  const card = el(
    "div",
    { className: "popover-card", role: "dialog", "aria-label": "RF Profile" },
    el("div", { className: "section-title", text: "Active RF Profile" }),
    fieldRow("Hardware Preset", selectControl(mapPresetOptions(s.presets.hardware, next.hw), next.hw, { onChange: (v) => { next.hw = v; } })),
    fieldRow("Protocol Profile", selectControl(mapPresetOptions(s.presets.protocols, next.proto), next.proto, { onChange: (v) => { next.proto = v; } })),
    fieldRow("Seasonal Foliage", selectControl(mapPresetOptions(s.presets.seasons, next.season), next.season, { onChange: (v) => { next.season = v; } })),
    tokRow,
    el(
      "div",
      { className: "btn-row" },
      button("Apply", { className: "btn btn-primary btn-sm", onClick: () => saveProfile(store, next, layer) }),
      button("Close", { className: "btn btn-sm", onClick: () => clear(layer) })
    )
  );
  positionPopover(card, anchor);
  layer.appendChild(card);
}

function openExportPopover(layer, anchor, handlers) {
  clear(layer);
  const items = [
    { label: "GPX Waypoints (.gpx)", href: "/api/export/gpx" },
    { label: "Google Earth KML (.kml)", href: "/api/export/kml" },
    { label: "GeoJSON Nodes (.geojson)", href: "/api/export/geojson" },
    { label: "Portable HTML Report", href: "/api/export/html" },
    { label: "Club Snapshot JSON", href: "/api/export/snapshot" },
  ];
  const card = el("div", { className: "popover-card", role: "menu" }, el("div", { className: "section-title", text: "Export Data" }));
  for (const item of items) {
    card.appendChild(el("a", { href: item.href, className: "popover-item", target: "_blank", rel: "noopener noreferrer", text: item.label }));
  }
  card.appendChild(button("Export ATAK CoT 2.0", { className: "btn btn-sm", onClick: async () => { await handlers.onExportCot(); clear(layer); } }));
  positionPopover(card, anchor);
  layer.appendChild(card);
}

function buildSearchWrap(store, handlers) {
  const input = el("input", {
    type: "search",
    className: "search-input",
    id: "global-search-input",
    placeholder: "Search sites, town, address, or Maidenhead grid",
    "aria-label": "Search sites or geocode address",
    on: {
      input: (ev) => store.setState({ searchQuery: ev.target.value }, "search"),
      keydown: (ev) => {
        if (ev.key === "Enter" && ev.target.value.trim()) {
          ev.preventDefault();
          handlers.onGeocode(ev.target.value.trim());
        }
      },
    },
  });
  return { wrap: el("div", { className: "search-wrap" }, icon("search", 15), input), input };
}

export function mountHeader(container, popoverLayer, store, handlers) {
  clear(container);
  const brand = el("div", { className: "brand-mark" }, el("span", { className: "brand-glyph" }, icon("brand", 16)), el("span", { className: "brand-name", text: "MeshScout" }));
  const { wrap, input } = buildSearchWrap(store, handlers);
  const themeBtn = button("", { className: "icon-btn", title: "Theme (T)", ariaLabel: "Switch color theme", icon: icon("theme", 16), onClick: () => openThemePopover(popoverLayer, themeBtn, store, handlers) });
  const profileBtn = button("", { className: "icon-btn", title: "RF Profile", ariaLabel: "Open RF profile settings", icon: icon("sliders", 16), onClick: () => openProfilePopover(popoverLayer, profileBtn, store) });
  const exportBtn = button("", { className: "icon-btn", title: "Export & Share", ariaLabel: "Open export menu", icon: icon("download", 16), onClick: () => openExportPopover(popoverLayer, exportBtn, handlers) });
  container.appendChild(brand);
  container.appendChild(wrap);
  container.appendChild(el("div", { className: "header-actions" }, themeBtn, profileBtn, exportBtn));
  return { focusSearch: () => input.focus() };
}
