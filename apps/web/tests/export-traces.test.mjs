import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(new URL("../src/lib/api.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { exportTraces, listTraces, ApiError } = await import(
  `data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`
);

test("exports JSONL and CSV with all filters through the authenticated same-origin proxy", async (t) => {
  const filters = { q: "hello & goodbye", status: "ok", name: "chat", model: "model/x",
    feedback: "negative", since: "2027-01-01T00:00:00Z", until: "2027-01-02T00:00:00Z",
    metadataKey: "env", metadataValue: "test", cursor: "page2", limit: 50 };
  for (const format of ["jsonl", "csv"]) {
    t.mock.method(globalThis, "fetch", async (path, init) => {
      const url = new URL(path, "http://localhost");
      assert.equal(url.pathname, "/api/v1/projects/project-id/traces/export");
      assert.equal(init.credentials, "same-origin");
      assert.deepEqual(Object.fromEntries(url.searchParams), {
        q: filters.q, status: filters.status, name: filters.name, model: filters.model,
        feedback: filters.feedback, since: filters.since, until: filters.until,
        "metadata.env": "test", format,
      });
      return new Response("trace export\n");
    });
    assert.equal(await (await exportTraces("project-id", filters, format)).text(), "trace export\n");
    t.mock.restoreAll();
  }
});

test("omits unset filters and preserves normal list pagination", async (t) => {
  const paths = [];
  t.mock.method(globalThis, "fetch", async (path) => {
    paths.push(path);
    return new Response(JSON.stringify({ items: [] }));
  });
  await exportTraces("project", {}, "csv");
  await listTraces("project", { cursor: "next", limit: 50 });
  assert.equal(paths[0], "/api/v1/projects/project/traces/export?format=csv");
  assert.equal(paths[1], "/api/v1/projects/project/traces?cursor=next&limit=50");
});

test("surfaces API and non-JSON export errors instead of downloading error bodies", async (t) => {
  t.mock.method(globalThis, "fetch", async () => new Response(
    JSON.stringify({ error: { code: "unavailable", message: "Please retry later" } }), { status: 503 },
  ));
  await assert.rejects(exportTraces("project", {}, "jsonl"), (err) =>
    err instanceof ApiError && err.status === 503 && err.message === "Please retry later");
  t.mock.restoreAll();
  t.mock.method(globalThis, "fetch", async () => new Response("proxy unavailable", { status: 502 }));
  await assert.rejects(exportTraces("project", {}, "csv"), /Request failed \(502\)/);
});
