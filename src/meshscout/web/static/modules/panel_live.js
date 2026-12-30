/**
 * Mode 3: Live Mesh panel (Workflows 5 & 6).
 * Workflow 5: Telemetry nodes & packet ingest (Meshtastic / MeshCore).
 * Workflow 6: Wardrive clutter calibration & MQTT gap analysis.
 */
import { apiRequest, buildQuery } from "./api.js";
import { badge, button, el, emptyState, fieldRow, kvRow, selectControl } from "./dom.js";

export function buildLivePanel(store, ctx) {
  const tab = store.getState().subTab.live || "telemetry";
  return tab === "calibration" ? renderCalibrationTab(store, ctx) : renderTelemetryTab(store, ctx);
}

function renderTelemetryTab(store, ctx) {
  const s = store.getState();
  let protocol = "all";
  let ingestProto = "meshtastic";
  const rawInput = el("textarea", { className: "input-textarea", placeholder: "Paste Meshtastic MQTT JSON or MeshCore announces..." });

  const loadCard = el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "Live Telemetry Nodes" }),
    fieldRow("Protocol Filter", selectControl(["all", "meshtastic", "meshcore"], protocol, { onChange: (v) => { protocol = v; } })),
    button("Load Nodes on Map", {
      className: "btn btn-primary btn-sm",
      onClick: async () => {
        const params = protocol === "all" ? {} : { protocol };
        const res = await apiRequest(store, `/api/telemetry/nodes${buildQuery(params)}`, { progressLabel: "Loading telemetry nodes" });
        if (res.ok) {
          store.setState((st) => ({ telemetryNodes: res.data.nodes || [], layers: { ...st.layers, telemetry: true } }), "telemetry");
          ctx.mapEngine.scheduleRender();
        } else {
          ctx.notify(res.error);
        }
      },
    })
  );

  const ingestCard = el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "Ingest Packet Stream" }),
    fieldRow("Protocol", selectControl(["meshtastic", "meshcore"], ingestProto, { onChange: (v) => { ingestProto = v; } })),
    rawInput,
    button("Ingest (Privacy Fuzzed)", {
      className: "btn btn-sm",
      onClick: async () => {
        const res = await apiRequest(store, "/api/telemetry/ingest", { method: "POST", body: { raw_data: rawInput.value, protocol: ingestProto, apply_fuzz: true }, progressLabel: "Ingesting packets" });
        if (res.ok) ctx.notify(`Ingested ${res.data.ingested_count} telemetry node(s).`);
        else ctx.notify(res.error);
      },
    })
  );

  const list = el("div", { className: "list-stack" });
  if (!s.telemetryNodes.length) {
    list.appendChild(emptyState("No telemetry nodes loaded", "Click Load Nodes on Map to inspect cached peers."));
  } else {
    for (const node of s.telemetryNodes.slice(0, 12)) {
      list.appendChild(
        el(
          "div",
          { className: "site-card" },
          el("div", { className: "site-card-head" }, el("span", { className: "site-card-title", text: node.long_name || node.short_name || node.node_id }), badge(node.protocol, "neutral")),
          el("div", { className: "site-card-meta mono", text: `${node.node_id} | SNR ${node.snr_db ?? "--"} dB | RSSI ${node.rssi_dbm ?? "--"} dBm` })
        )
      );
    }
  }

  return el("div", { className: "list-stack", style: { gap: "10px" } }, loadCard, ingestCard, el("div", { className: "section-card" }, el("h3", { className: "section-title", text: `Heard Nodes (${s.telemetryNodes.length})` }), list));
}

function renderCalibrationTab(store, ctx) {
  const s = store.getState();
  const siteIds = s.sites.map((x) => x.site_id);
  let txSite = siteIds[0] || "VT-MANS-01";
  const logArea = el("textarea", { className: "input-textarea", placeholder: "Load sample or paste wardrive JSON log..." });
  const calOut = el("pre", { className: "code-block", text: "No calibration run yet." });

  const calCard = el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "Wardrive Clutter Calibration" }),
    fieldRow("Transmitter Site", selectControl(siteIds.length ? siteIds : ["VT-MANS-01"], txSite, { onChange: (v) => { txSite = v; } })),
    logArea,
    el(
      "div",
      { className: "btn-row" },
      button("Load Sample Log", {
        className: "btn btn-sm",
        onClick: async () => {
          const res = await apiRequest(store, "/api/telemetry/sample");
          if (res.ok) logArea.value = res.data.sample || "[]";
          else ctx.notify(res.error);
        },
      }),
      button("Calibrate Clutter", {
        className: "btn btn-primary btn-sm",
        onClick: async () => {
          const res = await apiRequest(store, "/api/telemetry/calibrate", { method: "POST", body: { raw_log: logArea.value, transmitter_site_id: txSite }, progressLabel: "Calibrating clutter loss" });
          if (res.ok) calOut.textContent = JSON.stringify(res.data.calibration, null, 2);
          else ctx.notify(res.error);
        },
      })
    ),
    calOut
  );

  const gapCard = el(
    "div",
    { className: "section-card" },
    el("h3", { className: "section-title", text: "MQTT Coverage Gap Analysis" }),
    button("Analyze Unobserved Towns", {
      className: "btn btn-primary btn-sm",
      onClick: async () => {
        const res = await apiRequest(store, "/api/mqtt/gap-analysis", { method: "POST", body: { use_fixture: true, coverage_radius_km: 8 }, progressLabel: "Analyzing MQTT gaps" });
        if (res.ok) {
          store.setState((st) => ({ gapsReport: res.data.report, layers: { ...st.layers, gaps: true } }), "gaps");
          ctx.mapEngine.scheduleRender();
        } else {
          ctx.notify(res.error);
        }
      },
    }),
    s.gapsReport
      ? kvRow("Unobserved Towns", String((s.gapsReport.unobserved_towns || []).length))
      : emptyState("No gap report yet", "Run analysis to highlight coverage gaps on map.")
  );

  return el("div", { className: "list-stack", style: { gap: "10px" } }, calCard, gapCard);
}
