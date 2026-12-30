/**
 * Safe DOM and SVG construction helpers using native element APIs and textContent only.
 */

const SVG_NS = "http://www.w3.org/2000/svg";

function applyDataset(node, data) {
  for (const [dk, dv] of Object.entries(data)) {
    if (dv !== undefined && dv !== null) node.dataset[dk] = String(dv);
  }
}

function applyStyles(node, styles) {
  for (const [sk, sv] of Object.entries(styles)) {
    if (sv !== undefined && sv !== null) node.style.setProperty(sk, String(sv));
  }
}

function applyEvents(node, events) {
  for (const [ev, handler] of Object.entries(events)) {
    if (typeof handler === "function") node.addEventListener(ev, handler);
  }
}

function applySingleAttr(node, key, val) {
  if (val === undefined || val === null || val === false) return;
  if (key === "className") node.className = String(val);
  else if (key === "text") node.textContent = String(val);
  else if (key === "dataset" && typeof val === "object") applyDataset(node, val);
  else if (key === "style" && typeof val === "object") applyStyles(node, val);
  else if (key === "on" && typeof val === "object") applyEvents(node, val);
  else node.setAttribute(key, val === true ? "" : String(val));
}

function applyAttrs(node, attrs) {
  if (!attrs) return;
  for (const [key, val] of Object.entries(attrs)) {
    applySingleAttr(node, key, val);
  }
}

function appendChildren(parent, children) {
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    if (Array.isArray(child)) appendChildren(parent, child);
    else if (typeof child === "string" || typeof child === "number") {
      parent.appendChild(document.createTextNode(String(child)));
    } else {
      parent.appendChild(child);
    }
  }
}

export function el(tag, attrs = null, ...children) {
  const node = document.createElement(tag);
  applyAttrs(node, attrs);
  appendChildren(node, children);
  return node;
}

export function svgEl(tag, attrs = null, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  applyAttrs(node, attrs);
  appendChildren(node, children);
  return node;
}

export function clear(node) {
  if (!node) return node;
  while (node.firstChild) node.removeChild(node.firstChild);
  return node;
}

export function setText(node, text) {
  if (node) node.textContent = text == null ? "" : String(text);
  return node;
}

export function button(label, opts = {}) {
  const attrs = {
    type: opts.type || "button",
    className: opts.className || "btn",
    title: opts.title,
    disabled: Boolean(opts.disabled),
    "aria-label": opts.ariaLabel,
    "aria-pressed": opts.ariaPressed,
    on: opts.onClick ? { click: opts.onClick } : undefined,
  };
  const kids = [];
  if (opts.icon) kids.push(opts.icon);
  if (label) kids.push(el("span", { text: label }));
  return el("button", attrs, ...kids);
}

export function badge(label, tone = "neutral", shapeNode = null) {
  const node = el("span", { className: `badge badge-${tone}` });
  if (shapeNode) node.appendChild(shapeNode);
  node.appendChild(document.createTextNode(String(label)));
  return node;
}

export function emptyState(title, detail = "") {
  return el(
    "div",
    { className: "empty-state" },
    el("div", { className: "empty-state-title", text: title }),
    detail ? el("div", { className: "empty-state-detail", text: detail }) : null
  );
}

export function fieldRow(label, control, hint = "") {
  return el(
    "label",
    { className: "field-row" },
    el("span", { className: "field-label", text: label }),
    control,
    hint ? el("span", { className: "field-hint", text: hint }) : null
  );
}

export function kvRow(key, value) {
  return el(
    "div",
    { className: "kv-row" },
    el("span", { className: "kv-key", text: key }),
    el("span", { className: "kv-val mono", text: value })
  );
}

export function selectControl(options, selectedValue, opts = {}) {
  const sel = el("select", {
    className: opts.className || "input-select",
    "aria-label": opts.ariaLabel,
    on: opts.onChange ? { change: (ev) => opts.onChange(ev.target.value) } : undefined,
  });
  for (const item of options) {
    const val = typeof item === "object" ? item.value : item;
    const text = typeof item === "object" ? item.label : item;
    const opt = el("option", { value: val, text });
    if (String(val) === String(selectedValue)) opt.selected = true;
    sel.appendChild(opt);
  }
  return sel;
}

export function textInput(opts = {}) {
  const on = {};
  if (opts.onInput) on.input = (ev) => opts.onInput(ev.target.value);
  if (opts.onChange) on.change = (ev) => opts.onChange(ev.target.value);
  return el("input", {
    type: opts.type || "text",
    className: opts.className || "input-text",
    value: opts.value ?? "",
    placeholder: opts.placeholder || "",
    min: opts.min,
    max: opts.max,
    step: opts.step,
    "aria-label": opts.ariaLabel,
    on,
  });
}

export function checkboxControl(label, checked, onChange) {
  const box = el("input", {
    type: "checkbox",
    className: "input-check",
    on: { change: (ev) => onChange(Boolean(ev.target.checked)) },
  });
  box.checked = Boolean(checked);
  return el("label", { className: "check-row" }, box, el("span", { text: label }));
}
