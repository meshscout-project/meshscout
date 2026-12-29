/**
 * MeshScout Modal, Popup, Provisioning, Sidebar Tab, and Tutorial Renderers.
 * Zero-build Browser (globalThis.MeshScoutModules.modalsTabs) + Node CommonJS.
 */

(function () {
  "use strict";

  function resolveSiteArchetypeBadge(site) {
    const elev = Number(site.elevation_m || 0);
    const mast = Number(site.mast_height_m || 10);
    const stype = (site.site_type || "").toLowerCase();
    const isMegaSummit = stype === "mountain_peak" || elev >= 750 || (elev >= 500 && mast >= 30);
    if (isMegaSummit) {
      return {
        isMegaSummit: true,
        badge: `<span class="badge-endpoint" style="color:#ffb74d;font-weight:800;background:rgba(255,183,77,0.1);padding:1px 4px;border:1px solid #ffb74d;" title="Tier 1 Alpine Mega-Summit: Split-Horizon Dual-Radio Bridge Required">[ARCHETYPE: ALPINE SUMMIT]</span>`,
      };
    }
    const isCivicInfill = stype === "water_tower" || stype === "communications_tower" || stype === "silo" || mast >= 15;
    if (isCivicInfill) {
      return {
        isMegaSummit: false,
        badge: `<span class="badge-endpoint" style="color:#26c6da;font-weight:800;background:rgba(38,198,218,0.1);padding:1px 4px;border:1px solid #26c6da;" title="Tier 2 Civic Infill: Local Sector / Downtilted Ingress">[ARCHETYPE: CIVIC INFILL]</span>`,
      };
    }
    return {
      isMegaSummit: false,
      badge: `<span class="badge-endpoint" style="color:#b0bec5;font-weight:700;background:rgba(176,190,197,0.1);padding:1px 4px;border:1px solid #b0bec5;">[ARCHETYPE: BASE/CLIENT]</span>`,
    };
  }

  function buildSitePopupCardHtml(site, flags, escapeFn) {
    if (!site) {
      return "";
    }
    const arch = resolveSiteArchetypeBadge(site);
    const statusUpper = (site.status || "candidate").toUpperCase();
    const sid = escapeFn(site.site_id);
    const countyStr = site.county ? ` | County: ${escapeFn(site.county)}` : "";
    const summitAlert = arch.isMegaSummit
      ? `<div style="margin-top:4px;padding:3px 6px;background:rgba(255,183,77,0.15);border:1px solid #ffb74d;font-size:10px;font-family:var(--font-mono);color:#ffb74d;">Split-Horizon Dual-Radio Bridge Required (Never single-radio co-channel)</div>`
      : "";
    const notesBlock = site.notes ? `<div class="tower-popup-notes">${escapeFn(site.notes)}</div>` : "";
    return (
      `<div class="tower-popup-card site-popup-card"><div class="tower-popup-header">` +
      `<h4 class="tower-popup-title">${escapeFn(site.name || site.site_id)}</h4><div class="tower-popup-badges">` +
      `<span class="tower-type-pill" style="color:var(--accent-cyan);">${escapeFn(site.site_type || "Site")}</span>` +
      `<span class="tower-tier-badge badge-friction-tier-1">[${escapeFn(statusUpper)}]</span>${arch.badge}` +
      `${flags.isNodeA ? '<span class="badge-endpoint" style="color:#25d085;font-weight:800;">[NODE A]</span>' : ""}` +
      `${flags.isNodeB ? '<span class="badge-endpoint" style="color:#00e5ff;font-weight:800;">[NODE B]</span>' : ""}` +
      `${flags.inChain ? '<span class="badge-endpoint" style="color:#a78bfa;font-weight:800;">[IN CHAIN]</span>' : ""}</div></div>` +
      `<div class="tower-popup-meta">ID: <code>${sid}</code> | Elev: <strong>${Math.round(site.elevation_m || 0)}m ASL</strong> | Mast: <strong>${Math.round(site.mast_height_m || 10)}m AGL</strong>` +
      `<br>Coords: <code>${Number(site.lat || 0).toFixed(4)}°N, ${Number(site.lon || 0).toFixed(4)}°W</code>${countyStr}</div>` +
      `${summitAlert}${notesBlock}<div class="tower-popup-actions">` +
      `<button type="button" class="brutal-btn btn-xs whatif-toggle-btn ${flags.inWhatIf ? "active" : ""}" data-site-id="${sid}">${flags.inWhatIf ? "[In What-If]" : "[+ What-If]"}</button>` +
      `<button type="button" class="brutal-btn btn-xs tower-add-chain-btn" data-site-id="${sid}" title="Add site to multi-hop backhaul corridor">[+ Chain]</button>` +
      `<button type="button" class="brutal-btn btn-xs tower-pick-node-a-btn" data-site-id="${sid}">[Node A]</button>` +
      `<button type="button" class="brutal-btn btn-xs tower-pick-node-b-btn" data-site-id="${sid}">[Node B]</button>` +
      `<button type="button" class="brutal-btn btn-xs tower-landowner-brief-btn" data-site-id="${sid}">[Landowner Brief]</button>` +
      `<button type="button" class="brutal-btn btn-xs tower-solar-sizing-btn" data-site-id="${sid}">[Solar Sizing]</button></div></div>`
    );
  }

  function buildCivicTowerPopupCardHtml(tower, cfg, tier, inWhatIf, escapeFn) {
    const tierBadge = tier === 1
      ? `<span class="tower-tier-badge badge-friction-tier-1">[TIER 1: CIVIC / PUBLIC SAFETY]</span>`
      : (tier === 2
        ? `<span class="tower-tier-badge badge-friction-tier-2">[TIER 2: AGRICULTURAL / CO-OP]</span>`
        : `<span class="tower-tier-badge badge-friction-tier-3">[TIER 3: COMMERCIAL LEASE]</span>`);
    const loc = tower.location || {};
    const lat = loc.lat != null ? loc.lat : (tower.lat || 0);
    const lon = loc.lon != null ? loc.lon : (tower.lon || 0);
    const elev = loc.elevation_m != null ? loc.elevation_m : (tower.elevation_m || 0);
    const mast = tower.mast_height_m != null ? tower.mast_height_m : 10.0;
    const tid = escapeFn(tower.site_id);
    const hasHttpUrl = tower.source_url && /^https?:\/\//i.test(tower.source_url);
    const urlHtml = hasHttpUrl
      ? `<div class="tower-popup-url"><a href="${escapeFn(tower.source_url)}" target="_blank" rel="noopener noreferrer">Source Link</a></div>`
      : "";
    return (
      `<div class="tower-popup-card"><div class="tower-popup-header">` +
      `<h4 class="tower-popup-title">${escapeFn(tower.name)}</h4><div class="tower-popup-badges">` +
      `<span class="tower-type-pill" style="color:${cfg.color};">${escapeFn(cfg.label)} ${escapeFn(cfg.name)}</span>${tierBadge}</div></div>` +
      `<div class="tower-popup-meta">Ground Elev: <strong>${Math.round(elev)}m ASL</strong> | Mast: <strong>${Math.round(mast)}m AGL</strong>` +
      `<br>Coords: <code>${Number(lat).toFixed(4)}°N, ${Number(lon).toFixed(4)}°W</code></div>` +
      `${tower.notes ? `<div class="tower-popup-notes">${escapeFn(tower.notes)}</div>` : ""}${urlHtml}` +
      `<div class="tower-popup-actions">` +
      `<button type="button" class="brutal-btn btn-xs whatif-toggle-btn ${inWhatIf ? "active" : ""}" data-site-id="${tid}">${inWhatIf ? "[In What-If]" : "[+ What-If]"}</button>` +
      `<button type="button" class="brutal-btn btn-xs tower-add-chain-btn" data-tower-id="${tid}" title="Add site to multi-hop backhaul corridor">[+ Chain]</button>` +
      `<button type="button" class="brutal-btn btn-xs tower-pick-node-a-btn" data-tower-id="${tid}">[Node A]</button>` +
      `<button type="button" class="brutal-btn btn-xs tower-pick-node-b-btn" data-tower-id="${tid}">[Node B]</button>` +
      `<button type="button" class="brutal-btn btn-xs tower-landowner-brief-btn" data-tower-id="${tid}">[Landowner Brief]</button>` +
      `<button type="button" class="brutal-btn btn-xs tower-solar-sizing-btn" data-tower-id="${tid}">[Solar Sizing]</button>` +
      `<button type="button" class="brutal-btn btn-xs btn-primary add-tower-candidate-btn" data-tower-id="${tid}">[+ Add as Mesh Candidate]</button>` +
      `</div></div>`
    );
  }

  function buildTelemetryPopupActionsHtml(nid) {
    return (
      `<div class="telemetry-popup-actions">` +
      `<button type="button" class="brutal-btn btn-xs telemetry-add-chain-btn" data-node-id="${nid}" title="Add node to multi-hop backhaul corridor">[+ Chain]</button>` +
      `<button type="button" class="brutal-btn btn-xs tower-pick-node-a-btn" data-node-id="${nid}">[Node A]</button>` +
      `<button type="button" class="brutal-btn btn-xs tower-pick-node-b-btn" data-node-id="${nid}">[Node B]</button>` +
      `<button type="button" class="brutal-btn btn-xs btn-primary add-telemetry-candidate-btn" data-node-id="${nid}">[+ Add as Mesh Candidate]</button>` +
      `</div>`
    );
  }

  function resolveMeshCoreInterface(node) {
    const hw = node.hardware_model || "";
    const hwIface = hw.includes("Reticulum / ") ? hw.replace("Reticulum / ", "") : hw;
    return node.interface || hwIface || "LoRaInterface";
  }

  function buildMeshCorePopupHtml(node, coords, escapeFn) {
    const displayName = node.long_name || node.name || node.short_name || "MeshCore Node";
    const destHash = (node.destination_hash || node.node_id || "").replace(/^mcore:|^rns:/, "").slice(0, 16);
    const iface = resolveMeshCoreInterface(node);
    const hops = node.hops_away != null ? node.hops_away : (node.hops != null ? node.hops : 0);
    const snr = node.snr_db != null ? `${node.snr_db} dB` : "--";
    const rssi = node.rssi_dbm != null ? `${node.rssi_dbm} dBm` : "--";
    const lastHeard = node.last_heard_iso || node.timestamp_iso || "--";
    return (
      `<div class="telemetry-popup-card"><div class="telemetry-popup-header">` +
      `<h4 class="telemetry-popup-title">${escapeFn(displayName)}</h4>` +
      `<div class="telemetry-popup-badges"><span class="telemetry-badge badge-meshcore">[MCORE] MESHCORE / RETICULUM</span></div></div>` +
      `<div class="telemetry-popup-meta">` +
      `<div><strong>Destination Hash:</strong> <code>${escapeFn(destHash)}</code></div>` +
      `<div><strong>Interface:</strong> ${escapeFn(iface)}</div>` +
      `<div><strong>Hops:</strong> ${hops} | <strong>SNR:</strong> ${snr} | <strong>RSSI:</strong> ${rssi}</div>` +
      `<div><strong>Coords:</strong> <code>${coords.latStr}°N, ${coords.lonStr}°W</code> (${coords.elevM}m ASL)</div>` +
      `<div><strong>Last Heard:</strong> ${escapeFn(lastHeard)}</div></div>` +
      `${buildTelemetryPopupActionsHtml(escapeFn(node.node_id))}</div>`
    );
  }

  function buildTelemetryNodePopupCardHtml(node, escapeFn) {
    const coord = node.coordinate || node;
    const coords = {
      latStr: Number(coord.lat != null ? coord.lat : (node.lat || 0)).toFixed(4),
      lonStr: Number(coord.lon != null ? coord.lon : (node.lon || 0)).toFixed(4),
      elevM: Math.round(coord.elevation_m != null ? coord.elevation_m : (node.elevation_m || 0)),
    };
    if ((node.protocol || "").toLowerCase().includes("meshcore")) {
      return buildMeshCorePopupHtml(node, coords, escapeFn);
    }
    const batt = node.battery_pct != null ? `${node.battery_pct}%` : "--";
    const volt = node.voltage != null ? `${Number(node.voltage).toFixed(2)}V` : "--";
    const snr = node.snr_db != null ? `${node.snr_db} dB` : "--";
    const hops = node.hops_away != null ? node.hops_away : "--";
    return (
      `<div class="telemetry-popup-card"><div class="telemetry-popup-header">` +
      `<h4 class="telemetry-popup-title">${escapeFn(node.short_name || "--")} &mdash; ${escapeFn(node.long_name || "--")}</h4>` +
      `<div class="telemetry-popup-badges"><span class="telemetry-badge badge-meshtastic">[MSH] MESHTASTIC NODE</span></div></div>` +
      `<div class="telemetry-popup-meta">` +
      `<div><strong>Node ID:</strong> <code>${escapeFn(node.node_id || "--")}</code></div>` +
      `<div><strong>Channel:</strong> ${escapeFn(node.channel || "LongFast")} | <strong>Hops Away:</strong> ${hops}</div>` +
      `<div><strong>Battery:</strong> ${batt} (${volt}) | <strong>SNR:</strong> ${snr}</div>` +
      `<div><strong>Coords:</strong> <code>${coords.latStr}°N, ${coords.lonStr}°W</code> (${coords.elevM}m ASL)</div>` +
      `<div><strong>Last Heard:</strong> ${escapeFn(node.last_heard_iso || "--")}</div></div>` +
      `${buildTelemetryPopupActionsHtml(escapeFn(node.node_id))}</div>`
    );
  }

  function renderCorridorTableRowsHtml(hops, bottleneckIdx, ctx) {
    return hops.map((hop) => {
      const isBn = hop.hop_index === bottleneckIdx;
      const bnBadge = isBn ? `<span class="bottleneck-tag">[BOTTLENECK]</span>` : "";
      const losBadge = hop.has_line_of_sight
        ? `<span class="status-pill status-active">[LOS CLEAR]</span>`
        : `<span class="status-pill status-blocked">[OBSTRUCTED]</span>`;
      const reachBadge = hop.reachability_state ? ` ${ctx.renderReachabilityBadgeHtml(hop.reachability_state)}` : "";
      const marginStr = `${hop.link_margin_db >= 0 ? "+" : ""}${hop.link_margin_db.toFixed(1)} dB`;
      const bidirStr = ctx.formatBidirectionalHopMargins(hop);
      const marginCell = bidirStr
        ? `<strong>${ctx.escapeHtml(marginStr)}</strong><div style="font-size:10px;opacity:0.85;">${ctx.escapeHtml(bidirStr)}</div>`
        : `<strong>${ctx.escapeHtml(marginStr)}</strong>`;
      const elevStr = `${hop.elevation_delta_m >= 0 ? "+" : ""}${hop.elevation_delta_m.toFixed(0)} m`;
      return (
        `<tr class="${isBn ? "bottleneck-row" : ""}"><td>#${hop.hop_index + 1} ${bnBadge}</td>` +
        `<td><strong>${ctx.escapeHtml(hop.origin_name || hop.origin_site_id)}</strong></td>` +
        `<td><strong>${ctx.escapeHtml(hop.target_name || hop.target_site_id)}</strong></td>` +
        `<td>${hop.distance_km.toFixed(1)} km</td><td>${elevStr}</td>` +
        `<td>${losBadge}${reachBadge}</td><td>${marginCell}</td>` +
        `<td>${(hop.fresnel_clearance_ratio * 100).toFixed(0)}%</td></tr>`
      );
    }).join("");
  }

  function renderCorridorResultsDom(corridor, ctx) {
    const qsFn = ctx.qs;
    const hopsEl = qsFn("#corridor-hops-count");
    const distEl = qsFn("#corridor-total-dist");
    const losEl = qsFn("#corridor-los-status");
    const bnEl = qsFn("#corridor-bottleneck");
    if (hopsEl) hopsEl.textContent = String(corridor.total_hops);
    if (distEl) distEl.textContent = `${corridor.total_distance_km.toFixed(1)} km`;
    if (losEl) {
      losEl.innerHTML = corridor.all_clear_los
        ? `<span style="color:var(--accent-emerald);">[ALL CLEAR LOS]</span>`
        : `<span style="color:var(--accent-red, #ef4444);">[OBSTRUCTED]</span>`;
    }
    if (bnEl) {
      if (corridor.bottleneck_hop_index != null) {
        const hops = Array.isArray(corridor.hops) ? corridor.hops : [];
        const bnHop = hops.find((h) => h.hop_index === corridor.bottleneck_hop_index);
        const mStr = `${corridor.worst_link_margin_db >= 0 ? "+" : ""}${corridor.worst_link_margin_db.toFixed(1)} dB`;
        const badge = bnHop && bnHop.reachability_state ? ` ${ctx.renderReachabilityBadgeHtml(bnHop.reachability_state)}` : "";
        bnEl.innerHTML = `${ctx.escapeHtml(`Hop #${corridor.bottleneck_hop_index + 1} (${mStr})`)}${badge}`;
      } else {
        bnEl.textContent = "--";
      }
    }
    const tbody = qsFn("#corridor-hops-tbody");
    if (tbody && Array.isArray(corridor.hops)) {
      tbody.innerHTML = renderCorridorTableRowsHtml(corridor.hops, corridor.bottleneck_hop_index, ctx);
    }
    const card = qsFn("#corridor-results-card");
    if (card) card.classList.remove("hidden");
  }

  function clearSelectedSiteBarDom(qsFn) {
    const idEl = qsFn("#sel-site-id");
    const nameEl = qsFn("#sel-site-name");
    const metaEl = qsFn("#sel-site-meta");
    const targetLabel = qsFn("#solar-target-label");
    const selWhatIfBtn = qsFn("#sel-whatif-btn");
    const selLandownerBtn = qsFn("#sel-landowner-brief-btn");
    const selSolarBtn = qsFn("#sel-solar-sizing-btn");
    if (idEl) idEl.textContent = "--";
    if (nameEl) nameEl.textContent = "NO SITE SELECTED — Click any site or tower on map to inspect RF link profile";
    if (metaEl) metaEl.textContent = "--";
    if (targetLabel) targetLabel.textContent = "Target: None";
    if (selWhatIfBtn) {
      selWhatIfBtn.removeAttribute("data-site-id");
      selWhatIfBtn.classList.remove("active");
      selWhatIfBtn.textContent = "[+ What-If]";
    }
    if (selLandownerBtn) selLandownerBtn.removeAttribute("data-site-id");
    if (selSolarBtn) selSolarBtn.removeAttribute("data-site-id");
  }

  function renderSelectedSiteBarDom(site, whatIfSiteIds, escapeFn, qsFn) {
    if (!site) {
      clearSelectedSiteBarDom(qsFn);
      return;
    }
    const idEl = qsFn("#sel-site-id");
    const nameEl = qsFn("#sel-site-name");
    const metaEl = qsFn("#sel-site-meta");
    const targetLabel = qsFn("#solar-target-label");
    const selWhatIfBtn = qsFn("#sel-whatif-btn");
    const selLandownerBtn = qsFn("#sel-landowner-brief-btn");
    const selSolarBtn = qsFn("#sel-solar-sizing-btn");
    const fccLink = site.site_id.startsWith("ASR_")
      ? ` <a href="https://wireless2.fcc.gov/UlsApp/AsrSearch/asrRegistration.jsp?regKey=${escapeFn(site.site_id.replace(/^ASR_/, ""))}" target="_blank" rel="noopener" style="font-size:10px;color:var(--accent-cyan);margin-left:6px;" title="Verify live registration filing on FCC ASR Database">[FCC ASR]</a>`
      : "";
    if (idEl) idEl.innerHTML = `${escapeFn(site.site_id)}${fccLink}`;
    if (nameEl) nameEl.textContent = site.name;
    if (metaEl) metaEl.textContent = `${site.site_type} | ${site.elevation_m}m ASL + ${site.mast_height_m}m AGL | Score: ${Number(site.composite_score).toFixed(1)} | Status: ${site.status.toUpperCase()}`;
    if (targetLabel) targetLabel.textContent = `Target: ${site.site_id} (${site.name})`;
    if (selWhatIfBtn) {
      const inWhatIf = whatIfSiteIds.includes(site.site_id);
      selWhatIfBtn.setAttribute("data-site-id", site.site_id);
      selWhatIfBtn.classList.toggle("active", inWhatIf);
      selWhatIfBtn.textContent = inWhatIf ? "[In What-If]" : "[+ What-If]";
    }
    if (selLandownerBtn) selLandownerBtn.setAttribute("data-site-id", site.site_id);
    if (selSolarBtn) selSolarBtn.setAttribute("data-site-id", site.site_id);
  }

  function renderHomeReachCompassDom(rep, ctx) {
    ctx.qs("#kpi-active-reach").textContent = String(rep.reachable_active_count);
    ctx.qs("#kpi-candidate-reach").textContent = String(rep.reachable_candidate_count);
    const top = rep.ranked_towers && rep.ranked_towers.length ? rep.ranked_towers[0] : null;
    if (!top || rep.best_azimuth_deg == null) {
      ctx.qs("#compass-headline").textContent = "NO CLEAR LINE-OF-SIGHT TOWER IN RANGE";
      ctx.qs("#compass-subline").textContent = "Increase Home Antenna Height AGL or switch to MeshCore Narrow.";
      return;
    }
    ctx.qs("#compass-headline").textContent = `POINT ANTENNA: ${rep.best_azimuth_deg.toFixed(0)}° ${rep.best_cardinal_direction} → ${top.name}`;
    const topReach = ctx.getReachabilityMeta(top.reachability_state);
    const hasDir = top.downlink_margin_db != null || top.uplink_margin_db != null;
    const marginSummary = hasDir
      ? `DL ${ctx.formatSignedDb(top.downlink_margin_db)} / UL ${ctx.formatSignedDb(top.uplink_margin_db)}`
      : `Margin: ${ctx.formatSignedDb(top.link_margin_db)}`;
    ctx.qs("#compass-subline").textContent = `Dist: ${ctx.formatDist(top.distance_km)} | ${marginSummary}${topReach ? " | " + topReach.label : ""} | RX: ${top.rx_power_dbm.toFixed(1)} dBm`;
    const needle = ctx.qs("#compass-needle-group");
    if (needle) {
      needle.setAttribute("transform", `rotate(${rep.best_azimuth_deg} 40 40)`);
    }
  }

  function buildHomeReachRowHtml(t, ctx) {
    const isSel = t.site_id === ctx.selectedSiteId;
    const inWhatIf = ctx.whatIfSiteIds.includes(t.site_id);
    const marginClass = t.link_margin_db >= 10
      ? "color:oklch(0.76 0.17 155)"
      : (t.link_margin_db >= 0 ? "color:oklch(0.80 0.16 80)" : "color:oklch(0.68 0.19 25)");
    const reachBadge = ctx.renderReachabilityBadgeHtml(t.reachability_state);
    const hasDir = t.downlink_margin_db != null || t.uplink_margin_db != null;
    const dirHtml = hasDir
      ? `<div class="dir-margin-pair"><span title="Downlink (Tower -> Client)">DL ${ctx.formatSignedDb(t.downlink_margin_db)}</span><span class="dir-sep">/</span><span title="Uplink (Client -> Tower)">UL ${ctx.formatSignedDb(t.uplink_margin_db)}</span></div>`
      : "";
    const sid = ctx.escapeHtml(t.site_id);
    return (
      `<tr class="${isSel ? "selected-row" : ""}" data-site-id="${sid}"><td>#${t.recommended_rank}</td>` +
      `<td><strong>${ctx.escapeHtml(t.name)}</strong><br/><span class="status-pill status-${ctx.escapeHtml(t.status)}">${ctx.escapeHtml(t.status)}</span>` +
      `${reachBadge}<small style="color:var(--text-muted)">${sid}</small></td>` +
      `<td>${t.azimuth_deg.toFixed(0)}° ${ctx.escapeHtml(t.cardinal_direction)}</td><td>${ctx.formatDist(t.distance_km)}</td>` +
      `<td style="${marginClass};font-weight:700;">${ctx.formatSignedDb(t.link_margin_db)}${dirHtml}</td>` +
      `<td><div class="table-actions-cell">` +
      `<button type="button" class="brutal-btn btn-xs whatif-toggle-btn ${inWhatIf ? "active" : ""}" data-site-id="${sid}">${inWhatIf ? "[In What-If]" : "[+ What-If]"}</button>` +
      `<button type="button" class="brutal-btn btn-xs inspect-link-btn" data-site-id="${sid}">Inspect Link</button>` +
      `<button type="button" class="brutal-btn btn-xs btn-accent pitch-sheet-btn" data-site-id="${sid}">Pitch Sheet</button>` +
      `<button type="button" class="brutal-btn btn-xs survey-dossier-btn" data-site-id="${sid}" title="1-Page Technical RF Link Survey">Survey</button>` +
      `</div></td></tr>`
    );
  }

  function renderHomeReachTabDom(rep, ctx) {
    if (!rep) {
      return;
    }
    renderHomeReachCompassDom(rep, ctx);
    const tbody = ctx.qs("#home-reach-tbody");
    if (!tbody) {
      return;
    }
    tbody.innerHTML = (rep.ranked_towers || []).map((t) => buildHomeReachRowHtml(t, ctx)).join("");
    tbody.querySelectorAll(".inspect-link-btn").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        ctx.onSiteClick(btn.getAttribute("data-site-id"));
      });
    });
    tbody.querySelectorAll(".pitch-sheet-btn").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        ctx.onOpenPitchSheet(btn.getAttribute("data-site-id"));
      });
    });
    tbody.querySelectorAll(".survey-dossier-btn").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        ctx.onOpenLinkSurvey("HOME", btn.getAttribute("data-site-id"));
      });
    });
    tbody.querySelectorAll("tr[data-site-id]").forEach((row) => {
      row.addEventListener("click", () => ctx.onSiteClick(row.getAttribute("data-site-id")));
    });
  }

  function renderOptimizerTabDom(opt, regionLabel, ctx) {
    const banner = ctx.qs("#optimizer-summary-banner");
    const tbody = ctx.qs("#optimizer-tbody");
    if (!opt || !tbody) {
      return;
    }
    const covPct = (opt.achieved_weighted_coverage_fraction * 100).toFixed(1);
    const targetPct = (opt.target_coverage_threshold * 100).toFixed(0);
    const badge = ctx.qs("#opt-basin-badge");
    if (badge) badge.textContent = `BASIN: ${regionLabel}`;
    if (banner) {
      banner.textContent = `[${regionLabel}] Achieved ${covPct}% Basin Coverage (Target: ${targetPct}%) across ${opt.selected_repeaters.length} repeater(s) | Active On-Air: ${opt.active_on_air_count}`;
    }
    tbody.innerHTML = (opt.selected_repeaters || []).map((step) => {
      const cumPct = (step.cumulative_weighted_coverage_fraction * 100).toFixed(1);
      const sid = ctx.escapeHtml(step.site_id);
      const inWhatIf = ctx.whatIfSiteIds.includes(step.site_id);
      return (
        `<tr data-site-id="${sid}"><td><strong>#${step.step}</strong></td>` +
        `<td><strong>${ctx.escapeHtml(step.name)}</strong><br/><small style="color:var(--text-muted)">${sid} (${Math.round(step.elevation_m)}m)</small></td>` +
        `<td><span class="status-pill status-${ctx.escapeHtml(step.status)}">${ctx.escapeHtml(step.status)}</span></td>` +
        `<td><strong>${cumPct}%</strong> (+${step.newly_covered_targets} pts)</td>` +
        `<td>${Number(step.viability_score).toFixed(1)} / ${ctx.escapeHtml(step.desense_risk)}</td>` +
        `<td><div class="table-actions-cell">` +
        `<button type="button" class="brutal-btn btn-xs whatif-toggle-btn ${inWhatIf ? "active" : ""}" data-site-id="${sid}">${inWhatIf ? "[In What-If]" : "[+ What-If]"}</button>` +
        `<button type="button" class="brutal-btn btn-xs btn-accent opt-pitch-btn" data-site-id="${sid}">Pitch</button>` +
        `</div></td></tr>`
      );
    }).join("");
    tbody.querySelectorAll("tr[data-site-id]").forEach((row) => {
      row.addEventListener("click", () => ctx.onSiteClick(row.getAttribute("data-site-id")));
    });
    tbody.querySelectorAll(".opt-pitch-btn").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        ctx.onOpenPitchSheet(btn.getAttribute("data-site-id"));
      });
    });
  }

  function buildRegistryCardHtml(s, ctx) {
    const sid = ctx.escapeHtml(s.site_id);
    const inWhatIf = ctx.whatIfSiteIds.includes(s.site_id);
    const fccLink = s.site_id.startsWith("ASR_")
      ? `<a href="https://wireless2.fcc.gov/UlsApp/AsrSearch/asrRegistration.jsp?regKey=${ctx.escapeHtml(s.site_id.replace(/^ASR_/, ""))}" target="_blank" rel="noopener" style="font-size:10px;color:var(--accent-cyan);margin-left:6px;" title="Verify live registration filing on FCC ASR Database">[FCC ASR]</a>`
      : "";
    const srcLink = s.source_url && /^https?:\/\//i.test(s.source_url)
      ? `<a href="${ctx.escapeHtml(s.source_url)}" target="_blank" rel="noopener noreferrer" style="font-size:10px;color:var(--accent-cyan);margin-left:6px;" title="Source link">[Source]</a>`
      : "";
    const statusText = s.status === "dismantled" ? ctx.dismantledLabel : ctx.escapeHtml(s.status);
    const statuses = ["candidate", "testing", "active_on_air", "blocked", "dismantled"];
    const opts = statuses.map((st) => `<option value="${st}" ${s.status === st ? "selected" : ""}>${st}</option>`).join("");
    const score = Number(s.composite_score != null ? s.composite_score : 50).toFixed(1);
    return (
      `<div class="registry-card" data-site-id="${sid}"><div class="registry-card-top"><div>` +
      `<span class="site-tag">${sid}</span> <strong>${ctx.escapeHtml(s.name)}</strong>${fccLink}${srcLink}</div>` +
      `<span class="status-pill status-${ctx.escapeHtml(s.status)}">${statusText}</span></div>` +
      `<div style="font-size:10px;color:var(--text-muted);">Type: ${ctx.escapeHtml(s.site_type)} | Elev: ${s.elevation_m}m ASL | Score: ${score} | Desense: ${ctx.escapeHtml(s.desense_risk || "NONE").toUpperCase()}${s.requires_cavity_filter ? " | <strong>[CAVITY FILTER REQ]</strong>" : ""}</div>` +
      `<div class="registry-card-controls"><select class="brutal-select reg-status-select" data-site-id="${sid}">${opts}</select>` +
      `<input type="text" class="brutal-input reg-notes-input" data-site-id="${sid}" value="${ctx.escapeHtml(s.notes || "")}" placeholder="Operator field notes..." />` +
      `<div class="table-actions-cell">` +
      `<button type="button" class="brutal-btn btn-xs whatif-toggle-btn ${inWhatIf ? "active" : ""}" data-site-id="${sid}">${inWhatIf ? "[In What-If]" : "[+ What-If]"}</button>` +
      `<button type="button" class="brutal-btn btn-xs ${ctx.chainBtnClass}" data-site-id="${sid}" title="Add to Multi-Hop Corridor">[+ Chain]</button>` +
      `<button type="button" class="brutal-btn btn-xs btn-primary reg-save-btn" data-site-id="${sid}">Save</button>` +
      `</div></div></div>`
    );
  }

  function renderSolarChemistryCardHtml(spec, labels, escapeFn) {
    const rep = spec.report;
    const verdict = rep && rep.survived_winter_streak
      ? `<span style="color:var(--accent-emerald);font-weight:bold;">[PASS: WINTER SURVIVAL VERDICT - AUTONOMOUS]</span>`
      : `<span style="color:var(--accent-danger);font-weight:bold;">[FAIL: BROWNOUT RISK IN WINTER FREEZE]</span>`;
    const panelVal = rep ? `${Math.round(rep.recommended_panel_watts)} W` : "--";
    const battVal = rep ? `${Math.round(rep.recommended_battery_wh)} Wh` : "--";
    const socVal = rep ? `${Number(rep.min_state_of_charge_pct).toFixed(1)}%` : "--";
    const brownVal = rep ? `${Number(rep.brownout_hours).toFixed(0)} hrs` : "--";
    const streakVal = rep ? `${rep.max_cloudy_streak_days_tolerated} days` : "--";
    return (
      `<div class="solar-chem-card"><div style="display:flex; justify-content:space-between; align-items:center;">` +
      `<span class="${escapeFn(spec.badgeClass)}">${escapeFn(spec.title)}</span>` +
      `<span style="font-size:10px; color:var(--text-muted); font-family:var(--font-mono);">${escapeFn(spec.nominalVoltage)}</span></div>` +
      `<div style="border-left: 2px solid ${spec.accentVar}; padding-left: 8px; margin: 4px 0;">` +
      `<div style="font-size: 10px; color: var(--text-muted); text-transform: uppercase;">${escapeFn(labels.lockoutHeading)}</div>` +
      `<div style="font-weight: 700; color: ${spec.accentVar}; font-family: var(--font-mono); font-size: 12px;">${escapeFn(spec.lockoutThreshold)}</div>` +
      `<div style="font-size: 10px; color: var(--text-secondary); margin-top: 2px;">${escapeFn(spec.lockoutDetail)}</div></div>` +
      `<div style="border-left: 2px solid var(--border-accent); padding-left: 8px; margin: 4px 0;">` +
      `<div style="font-size: 10px; color: var(--text-muted); text-transform: uppercase;">${escapeFn(labels.verdictHeading)}</div>` +
      `<div style="font-size: 11px; font-family: var(--font-mono);">${verdict}</div></div>` +
      `<div style="background: var(--bg-canvas); border: 1px solid var(--border-subtle); padding: 8px; font-family: var(--font-mono); font-size: 11px;">` +
      `<div style="color: var(--accent-emerald); font-weight: bold; margin-bottom: 6px;">[SIZING RECOMMENDATIONS]</div>` +
      `<div style="display: flex; justify-content: space-between; margin-bottom: 3px;"><span>${escapeFn(labels.panelLabel)}:</span><strong>${panelVal}</strong></div>` +
      `<div style="display: flex; justify-content: space-between; margin-bottom: 3px;"><span>${escapeFn(labels.batteryLabel)}:</span><strong>${battVal}</strong></div>` +
      `<div style="display: flex; justify-content: space-between; margin-bottom: 3px;"><span>Min State of Charge:</span><span>${socVal}</span></div>` +
      `<div style="display: flex; justify-content: space-between; margin-bottom: 3px;"><span>Brownout Hours:</span><span>${brownVal}</span></div>` +
      `<div style="display: flex; justify-content: space-between;"><span>Cloudy Streak Tolerated:</span><span>${streakVal}</span></div>` +
      `</div></div>`
    );
  }

  function renderSolarReportDom(rep, escapeFn, qsFn) {
    if (!rep) {
      return;
    }
    const banner = qsFn("#solar-summary-banner");
    if (banner) {
      banner.className = rep.survived_winter_streak ? "survival-banner survival-banner-survived" : "survival-banner survival-banner-brownout";
      banner.textContent = rep.survived_winter_streak
        ? "SURVIVED WINTER STREAK // 100% Autonomy (0.0 hrs Brownout across 30 days)"
        : `BROWNOUT DETECTED // ${rep.brownout_hours.toFixed(1)} hrs Unpowered During Severe Cold Streak`;
    }
    qsFn("#solar-kpi-min-soc").textContent = `${rep.min_state_of_charge_pct.toFixed(1)} %`;
    qsFn("#solar-kpi-brownout").textContent = `${rep.brownout_hours.toFixed(1)} h`;
    qsFn("#solar-kpi-gen").textContent = `${rep.total_generation_wh.toFixed(1)} Wh`;
    qsFn("#solar-kpi-streak").textContent = `${rep.max_cloudy_streak_days_tolerated} days`;
    qsFn("#solar-rec-panel").textContent = `${rep.recommended_panel_watts} W`;
    qsFn("#solar-rec-battery").textContent = `${rep.recommended_battery_wh} Wh`;
    const tbody = qsFn("#solar-timeline-tbody");
    if (tbody && rep.daily_timeline) {
      tbody.innerHTML = rep.daily_timeline.map((step) => {
        const statusCol = step.brownout_occurred
          ? `<span style="color:var(--accent-danger);font-weight:700;">BROWNOUT</span>`
          : `<span style="color:var(--accent-emerald);">OK</span>`;
        return `<tr><td>D${step.day_index}</td><td>${escapeFn(step.date_label)}</td><td>${step.temp_c.toFixed(0)}&deg;C</td><td>${step.cloud_cover_pct.toFixed(0)}%</td><td>+${step.generation_wh.toFixed(1)} Wh</td><td><strong>${step.state_of_charge_pct.toFixed(0)}%</strong></td><td>${statusCol}</td></tr>`;
      }).join("");
    }
  }

  function renderCalibrationReportDom(calib, formatDistFn, escapeFn, qsFn) {
    if (!calib) {
      return;
    }
    const sign = calib.mean_error_db >= 0 ? "+" : "";
    qsFn("#calibration-summary-banner").textContent = `CALIBRATION COMPLETE // ${calib.matched_packets_count} Packets Matched | Bias: ${sign}${calib.mean_error_db.toFixed(2)} dB | RMSE: ${calib.rmse_db.toFixed(2)} dB`;
    qsFn("#calib-kpi-count").textContent = String(calib.matched_packets_count);
    qsFn("#calib-kpi-bias").textContent = `${sign}${calib.mean_error_db.toFixed(1)} dB`;
    qsFn("#calib-kpi-rmse").textContent = `${calib.rmse_db.toFixed(1)} dB`;
    qsFn("#calib-kpi-canopy").textContent = `+${calib.recommended_canopy_adjustment_db.toFixed(1)} dB`;
    const tbody = qsFn("#calib-matches-tbody");
    if (tbody && calib.matches) {
      tbody.innerHTML = calib.matches.map((m) => {
        const losBadge = m.has_line_of_sight
          ? `<span style="color:var(--accent-emerald);">LOS</span>`
          : `<span style="color:var(--accent-amber);">NLOS</span>`;
        const errCol = m.error_db < 0 ? "color:var(--accent-danger)" : "color:var(--accent-emerald)";
        const errSign = m.error_db >= 0 ? "+" : "";
        return `<tr><td><code>${escapeFn(m.packet.packet_id)}</code></td><td>${formatDistFn(m.distance_km)}</td><td>${losBadge}</td><td>${m.predicted_rx_power_dbm.toFixed(1)} dBm</td><td>${m.measured_rssi_dbm.toFixed(1)} dBm</td><td style="${errCol};font-weight:700;">${errSign}${m.error_db.toFixed(1)} dB</td></tr>`;
      }).join("");
    }
  }

  function stampQrFinderPattern(matrix, r0, c0) {
    for (let r = 0; r < 7; r++) {
      for (let c = 0; c < 7; c++) {
        const border = r === 0 || r === 6 || c === 0 || c === 6;
        const center = r >= 2 && r <= 4 && c >= 2 && c <= 4;
        if (border || center) {
          matrix[r0 + r][c0 + c] = 1;
        }
      }
    }
  }

  function isFinderZoneCell(r, c, size) {
    if (r === 6 || c === 6) {
      return true;
    }
    return (r < 8 && (c < 8 || c >= size - 8)) || (r >= size - 8 && c < 8);
  }

  function generatePlaceholderQrSvg(content) {
    const size = 25;
    const matrix = Array.from({ length: size }, () => Array(size).fill(0));
    stampQrFinderPattern(matrix, 0, 0);
    stampQrFinderPattern(matrix, 0, size - 7);
    stampQrFinderPattern(matrix, size - 7, 0);
    for (let i = 8; i < size - 8; i++) {
      matrix[6][i] = i % 2 === 0 ? 1 : 0;
      matrix[i][6] = i % 2 === 0 ? 1 : 0;
    }
    let hash = 0;
    const text = String(content || "MESHSCOUT");
    for (let i = 0; i < text.length; i++) {
      hash = ((hash << 5) - hash + text.charCodeAt(i)) | 0;
    }
    const rects = [];
    for (let r = 0; r < size; r++) {
      for (let c = 0; c < size; c++) {
        if (!isFinderZoneCell(r, c, size)) {
          hash = (hash * 1103515245 + 12345) & 0x7fffffff;
          matrix[r][c] = (hash % 100) < 48 ? 1 : 0;
        }
        if (matrix[r][c]) {
          rects.push(`<rect x="${c}" y="${r}" width="1" height="1" fill="#000000" />`);
        }
      }
    }
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${size} ${size}" shape-rendering="crispEdges" style="background:#ffffff;padding:4px;"><rect width="${size}" height="${size}" fill="#ffffff"/>${rects.join("")}</svg>`;
  }

  function selectAdvisorBaseProfile(site, isSummit) {
    if (isSummit) {
      return { role: "ROUTER", risk: false, msg: "Dominant topographic summit high site. Broad valley coverage clearance; recommended ROUTER role.", cmd: `meshtastic --set-owner "${site.name}" --set device.role ROUTER --set lora.hop_limit 3`, preset: "MediumFast", coord: true, util: 12.8, nodes: 84, pop: 84000, coll: 0.145, air: 460 };
    }
    const isLowOrHome = site.mast_height_m < 12 || site.site_id === "HOME" || String(site.site_id || "").startsWith("HOME");
    if (isLowOrHome) {
      return { role: "CLIENT", risk: true, msg: "Low elevation or residential node requesting ROUTER role. Demoted to CLIENT to mitigate hidden-node collisions and channel starvation across the valley basin.", cmd: `meshtastic --set-owner "${site.name}" --set device.role CLIENT`, preset: "LongFast", coord: false, util: 26.8, nodes: 142, pop: 142000, coll: 0.415, air: 964 };
    }
    return { role: "CLIENT", risk: false, msg: "Normal operating parameters within safe channel density limits.", cmd: `meshtastic --set-owner "${site.name}" --set device.role CLIENT`, preset: "LongFast", coord: false, util: 8.5, nodes: 36, pop: 36000, coll: 0.078, air: 280 };
  }

  function applyAdvisorProtocolOverrides(base, fam, isSummit, siteName) {
    if (fam === "MeshCore") {
      base.role = isSummit ? "repeater" : "companion";
      base.cmd = `meshcore-cli repeater configure --freq 915.0 --bw 125.0 --sf 10 --name "${siteName}"`;
    } else if (fam === "Reticulum") {
      base.role = isSummit ? "transport" : "endpoint";
      base.cmd = "rnsd --config /etc/reticulum/rns.conf";
    }
  }

  function buildSynthesizedAdvisorModel(site, protoFamily) {
    const fam = protoFamily || "Meshtastic";
    const elev = (site.location && site.location.elevation_m) || site.elevation_m || 0;
    const isSummit = site.site_type === "mountain_peak" || site.site_type === "fire_lookout" || elev >= 500 || site.mast_height_m >= 25;
    const base = selectAdvisorBaseProfile(site, isSummit);
    applyAdvisorProtocolOverrides(base, fam, isSummit, site.name);
    return {
      site_id: site.site_id, site_name: site.name, recommended_role: base.role, protocol_family: fam,
      town_killer_risk: base.risk, risk_message: base.msg, cli_command: base.cmd, coordination_required: base.coord,
      recommended_preset: base.preset, recommended_hop_limit: 3, channel_utilization_pct: base.util,
      aloha_collision_prob: base.coll, exceeds_congestion_threshold: base.util > 25.0,
      expected_nodes: base.nodes, exposed_population: base.pop, total_airtime_sec_hour: base.air,
    };
  }

  function setAdvisorElementText(qsFn, selector, text) {
    const el = qsFn(selector);
    if (el) el.textContent = text;
  }

  function renderAdvisorRiskAlert(rec, qsFn) {
    const alertEl = qsFn("#advisor-town-killer-alert");
    if (alertEl) {
      alertEl.style.display = rec.town_killer_risk ? "flex" : "none";
      setAdvisorElementText(qsFn, "#advisor-risk-message", rec.risk_message || "Town-Killer broadcast hazard detected.");
    }
    const coordTag = qsFn("#advisor-coord-tag");
    if (coordTag) coordTag.style.display = rec.coordination_required ? "inline-block" : "none";
  }

  function renderAdvisorHeaderAndParams(rec, qsFn) {
    setAdvisorElementText(qsFn, "#advisor-role-badge", rec.recommended_role || "CLIENT");
    setAdvisorElementText(qsFn, "#advisor-site-context", `${rec.site_id || ""} (${rec.site_name || ""})`);
    renderAdvisorRiskAlert(rec, qsFn);
    setAdvisorElementText(qsFn, "#advisor-protocol-tag", rec.protocol_family || "Meshtastic");
    setAdvisorElementText(qsFn, "#advisor-preset-tag", `Preset: ${rec.recommended_preset || "LongFast"}`);
    setAdvisorElementText(qsFn, "#advisor-hop-tag", `Hop Ceiling: ${rec.recommended_hop_limit || 3}`);
    setAdvisorElementText(qsFn, "#advisor-cli-command", rec.cli_command || `meshtastic --set device.role ${rec.recommended_role || "CLIENT"}`);
  }

  function renderAdvisorUtilizationDom(data, util, qsFn) {
    const utilPct = util.channel_utilization_pct != null ? util.channel_utilization_pct : 0.0;
    const pctReadout = qsFn("#utilization-pct-readout");
    if (pctReadout) pctReadout.textContent = `${utilPct.toFixed(1)}%`;
    const barFill = qsFn("#utilization-bar-fill");
    if (barFill) {
      barFill.style.width = `${Math.min(100, Math.max(0, utilPct))}%`;
      barFill.classList.remove("util-warning", "util-danger");
      if (utilPct > 25.0) barFill.classList.add("util-danger");
      else if (utilPct >= 15.0) barFill.classList.add("util-warning");
    }
    const popVal = data.exposed_population != null ? data.exposed_population : (util.exposed_population || 0);
    const kpiPop = qsFn("#advisor-kpi-population");
    if (kpiPop) kpiPop.textContent = popVal.toLocaleString();
    const kpiNodes = qsFn("#advisor-kpi-nodes");
    if (kpiNodes) kpiNodes.textContent = (util.expected_nodes || 0).toLocaleString();
    const kpiCollision = qsFn("#advisor-kpi-collision");
    if (kpiCollision) kpiCollision.textContent = `${((util.aloha_collision_prob || 0) * 100).toFixed(1)}%`;
    const kpiAirtime = qsFn("#advisor-kpi-airtime");
    if (kpiAirtime) kpiAirtime.textContent = `${Math.round(util.total_airtime_sec_hour || 0)} s`;
  }

  function renderAdvisorTabDom(data, qsFn) {
    if (!data) {
      return;
    }
    renderAdvisorHeaderAndParams(data.recommendation || data, qsFn);
    renderAdvisorUtilizationDom(data, data.utilization || data, qsFn);
  }

  function formatProvisioningRawText(payload) {
    if (payload.target === "meshtastic") {
      const parts = [payload.raw_url_or_text || ""];
      if (payload.cli_commands && payload.cli_commands.length) {
        parts.push("\n# CLI Provisioning Commands:\n" + payload.cli_commands.join("\n"));
      }
      return parts.join("\n");
    }
    if (payload.target === "meshcore") {
      return payload.raw_url_or_text || (payload.cli_commands && payload.cli_commands.join("\n")) || "";
    }
    return payload.raw_url_or_text || "";
  }

  function renderProvisioningPayloadDom(rawPayload, sanitizeQrFn, qsFn) {
    if (!rawPayload) {
      return;
    }
    const payload = rawPayload.payload && typeof rawPayload.payload === "object" ? rawPayload.payload : rawPayload;
    const qrSvg = qsFn("#prov-qr-svg");
    if (qrSvg) {
      const safeSvg = sanitizeQrFn(payload.inline_svg_qr);
      qrSvg.innerHTML = safeSvg || generatePlaceholderQrSvg(payload.raw_url_or_text || "MESHSCOUT");
    }
    const caption = qsFn("#prov-qr-label");
    if (caption) {
      caption.textContent = payload.target === "meshtastic"
        ? "Scan with Meshtastic App or Camera"
        : (payload.target === "meshcore" ? "MeshCore QR Import / Pairing" : "RNode Reticulum Identity QR");
    }
    const paramsEl = qsFn("#prov-site-params");
    if (paramsEl) {
      paramsEl.textContent = `${payload.frequency_mhz || 915.0} MHz | SF${payload.spreading_factor || 11} | BW ${payload.bandwidth_khz || 250.0} kHz`;
    }
    const rawBox = qsFn("#prov-raw-content");
    if (rawBox) {
      rawBox.value = formatProvisioningRawText(payload);
    }
  }

  function extractProvisioningSiteCoords(site) {
    const loc = (site && site.location) || {};
    return {
      siteName: (site && site.name) || "Mount Mansfield Summit",
      elev: loc.elevation_m || (site && site.elevation_m) || 1339.0,
      lat: loc.lat || (site && site.lat) || 44.54,
      lon: loc.lon || (site && site.lon) || -72.81,
    };
  }

  function buildSynthesizedProvisioningPayload(siteId, target, site) {
    const { siteName, elev, lat, lon } = extractProvisioningSiteCoords(site);
    if (target === "meshcore") {
      const cmd = `meshcore-cli repeater configure --freq 915.0 --bw 125.0 --sf 10 --cr 4/5 --name "${siteName}"`;
      return { target, site_id: siteId, channel_name: "MeshScout", frequency_mhz: 915.0, bandwidth_khz: 125.0, spreading_factor: 10, raw_url_or_text: cmd, cli_commands: [cmd], inline_svg_qr: generatePlaceholderQrSvg(cmd) };
    }
    if (target === "reticulum") {
      const stanza = `[[RNode-${siteId}]]\n  type = RNodeInterface\n  interface_enabled = True\n  port = /dev/ttyUSB0\n  frequency = 915000000\n  bandwidth = 125000\n  txpower = 22\n  spreadingfactor = 11\n  codingrate = 5`;
      return { target, site_id: siteId, channel_name: "MeshScout", frequency_mhz: 915.0, bandwidth_khz: 125.0, spreading_factor: 11, raw_url_or_text: stanza, cli_commands: ["rnsd --config /etc/reticulum/rns.conf"], inline_svg_qr: generatePlaceholderQrSvg(stanza) };
    }
    const url = "https://meshtastic.org/e/#Cg4SAQEaCU1lc2hTY291dA";
    const cmds = [
      `meshtastic --set-owner "${siteName}" --set lora.region US --set lora.modem_preset LONG_FAST`,
      "meshtastic --set device.role REPEATER",
      `meshtastic --set-lat ${lat.toFixed(6)} --set-lon ${lon.toFixed(6)} --set-alt ${Math.round(elev)}`,
      `meshtastic --set-url "${url}"`,
    ];
    return { target, site_id: siteId, channel_name: "MeshScout", frequency_mhz: 915.0, bandwidth_khz: 250.0, spreading_factor: 11, raw_url_or_text: url, cli_commands: cmds, inline_svg_qr: generatePlaceholderQrSvg(url) };
  }

  function renderMqttKpisDom(rep, qsFn) {
    const total = rep.total_towns_checked || 0;
    const obs = rep.observed_towns_count || 0;
    const unobs = rep.unobserved_towns_count || 0;
    if (qsFn("#mqtt-kpi-total")) qsFn("#mqtt-kpi-total").textContent = total;
    if (qsFn("#mqtt-kpi-observed")) qsFn("#mqtt-kpi-observed").textContent = obs;
    if (qsFn("#mqtt-kpi-unobserved")) qsFn("#mqtt-kpi-unobserved").textContent = unobs;
    if (qsFn("#mqtt-kpi-heard")) qsFn("#mqtt-kpi-heard").textContent = rep.heard_nodes ? rep.heard_nodes.length : 6;
    const banner = qsFn("#mqtt-summary-banner");
    if (banner) {
      banner.textContent = `Assessed ${total || 14} Vermont municipalities: ${obs || 9} observed, ${unobs || 5} unobserved population gaps identified.`;
    }
  }

  function renderMqttTabDom(rep, ctx) {
    if (!rep) {
      return;
    }
    renderMqttKpisDom(rep, ctx.qs);
    const tbody = ctx.qs("#mqtt-gaps-tbody");
    if (!tbody) {
      return;
    }
    const gaps = rep.unobserved_gaps || rep.gaps || [];
    if (!gaps.length) {
      tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;color:var(--text-muted);">No unobserved gaps detected within coverage radius!</td></tr>`;
      return;
    }
    tbody.innerHTML = gaps.map((g) => {
      const bridges = (g.recommended_bridge_sites || []).map((bs) => `<span class="bridge-site-tag" data-site-id="${ctx.escapeHtml(bs.site_id)}" title="Inspect ${ctx.escapeHtml(bs.name)}">${ctx.escapeHtml(bs.name || bs.site_id)} (${Math.round(bs.elevation_m || 0)}m)</span>`).join(", ") || "None found";
      const pop = g.population ? g.population.toLocaleString() : "--";
      const dist = g.nearest_observed_node_distance_km ? ctx.formatDist(g.nearest_observed_node_distance_km) : "--";
      const coord = g.coordinate || {};
      return `<tr><td><strong class="unobserved-town-chip">${ctx.escapeHtml(g.town_name || "")}</strong></td><td>${ctx.escapeHtml(g.county || "")}</td><td>${pop}</td><td>${dist}</td><td>${bridges}</td><td><button type="button" class="brutal-btn btn-xs btn-gap-center" data-lat="${coord.lat || 0}" data-lon="${coord.lon || 0}">Center</button></td></tr>`;
    }).join("");
    tbody.querySelectorAll(".bridge-site-tag").forEach((tag) => {
      tag.addEventListener("click", () => {
        const sId = tag.getAttribute("data-site-id");
        if (sId) ctx.onInspectSite(sId);
      });
    });
    tbody.querySelectorAll(".btn-gap-center").forEach((btn) => {
      btn.addEventListener("click", () => {
        const lat = parseFloat(btn.getAttribute("data-lat"));
        const lon = parseFloat(btn.getAttribute("data-lon"));
        if (lat && lon) ctx.onCenterMap(lat, lon);
      });
    });
  }

  function formatFieldKitEstimateText(payload, res) {
    const sum = (res && res.summary) || {};
    const est = sum.estimates || {};
    const tiles = sum.total_tiles != null ? sum.total_tiles : (sum.estimated_tiles != null ? sum.estimated_tiles : (est.total_tiles || "N/A"));
    let cartoMb = "N/A";
    if (sum.est_bytes != null) cartoMb = `${(sum.est_bytes / (1024 * 1024)).toFixed(1)} MB`;
    else if (sum.estimated_size_mb != null) cartoMb = `${sum.estimated_size_mb} MB`;
    else if (sum.total_estimated_mb != null) cartoMb = `${sum.total_estimated_mb} MB`;
    const demMb = sum.estimated_dem_mb != null ? `${sum.estimated_dem_mb} MB` : (payload.include_dem ? "Yes" : "Excluded");
    const dest = (res && res.output_dir) || payload.target_directory || "~/.meshscout/field-kit";
    return (
      `[ESTIMATE READY]\nRegion: ${payload.state} (+${payload.buffer_km}km border apron)\n` +
      `Zoom: Z${payload.min_zoom} -> Z${payload.max_zoom}\nEstimated Tiles: ${tiles}\n` +
      `Cartography Base: ${cartoMb}\nDEM Elevation: ${demMb}\nDestination: ${dest}\nStatus: Ready to stage.`
    );
  }

  function extractAttributionText(data) {
    if (!data) {
      return "";
    }
    if (typeof data === "string") {
      return data;
    }
    if (Array.isArray(data.attributions)) {
      return data.attributions.join(" | ");
    }
    if (data.attribution) {
      return String(data.attribution);
    }
    const rawSources = Array.isArray(data.sources)
      ? data.sources
      : (data.sources && typeof data.sources === "object" ? Object.values(data.sources) : []);
    return rawSources
      .map((s) => (typeof s === "string" ? s : (s && (s.attribution || s.name || s.dataset)) || ""))
      .filter(Boolean)
      .join(" | ");
  }

  function buildPackCardHtml(pack, opts, escapeFn) {
    const packId = pack.pack_id || `towers-${(pack.region_code || "region").toLowerCase()}`;
    const reg = pack.region_code || packId;
    const actionsHtml = opts.isInstalled
      ? `<div class="pack-actions" style="display: flex; flex-direction: column; gap: 4px; align-items: flex-end;">` +
        `<button type="button" class="brutal-btn btn-xs btn-outline ${escapeFn(opts.zoomBtnClass)}" data-pack-id="${escapeFn(packId)}" data-bounds="${opts.boundsJson}" title="Zoom map to ${escapeFn(reg)} bounds">${escapeFn(opts.zoomLabel)}</button>` +
        `<button type="button" class="brutal-btn btn-xs btn-danger remove-pack-btn" data-pack-id="${escapeFn(packId)}" title="Remove ${escapeFn(packId)}">Remove</button></div>`
      : `<div class="pack-actions" style="display: flex; align-items: center;">` +
        `<button type="button" class="brutal-btn btn-xs btn-primary install-pack-btn" data-region-code="${escapeFn(reg)}" data-pack-id="${escapeFn(packId)}" title="Install ${escapeFn(reg)}">Install</button></div>`;
    return (
      `<div class="pack-card brutal-card" style="padding: 10px 12px; margin-bottom: 8px; border: 1px solid var(--border-color, #334155); background: var(--bg-surface, #1e293b);">` +
      `<div style="display: flex; justify-content: space-between; align-items: flex-start; gap: 8px;">` +
      `<div class="pack-info" style="flex: 1;">` +
      `<div style="font-weight: bold; font-family: monospace; font-size: 12px; color: var(--text-main, #f1f5f9);">${escapeFn(reg.toUpperCase())} <span style="font-size: 10px; font-weight: normal; color: var(--text-muted, #94a3b8);">(${escapeFn(packId)})</span></div>` +
      `<div style="font-size: 11px; color: var(--text-muted, #94a3b8); margin-top: 3px;">${opts.metaHtml}</div>` +
      `<div class="pack-licenses" style="display: flex; gap: 4px; flex-wrap: wrap; margin-top: 5px;">${opts.licenseBadges}</div>` +
      `</div>${actionsHtml}</div></div>`
    );
  }

  function renderTutorialStepDom(stepData, qsFn) {
    if (!stepData) {
      return;
    }
    const counter = qsFn("#tutorial-step-counter");
    if (counter) counter.textContent = `STEP ${stepData.step} OF ${stepData.total}`;
    const progBar = qsFn("#tutorial-progress-fill");
    if (progBar) {
      progBar.style.width = `${(stepData.step / stepData.total) * 100}%`;
      const progContainer = qsFn(".tutorial-progress-bar");
      if (progContainer) progContainer.setAttribute("aria-valuenow", String(stepData.step));
    }
    if (qsFn("#tutorial-target-indicator")) qsFn("#tutorial-target-indicator").textContent = stepData.targetLabel;
    if (qsFn("#tutorial-step-title")) qsFn("#tutorial-step-title").textContent = stepData.title;
    if (qsFn("#tutorial-step-content")) qsFn("#tutorial-step-content").innerHTML = stepData.content;
    if (qsFn("#tutorial-prev-btn")) qsFn("#tutorial-prev-btn").disabled = stepData.step === 1;
    const nextBtn = qsFn("#tutorial-next-btn");
    if (nextBtn) {
      const isLast = stepData.step === stepData.total;
      nextBtn.innerHTML = isLast ? "Finish [Done]" : "Next &rarr;";
      nextBtn.classList.toggle("btn-accent", isLast);
    }
    if (qsFn("#tutorial-skip-btn")) {
      qsFn("#tutorial-skip-btn").textContent = stepData.step === stepData.total ? "Close" : "Skip Tutorial";
    }
    const card = qsFn("#tutorial-card");
    if (card) {
      card.className = stepData.placement ? `tutorial-card pos-${stepData.placement}` : "tutorial-card";
    }
  }

  function isTabInModeGroup(tab, targetMode) {
    const rawGroup = String(tab.getAttribute("data-mode-group") || "").trim().toLowerCase();
    const groups = rawGroup.split(/[\s,]+/).filter(Boolean);
    return !targetMode || targetMode === "all" || groups.length === 0 || groups.includes("all") || groups.includes(targetMode);
  }

  function syncModeTabVisibility(rootDoc, targetMode) {
    let firstVisible = null;
    let activeIsVisible = false;
    rootDoc.querySelectorAll(".tab-btn[data-mode-group]").forEach((tab) => {
      const visible = isTabInModeGroup(tab, targetMode);
      tab.style.display = visible ? "" : "none";
      if (visible && !firstVisible) firstVisible = tab;
      if (visible && tab.classList.contains("active")) activeIsVisible = true;
    });
    if (!activeIsVisible && firstVisible && typeof firstVisible.click === "function") {
      firstVisible.click();
    }
  }

  function applyWorkbenchModeFilter(mode, doc) {
    const rootDoc = doc || (typeof document !== "undefined" ? document : null);
    if (!rootDoc || typeof rootDoc.querySelectorAll !== "function") {
      return;
    }
    const targetMode = String(mode || "all").trim().toLowerCase();
    rootDoc.querySelectorAll(".mode-pill[data-mode]").forEach((pill) => {
      const isActive = String(pill.getAttribute("data-mode") || "").trim().toLowerCase() === targetMode;
      pill.classList.toggle("active", isActive);
      pill.setAttribute("aria-pressed", isActive ? "true" : "false");
    });
    syncModeTabVisibility(rootDoc, targetMode);
  }

  function createStageProgressController(doc) {
    const rootDoc = doc || (typeof document !== "undefined" ? document : null);
    let timerId = null;
    function setStage(text, visible) {
      if (!rootDoc || typeof rootDoc.querySelector !== "function") {
        return;
      }
      const banner = rootDoc.querySelector("#stage-progress-banner");
      const label = rootDoc.querySelector("#stage-progress-text");
      if (label && text != null) {
        label.textContent = String(text);
      }
      if (banner) {
        banner.classList.toggle("hidden", !visible);
        banner.style.display = visible ? "" : "none";
      }
    }
    function start(stages, intervalMs) {
      stop();
      const list = Array.isArray(stages) && stages.length ? stages : ["Sampling terrain", "Evaluating ITM links", "Solving set-cover"];
      let idx = 0;
      setStage(list[0], true);
      if (list.length > 1) {
        timerId = setInterval(() => {
          idx = Math.min(idx + 1, list.length - 1);
          setStage(list[idx], true);
          if (idx >= list.length - 1) {
            clearInterval(timerId);
            timerId = null;
          }
        }, intervalMs || 900);
      }
    }
    function stop() {
      if (timerId !== null) {
        clearInterval(timerId);
        timerId = null;
      }
      setStage("", false);
    }
    return { start, setStage, stop };
  }

  const modalsTabsApi = {
    resolveSiteArchetypeBadge,
    buildSitePopupCardHtml,
    buildCivicTowerPopupCardHtml,
    buildTelemetryNodePopupCardHtml,
    renderCorridorResultsDom,
    renderSelectedSiteBarDom,
    renderHomeReachTabDom,
    renderOptimizerTabDom,
    buildRegistryCardHtml,
    renderSolarChemistryCardHtml,
    renderSolarReportDom,
    renderCalibrationReportDom,
    generatePlaceholderQrSvg,
    buildSynthesizedAdvisorModel,
    renderAdvisorTabDom,
    renderProvisioningPayloadDom,
    buildSynthesizedProvisioningPayload,
    renderMqttTabDom,
    formatFieldKitEstimateText,
    extractAttributionText,
    buildPackCardHtml,
    renderTutorialStepDom,
    applyWorkbenchModeFilter,
    createStageProgressController,
  };

  const root = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : {});
  root.MeshScoutModules = root.MeshScoutModules || {};
  root.MeshScoutModules.modalsTabs = modalsTabsApi;

  if (typeof module !== "undefined" && module.exports) {
    module.exports = modalsTabsApi;
  }
})();
