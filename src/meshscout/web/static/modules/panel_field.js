/**
 * Mode 4: Field Ops panel (Workflows 7 & 8).
 */
import { apiRequest, buildQuery } from "./api.js";
import { badge, button, el, fieldRow, kvRow, selectControl, textInput } from "./dom.js";

export function buildFieldPanel(store, ctx) {
  const tab = store.getState().subTab.field || "solar";
  return tab === "packs" ? renderPacksTab(store, ctx) : renderSolarTab(store, ctx);
}

function buildSolarCard(store, ctx, f, show) {
  const simHome = async () => {
    const p = store.getState().preferences;
    const res = await apiRequest(store, "/api/solar/simulate", { method: "POST", body: { lat: p.home_lat, lon: p.home_lon, panel_watts: Number(f.panelW), battery_capacity_wh: Number(f.battWh) }, progressLabel: "Simulating winter solar" });
    if (res.ok) show(res.data.report); else ctx.notify(res.error);
  };
  const compare = async () => {
    const res = await apiRequest(store, `/api/solar/site/${encodeURIComponent(f.target)}${buildQuery({ panel_watts: f.panelW, battery_capacity_wh: f.battWh })}`);
    if (res.ok) show({ lifepo4: res.data.lifepo4?.survives_worst_case, lto: res.data.lto?.survives_worst_case }); else ctx.notify(res.error);
  };
  return el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "Winter Solar Autonomy" }),
    el("div", { className: "field-grid-2" }, fieldRow("Panel (W)", textInput({ type: "number", value: f.panelW, onInput: (v) => { f.panelW = v; } })), fieldRow("Battery (Wh)", textInput({ type: "number", value: f.battWh, onInput: (v) => { f.battWh = v; } }))),
    el("div", { className: "btn-row" }, button("Simulate Home", { className: "btn btn-primary btn-sm", onClick: simHome }), button("Compare LiFePO4 / LTO", { className: "btn btn-sm", disabled: !f.hasSite, onClick: compare }))
  );
}

function buildProvisionCard(store, ctx, siteIds, f, show) {
  const gen = async () => {
    const res = await apiRequest(store, `/api/provision/${encodeURIComponent(f.target)}`, { method: "POST", body: { target: f.fw } });
    if (res.ok) show(res.data.payload); else ctx.notify(res.error);
  };
  return el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "Provisioning & Landowner Pitch" }),
    fieldRow("Site", selectControl(siteIds.length ? siteIds : [f.target], f.target, { onChange: (v) => { f.target = v; } })),
    fieldRow("Firmware Target", selectControl(["meshtastic", "meshcore", "reticulum"], f.fw, { onChange: (v) => { f.fw = v; } })),
    el("div", { className: "btn-row" }, button("Generate Config", { className: "btn btn-primary btn-sm", onClick: gen }), el("a", { href: `/api/pitch-sheet/${encodeURIComponent(f.target)}`, target: "_blank", rel: "noopener noreferrer", className: "btn btn-sm", text: "Pitch Brief" }))
  );
}

function renderSolarTab(store, ctx) {
  const siteIds = store.getState().sites.map((x) => x.site_id);
  const f = { target: siteIds[0] || "VT-CHIT-MANS-01", hasSite: siteIds.length > 0, panelW: "15", battWh: "60", fw: "meshtastic" };
  const out = el("pre", { className: "code-block", text: "Run solar simulation or generate firmware config." });
  const show = (v) => { out.textContent = JSON.stringify(v, null, 2); };
  return el("div", { className: "list-stack", style: { gap: "10px" } }, buildSolarCard(store, ctx, f, show), buildProvisionCard(store, ctx, siteIds, f, show), out);
}

function buildPackRow(store, ctx, pack, installed, refresh) {
  const actions = [];
  if (pack.bounds) {
    actions.push(button("Zoom to Pack", {
      className: "btn btn-sm",
      onClick: () => {
        ctx.mapEngine.fitBounds(pack.bounds);
        store.setState((st) => ({ layers: { ...st.layers, towers: true } }), "layer:towers");
        ctx.onViewportTowers?.(ctx.mapEngine.map.getBounds());
      },
    }));
  }
  if (installed) {
    actions.push(button("Remove", {
      className: "btn btn-sm",
      onClick: async () => {
        const res = await apiRequest(store, `/api/v1/packs/${encodeURIComponent(pack.pack_id)}`, { method: "DELETE" });
        if (res.ok) refresh(); else ctx.notify(res.error);
      },
    }));
  } else {
    actions.push(button("Install", {
      className: "btn btn-primary btn-sm",
      onClick: async () => {
        const res = await apiRequest(store, "/api/v1/packs/install", { method: "POST", body: { region_codes: [pack.region_code] }, progressLabel: `Installing ${pack.region_code}` });
        if (res.ok) refresh(); else ctx.notify(res.error);
      },
    }));
  }
  const meta = `${pack.region_code} | ${pack.site_count || pack.row_count || 0} sites`;
  return el("div", { className: "site-card" }, el("div", { className: "site-card-head" }, el("span", { className: "site-card-title", text: pack.pack_id }), badge(installed ? "installed" : "available", installed ? "clear" : "neutral")), el("div", { className: "site-card-meta mono", text: meta }), el("div", { className: "btn-row" }, ...actions));
}

