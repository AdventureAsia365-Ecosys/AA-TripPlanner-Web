// AA-995 (spec §1, map-first graft) — the Golden Hour customer pages use the token scales of ui/tokens.css
// (Tailwind text-display|h1|h3|lead|body|small|caption|kicker|script, rounded-card…, shadow-e1…,
// duration-fast…, ease-std…). Raw font sizes, hex colours, raw durations / easings, rgba() shadows and the
// old rounded-2xl / shadow-aa are not allowed in the files below, so a later edit cannot slide back.
// S254 (slices 5–6+): the destination, tour, destinations-index, legal, not-found and error pages (the trips and
// sign-in pages were retired by AA-1115).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const FILES = [
  "app/page.tsx",
  "app/destinations/page.tsx",
  "app/destinations/[country]/page.tsx",
  "app/not-found.tsx",
  "app/tours/[slug]/page.tsx",
  "components/site/TourDetailView.tsx",
  "components/site/TourBody.tsx",
  "components/site/AgencyTourView.tsx",
  "components/site/PreviewBanner.tsx",
  "app/preview/tours/[token]/not-found.tsx",
  "components/site/LegalPage.tsx",
  "components/site/PageHero.tsx",
  "components/site/PageIntro.tsx",
  "components/site/StaticMap.tsx",
  "ui/RouteError.tsx",
  "ui/States.tsx",
  "components/site/CtaBand.tsx",
  "components/site/DestinationTile.tsx",
  "components/site/HeaderScrollState.tsx",
  "components/site/HomeHero.tsx",
  "components/site/HomeHeroPicture.tsx",
  "components/site/LcpImage.tsx",
  "components/site/NearViewImage.tsx",
  "components/site/HomeSearch.tsx",
  "components/site/MobileMenu.tsx",
  "components/site/NoPhotoTile.tsx",
  "components/site/PhotoRibbon.tsx",
  "components/site/RevealObserver.tsx",
  "components/site/RibbonControl.tsx",
  "components/site/SectionTitle.tsx",
  "components/site/CountryTourList.tsx",
  "components/site/SiteFooter.tsx",
  "components/site/SiteHeader.tsx",
  "components/site/TourCard.tsx",
  "components/site/TourCarousel.tsx",
  "components/site/TrustStrip.tsx",
  "components/site/WaysIn.tsx",
  // S254 round 10: the footer "Reduce motion" toggle and the timeline "Expand all".
  "components/site/MotionToggle.tsx",
  "components/site/DayToggleAll.tsx",
];

const BANNED: [string, RegExp][] = [
  ["raw font size (use text-display|h1|h3|lead|body|small|caption|kicker|script)", /\btext-\[\d+(?:\.\d+)?(?:px|rem)\]/g],
  ["raw hex colour (use a k-* token)", /#[0-9a-fA-F]{3,8}\b/g],
  ["raw duration (use duration-instant|fast|base|slow|reveal)", /\bduration-(?:\d+|\[[^\]]+\])/g],
  ["raw easing (use ease-std|out|in)", /\bease-(?:linear|in-out|\[[^\]]+\])/g],
  ["raw rgba() (use a token)", /rgba?\(/g],
  ["old radius / shadow (use rounded-card|tile|panel|pill, shadow-e1|e2|e3)", /\b(?:rounded-2xl|shadow-aa(?:-sm)?)\b/g],
  ["Tailwind palette colour (use a k-* token)", /\b(?:bg|text|border)-(?:gray|slate|zinc|neutral|stone|black)-?\d*\b/g],
];

test("customer pages use the AA-995 token scales, not raw values", () => {
  const hits: string[] = [];
  for (const f of FILES) {
    const src = readFileSync(new URL(`../${f}`, import.meta.url), "utf8")
      // comments may name what is banned
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .replace(/(^|[^:])\/\/.*$/gm, "$1");
    for (const [why, re] of BANNED) for (const m of src.matchAll(re)) hits.push(`${f}: ${m[0]} — ${why}`);
  }
  assert.deepEqual(hits, []);
});

// AA-1201: the kit core moved to one radius table (md 8, lg 12, xl 16, 2xl 24); the customer pages keep their AA-995
// radii (tile 12, card 16, panel 24) through TripPlanner's own --tp-radius-* until the card change ships with shots.
test("rounded-tile / card / panel read the pinned --tp-radius-* values (12 / 16 / 24 px)", () => {
  const css = readFileSync(new URL("../ui/tokens.css", import.meta.url), "utf8");
  const cfg = readFileSync(new URL("../tailwind.config.ts", import.meta.url), "utf8");
  for (const [name, px] of [["tile", 12], ["card", 16], ["panel", 24]] as const) {
    assert.match(css, new RegExp(`--tp-radius-${name}:\\s*${px}px;`), `--tp-radius-${name} is ${px}px`);
    assert.match(cfg, new RegExp(`${name}: "var\\(--tp-radius-${name}\\)"`), `rounded-${name} reads --tp-radius-${name}`);
  }
  assert.match(cfg, /chip: "var\(--aa-radius-sm\)"/, "chip stays on the kit's sm (6 px, unchanged)");
});

// AA-1391 (visual refresh v2, direction A+): the cards and panels of the customer pages and the planner sit on the kit
// elevation levels (ui/core/tokens.css --aa-elev-1/2/3), not the legacy --aa-shadow-* values or raw rgba() shadows.
test("shadow-e1|e2|e3 and the planner's shadow-aa|aa-sm read the kit elevation levels", () => {
  const cfg = readFileSync(new URL("../tailwind.config.ts", import.meta.url), "utf8");
  const block = cfg.slice(cfg.indexOf("boxShadow: {"), cfg.indexOf("}", cfg.indexOf("boxShadow: {")));
  for (const [name, level] of [["e1", 1], ["e2", 2], ["e3", 3], ['"aa-sm"', 1], ["aa", 2]] as const) {
    assert.match(block, new RegExp(`\\n\\s*${name}: "var\\(--aa-elev-${level}\\)"`), `shadow-${name} is --aa-elev-${level}`);
  }
  assert.doesNotMatch(block, /rgba?\(|--aa-shadow-/, "no raw or legacy shadow value in the Tailwind scale");
  const kit = readFileSync(new URL("../ui/core/tokens.css", import.meta.url), "utf8");
  for (const level of [1, 2, 3]) assert.match(kit, new RegExp(`--aa-elev-${level}:`), `the kit defines --aa-elev-${level}`);
  const css = readFileSync(new URL("../app/globals.css", import.meta.url), "utf8");
  assert.match(css, /\.tp-lift:hover \{\s*box-shadow: var\(--aa-elev-2\)/, "a hovered card lifts to level 2");
});
