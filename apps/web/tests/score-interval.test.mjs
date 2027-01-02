import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";

const source = readFileSync(
  new URL("../src/components/evals/ScoreInterval.tsx", import.meta.url), "utf8",
);
const { outputText } = ts.transpileModule(source, {
  compilerOptions: {
    module: ts.ModuleKind.ESNext,
    target: ts.ScriptTarget.ES2022,
    jsx: ts.JsxEmit.ReactJSX,
  },
});
const js = outputText.replace("react/jsx-runtime", import.meta.resolve("react/jsx-runtime"));
const { ScoreInterval } = await import(
  `data:text/javascript;base64,${Buffer.from(js).toString("base64")}`
);
const render = (props) => renderToStaticMarkup(createElement(ScoreInterval, props));

test("shows the interval and positions asymmetric bounds independently of the mean", () => {
  const html = render({ ci: [0.125, 0.75], mean: 0.5 });
  assert.match(html, /95% confidence interval/);
  assert.match(html, /\[0\.13, 0\.75\]/);
  assert.match(html, /left:12\.5%;right:25%/);
  assert.match(html, /left:50%/);
});

test("a zero-width interval at zero is still a measured result", () => {
  const html = render({ ci: [0, 0], mean: 0 });
  assert.match(html, /\[0\.00, 0\.00\]/);
  assert.match(html, /left:0%;right:100%/);
});

test("absent and null intervals show no invented range or marker", () => {
  for (const props of [{ mean: 0.5 }, { ci: null, mean: null }]) {
    const html = render(props);
    assert.match(html, /95% CI unavailable/);
    assert.doesNotMatch(html, /left:|NaN/);
  }
});
