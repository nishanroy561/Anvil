// Run with npm run test:prompts (Node 20+).
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import ts from "typescript";

// Same approach as waterfall.test.mjs: the module has only type imports.
const source = readFileSync(new URL("../src/lib/prompts.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { EMPTY_DRAFT, draftContent, draftFrom, isUnchanged } = await import(
  `data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`
);

const version = {
  system_template: "Be brief.",
  user_template: "Q: {{question}}",
  config: { model: "claude-sonnet-5", temperature: 0.2, max_tokens: 512 },
};

test("a form prefilled from a version is unchanged", () => {
  assert.equal(isUnchanged(draftFrom(version), version), true);
});

test("blank optional fields match a version that never set them", () => {
  const bare = {
    system_template: null,
    user_template: "{{input}}",
    config: { model: null, temperature: null, max_tokens: null },
  };
  assert.equal(isUnchanged(draftFrom(bare), bare), true);
  assert.deepEqual(draftContent(draftFrom(bare)), bare);
});

test("editing any one field is a change, and undoing it is not", () => {
  const edits = {
    system: "Be thorough.",
    user: "Q: {{question}} ",
    model: "other",
    temperature: "0.3",
    maxTokens: "",
  };
  for (const [field, value] of Object.entries(edits)) {
    const draft = { ...draftFrom(version), [field]: value };
    assert.equal(isUnchanged(draft, version), false, field);
    assert.equal(isUnchanged({ ...draft, [field]: draftFrom(version)[field] }, version), true, field);
  }
});

test("writing the same number another way is not a change", () => {
  assert.equal(isUnchanged({ ...draftFrom(version), temperature: "0.20" }, version), true);
});

test("a temperature of zero is kept, not treated as blank", () => {
  const content = draftContent({ ...EMPTY_DRAFT, user: "x", temperature: "0" });
  assert.equal(content.config.temperature, 0);
});