function buildPacksCard(store, ctx, show) {
  const listWrap = el("div", { className: "list-stack" });
  const run = async (url, opts, onOk) => {
    const res = await apiRequest(store, url, opts);
    if (res.ok) onOk(res.data); else ctx.notify(res.error);
  };
  const loadPacks = () => run("/api/v1/packs", {}, (d) => {
    while (listWrap.firstChild) listWrap.removeChild(listWrap.firstChild);
    for (const p of d.installed || []) listWrap.appendChild(buildPackRow(store, ctx, p, true, loadPacks));
    for (const p of (d.available || []).slice(0, 6)) listWrap.appendChild(buildPackRow(store, ctx, p, false, loadPacks));
    show({ installed: d.installed?.length || 0, available: d.available?.length || 0 });
  });
  return el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "Regional Packs & Tower Catalog" }),
    el("div", { className: "btn-row" }, badge("Civic sites: ODbL 1.0", "neutral"), badge("FCC / ISED: Public", "clear")),
    el(
      "div",
      { className: "btn-row" },
      button("List Packs", { className: "btn btn-sm", onClick: loadPacks }),
      button("Search Towers", { className: "btn btn-primary btn-sm", onClick: () => run("/api/towers/search?limit=500", { progressLabel: "Searching tower catalog" }, (d) => { store.setState((st) => ({ towers: d.towers || [], layers: { ...st.layers, towers: true } }), "towers"); ctx.mapEngine.scheduleRender(); show({ count: d.count }); }) }),
      button("Ingest Fixtures", { className: "btn btn-sm", onClick: () => run("/api/towers/ingest", { method: "POST", body: { source: "all" }, progressLabel: "Ingesting tower fixtures" }, show) }),
      button("Attribution", { className: "btn btn-sm", onClick: () => run("/api/v1/attribution", {}, show) })
    ),
    listWrap
  );
}

function buildStageCard(store, ctx, show) {
  const scanDrives = async () => {
    const res = await apiRequest(store, "/api/system/drives");
    if (res.ok) show(res.data); else ctx.notify(res.error);
  };
  const estimate = async () => {
    const res = await apiRequest(store, "/api/stage/field-kit", { method: "POST", body: { state: "VT", dry_run: true }, progressLabel: "Estimating offline kit" });
    if (res.ok) show(res.data); else ctx.notify(res.error);
  };
  return el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "Offline Field-Kit Staging" }),
    el("div", { className: "btn-row" }, button("Scan USB Drives", { className: "btn btn-sm", onClick: scanDrives }), button("Estimate Kit Size", { className: "btn btn-primary btn-sm", onClick: estimate })),
    kvRow("Loaded Towers", String(store.getState().towers.length))
  );
}

function renderPacksTab(store, ctx) {
  const out = el("pre", { className: "code-block", text: "Load packs, towers, drives, or import CSV." });
  const show = (val) => { out.textContent = JSON.stringify(val, null, 2); };
  const csvBox = el("textarea", { className: "input-textarea", placeholder: "Paste candidate sites CSV to import..." });
  const importCsv = async () => {
    const res = await apiRequest(store, "/api/v1/import/sites.csv", { method: "POST", headers: { "Content-Type": "text/csv" }, rawBody: csvBox.value });
    if (res.ok) show(res.data); else ctx.notify(res.error);
  };
  const importCard = el("div", { className: "section-card" }, el("h3", { className: "section-title", text: "Bulk CSV Import" }), csvBox, button("Import Sites CSV", { className: "btn btn-sm", onClick: importCsv }));
  return el("div", { className: "list-stack", style: { gap: "10px" } }, buildPacksCard(store, ctx, show), buildStageCard(store, ctx, show), importCard, out);
}
