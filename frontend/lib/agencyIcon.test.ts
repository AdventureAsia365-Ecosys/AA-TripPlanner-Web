// AA-1224 (S300 UI audit X-1) — an agency's favicon is its own (lib/agencyIcon.ts), never AA's logo mark. Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { NEUTRAL_TENANT_THEME, contrast } from "../ui/core/brandTheme.ts";
import { agencyIconSvg, agencyIcons, agencyInitial } from "./agencyIcon.ts";

const KIT_GOLD = /#db9628|#e8a838/i;

test("the initial is the first letter or digit of the name", () => {
  assert.equal(agencyInitial("Atlas & Hearth (Audit)"), "A");
  assert.equal(agencyInitial("  éclat voyages"), "É");
  assert.equal(agencyInitial("123 Trips"), "1");
  assert.equal(agencyInitial("<&>"), null);
});

test("a themed agency: its initial on its accent, a label that reads", () => {
  const svg = agencyIconSvg({ name: "Quillmere Voyages", theme: { accent: "#1f6f8b" } });
  assert.match(svg, /fill="#1f6f8b"/);
  assert.match(svg, />Q<\/text>/);
  const label = svg.match(/<text[^>]*fill="(#[0-9a-f]{6})"/)?.[1] as string;
  assert.ok(contrast(label, "#1f6f8b") >= 4.5);
});

test("an agency without a theme: slate, never AA's gold or mountain lines", () => {
  for (const theme of [{}, null, { accent: "gold" }]) {
    const svg = agencyIconSvg({ name: "Atlas & Hearth", theme });
    assert.match(svg, new RegExp(`fill="${NEUTRAL_TENANT_THEME.accent}"`));
    assert.doesNotMatch(svg, KIT_GOLD);
  }
  const aa = readFileSync(new URL("../app/icon.svg", import.meta.url), "utf8");
  const aaPath = aa.match(/<path d="([^"]+)"/)?.[1] as string;
  assert.ok(aaPath && !agencyIconSvg({ name: "?", theme: {} }).includes(aaPath));
  assert.match(agencyIconSvg({ name: "?", theme: {} }), /<path d="M32 14/, "a map pin when the name has no letter");
});

test("the metadata is one inline SVG data URL (no route, so it works on an agency's own domain)", () => {
  const icons = agencyIcons({ name: "Atlas & Hearth", theme: {} });
  const url = icons.icon[0].url;
  assert.ok(url.startsWith("data:image/svg+xml,"));
  assert.ok(!/[<>"&\s]/.test(url.slice("data:image/svg+xml,".length)), "fully encoded");
  assert.equal(decodeURIComponent(url.slice("data:image/svg+xml,".length)), agencyIconSvg({ name: "Atlas & Hearth", theme: {} }));
  assert.equal(icons.icon[0].type, "image/svg+xml");
});
