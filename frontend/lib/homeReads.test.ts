// AA-1267 — the home page's browse reads. Each parallel read is a browse Lambda call when the catalog cache refreshes,
// and every extra parallel call can land on a cold instance (the cold share sets the Lambda's p95). The featured row
// is the first tours of the ribbon's read, never a second tour list call. Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const home = readFileSync(new URL("../app/page.tsx", import.meta.url), "utf8");

test("the home page reads the tour list once", () => {
  assert.equal((home.match(/\bgetTours\(/g) ?? []).length, 1);
});

test("the featured row is a slice of the ribbon's read, not a read of its own", () => {
  assert.match(home, /^ {2}const tours = ribbonTours\.slice\(0, FEATURED_TOUR_LIMIT\);$/m);
  const featured = Number(/^const FEATURED_TOUR_LIMIT = (\d+);$/m.exec(home)?.[1]);
  const ribbon = Number(/^const RIBBON_TOUR_LIMIT = (\d+);$/m.exec(home)?.[1]);
  assert.ok(featured > 0 && featured <= ribbon, "the ribbon's read must hold the whole featured row");
});

test("the home page makes three parallel browse reads", () => {
  const block = /await Promise\.all\(\[([\s\S]*?)\]\);/.exec(home)?.[1] ?? "";
  assert.deepEqual(block.match(/\bget[A-Z]\w*\(/g), ["getCountries(", "getTours(", "getDayRange("]);
});
