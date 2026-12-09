// S309 guard — the visual specs read a kit colour from the kit's tokens.css (e2e/visual/tokens.ts), never type one.
// planner.spec.ts pinned the light --aa-ink as "rgb(31, 41, 51)"; the kit sync of the S308 v2 visual refresh changed
// the token to #18212C, the page printed right, and the Visual job stayed red on main for 13 h.
//   1. the parser reads the LIGHT block of the real tokens.css (not the dark one) and answers in getComputedStyle form;
//   2. no e2e/visual spec types an rgb() colour or a hex colour inside an assertion.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";

// Loaded at run time, not imported (same reason as visualPages.test.ts: `next build` type-checks this file).
const { hexToRgb, lightBlock, lightTokenRgb } = (await import(new URL("../../e2e/visual/tokens.ts", import.meta.url).href)) as {
  hexToRgb: (hex: string) => string;
  lightBlock: (css: string) => string;
  lightTokenRgb: (name: string, css?: string) => string;
};

const TOKENS = readFileSync(new URL("../ui/core/tokens.css", import.meta.url), "utf8");
const VISUAL = new URL("../../e2e/visual/", import.meta.url);

test("hexToRgb answers in the form getComputedStyle uses", () => {
  assert.equal(hexToRgb("#0A0B0C"), "rgb(10, 11, 12)");
  assert.equal(hexToRgb("#fff"), "rgb(255, 255, 255)");
  assert.throws(() => hexToRgb("#12"));
});

test("lightTokenRgb reads the light block, not the dark one", () => {
  const css = ':root,\n[data-theme="light"] {\n  --aa-ink: #101112;\n}\n[data-theme="dark"] {\n  --aa-ink: #F0F1F2;\n}\n';
  assert.equal(lightTokenRgb("ink", css), "rgb(16, 17, 18)");
  assert.throws(() => lightTokenRgb("missing", css));
});

test("the real tokens.css has a light --aa-ink, darker than its dark-theme value", () => {
  const light = lightTokenRgb("ink", TOKENS);
  const dark = TOKENS.slice(TOKENS.indexOf('[data-theme="dark"]')).match(/--aa-ink\s*:\s*(#[0-9a-fA-F]{6})/);
  assert.ok(dark, "the dark theme block has an --aa-ink");
  const sum = (rgb: string) => rgb.match(/\d+/g)!.map(Number).reduce((a, b) => a + b, 0);
  assert.ok(sum(light) < sum(hexToRgb(dark[1])), `light ink ${light} must be the dark text colour`);
  assert.ok(lightBlock(TOKENS).includes("--aa-ink"));
});

test("no visual spec types a colour value; it reads the token (e2e/visual/tokens.ts)", () => {
  const offenders: string[] = [];
  for (const f of readdirSync(VISUAL).filter((n) => n.endsWith(".spec.ts"))) {
    readFileSync(new URL(f, VISUAL), "utf8").split("\n").forEach((line, i) => {
      const code = line.replace(/\/\/.*$/, "");
      if (/["'`]rgba?\(\s*\d/.test(code) || /\.toBe\(\s*["'`]#[0-9a-fA-F]{3,8}["'`]/.test(code)) offenders.push(`${f}:${i + 1}`);
    });
  }
  assert.deepEqual(offenders, []);
});
