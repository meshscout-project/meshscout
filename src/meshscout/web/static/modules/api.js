/**
 * Typed HTTP client wrapper for MeshScout FastAPI endpoints.
 * Emits occupied-progress updates and never swallows fetch errors silently.
 */
import { setProgress } from "./state.js";

function buildHeaders(store, extraHeaders, hasBody) {
  const headers = { ...(extraHeaders || {}) };
  if (hasBody && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
  const token = store?.getState?.().clubToken;
  if (token) headers["X-Club-Token"] = token;
  return headers;
}

function serializeBody(opts) {
  if (opts.rawBody !== undefined) return { body: opts.rawBody, hasJson: false };
  if (opts.body !== undefined) return { body: JSON.stringify(opts.body), hasJson: true };
  return { body: undefined, hasJson: false };
}

function extractError(status, data) {
  if (typeof data === "object" && data) {
    return String(data.detail || data.error?.message || `HTTP ${status}`);
  }
  return `HTTP ${status}`;
}

async function readPayload(res) {
  const ctype = res.headers.get("content-type") || "";
  return ctype.includes("application/json") ? res.json() : res.text();
}

export async function apiRequest(store, url, opts = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), opts.timeoutMs || 25000);
  if (opts.progressLabel && store) setProgress(store, true, opts.progressLabel, "Running", 40);
  try {
    const { body, hasJson } = serializeBody(opts);
    const res = await fetch(url, {
      method: (opts.method || "GET").toUpperCase(),
      headers: buildHeaders(store, opts.headers, hasJson),
      body,
      signal: opts.signal || ctrl.signal,
    });
    const data = await readPayload(res);
    if (!res.ok) return { ok: false, status: res.status, error: extractError(res.status, data), data };
    return { ok: true, status: res.status, data };
  } catch (err) {
    const msg = err?.name === "AbortError" ? "Request timed out" : String(err?.message || err);
    return { ok: false, status: 0, error: msg, data: null };
  } finally {
    clearTimeout(timer);
    if (opts.progressLabel && store) setProgress(store, false, "", "", 0);
  }
}

export function buildQuery(params = {}) {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") sp.set(k, String(v));
  }
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}
