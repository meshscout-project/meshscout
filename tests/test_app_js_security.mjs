import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const {
  escapeHtml,
  formatPackMetaHtml,
  formatPackSizeStr,
  sanitizeQrSvg,
} = require("../src/meshscout/web/static/app.js");

test("escapeHtml neutralizes HTML metacharacters and nullable inputs", () => {
  assert.equal(escapeHtml(null), "");
  assert.equal(escapeHtml(undefined), "");
  assert.equal(
    escapeHtml('<img src=x onerror="alert(1)">\'&'),
    "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;&#39;&amp;",
  );
});

test("formatPackMetaHtml escapes pack_version, counts, and prefixes", () => {
  const html = formatPackMetaHtml(
    {
      pack_version: '1.0"<script>alert(1)</script>',
      site_count: "42<b>",
      size_bytes: 2048,
    },
    "Archive<",
  );
  assert.ok(!html.includes("<script>"));
  assert.ok(!html.includes("<b>"));
  assert.ok(html.includes("v1.0&quot;&lt;script&gt;alert(1)&lt;/script&gt;"));
  assert.ok(html.includes("42&lt;b&gt; sites"));
  assert.ok(html.includes("Archive&lt;: 2 KB"));
});

test("formatPackSizeStr formats empty, kilobyte, and megabyte ranges", () => {
  assert.equal(formatPackSizeStr(0), "--");
  assert.equal(formatPackSizeStr(512), "1 KB");
  assert.equal(formatPackSizeStr(2048), "2 KB");
  assert.equal(formatPackSizeStr(2 * 1024 * 1024), "2.0 MB");
});

function buildMockSvgDom(tagTree, parseError = false) {
  const makeNode = (spec) => ({
    tagName: spec.tagName,
    attributes: Object.entries(spec.attrs || {}).map(([name, value]) => ({ name, value })),
    children: (spec.children || []).map(makeNode),
  });
  return {
    DOMParser: class {
      parseFromString() {
        return {
          querySelector: (sel) => (sel === "parsererror" && parseError ? {} : null),
          documentElement: tagTree ? makeNode(tagTree) : null,
        };
      }
    },
    XMLSerializer: class {
      serializeToString(root) {
        return `<${root.tagName}/>`;
      }
    },
  };
}

test("sanitizeQrSvg allows clean svg/rect/path nodes and blocks script or event handlers", () => {
  const prevParser = globalThis.DOMParser;
  const prevSerializer = globalThis.XMLSerializer;
  try {
    const safeDom = buildMockSvgDom({
      tagName: "svg",
      attrs: { xmlns: "http://www.w3.org/2000/svg", viewBox: "0 0 25 25" },
      children: [{ tagName: "rect", attrs: { x: "0", y: "0", width: "1", height: "1", fill: "#000000" } }],
    });
    Object.assign(globalThis, safeDom);
    assert.equal(sanitizeQrSvg("<svg></svg>"), "<svg/>");

    const scriptDom = buildMockSvgDom({
      tagName: "svg",
      attrs: { viewBox: "0 0 25 25" },
      children: [{ tagName: "script", attrs: {}, children: [] }],
    });
    Object.assign(globalThis, scriptDom);
    assert.equal(sanitizeQrSvg("<svg><script>alert(1)</script></svg>"), "");

    const eventDom = buildMockSvgDom({
      tagName: "svg",
      attrs: { onload: "alert(1)" },
      children: [],
    });
    Object.assign(globalThis, eventDom);
    assert.equal(sanitizeQrSvg("<svg onload='alert(1)'/>"), "");

    const jsUrlDom = buildMockSvgDom({
      tagName: "svg",
      attrs: { style: "background:url(javascript:alert(1))" },
      children: [],
    });
    Object.assign(globalThis, jsUrlDom);
    assert.equal(sanitizeQrSvg("<svg style='...'/>"), "");

    const errDom = buildMockSvgDom(null, true);
    Object.assign(globalThis, errDom);
    assert.equal(sanitizeQrSvg("not-xml"), "");
  } finally {
    globalThis.DOMParser = prevParser;
    globalThis.XMLSerializer = prevSerializer;
  }
});
