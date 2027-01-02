import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import ts from "typescript";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

const source = readFileSync(
  new URL("../src/components/OtelTraceLink.tsx", import.meta.url),
  "utf8",
);

const { outputText } = ts.transpileModule(source, {
  compilerOptions: {
    module: ts.ModuleKind.ESNext,
    target: ts.ScriptTarget.ES2022,
    jsx: ts.JsxEmit.ReactJSX,
  },
});

const js = outputText.replace(
  "react/jsx-runtime",
  import.meta.resolve("react/jsx-runtime"),
);

const { OtelTraceLink } = await import(
  `data:text/javascript;base64,${Buffer.from(js).toString("base64")}`
);

const id = "0123456789abcdef0123456789abcdef";
const metadata = { otel: { trace_id: id } };
const template = "https://grafana.example/explore?trace={trace_id}";

const render = (props) =>
  renderToStaticMarkup(createElement(OtelTraceLink, props));

test("renders a correctly configured trace link", () => {
  const html = render({ metadata, template });
  assert.ok(html.includes(`href="https://grafana.example/explore?trace=${id}"`));
  assert.ok(html.includes("Open in Tempo / Grafana"));
  assert.ok(html.includes('target="_blank"'));
  assert.ok(html.includes('rel="noopener noreferrer"'));
});

test("supports HTTP Tempo endpoints", () => {
  assert.ok(render({
    metadata,
    template: "http://localhost:3200/api/traces/{trace_id}",
  }).includes(`/api/traces/${id}`));
});

test("hides the link for missing or invalid metadata", () => {
  for (const value of [
    null, {}, { otel: {} },
    { otel: { trace_id: "" } },
    { otel: { trace_id: 123 } },
  ]) {
    assert.equal(render({ metadata: value, template }), "");
  }
});

test("hides the link for missing or unsafe templates", () => {
  for (const value of [
    "",
    "https://grafana.example",
    "/traces/{trace_id}",
    "javascript:alert('{trace_id}')",
    "https://user:pass@example.com/{trace_id}",
    "invalid-url/{trace_id}",
  ]) {
    assert.equal(render({ metadata, template: value }), "");
  }
});

test("encodes trace IDs before URL substitution", () => {
  const html = render({
    metadata: { otel: { trace_id: "a/?&b" } },
    template,
  });
  assert.ok(html.includes("a%2F%3F%26b"));
});
