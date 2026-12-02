// AA-1223: the planner's trip-length range (lib/dayRange.ts) and the planner link parser. Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  DEFAULT_DAY_RANGE, checkDays, clampDays, dayRangeFrom, daysFromQuery, linkDays, rangeHint,
} from "./dayRange.ts";
import { parseIntent } from "./planIntent.ts";

const read = (p: string) => readFileSync(new URL(p, import.meta.url), "utf8");

test("the range comes from the planner settings answer, the default for anything unusable", () => {
  assert.deepEqual(dayRangeFrom({ days_min: 3, days_max: 45 }), { min: 3, max: 45 });
  for (const bad of [null, undefined, {}, { days_min: 2 }, { days_min: "2", days_max: "30" }, { days_min: 2.5, days_max: 30 },
    { days_min: 30, days_max: 2 }, { days_min: 0, days_max: 30 }, { days_min: 2, days_max: 500 }]) {
    assert.deepEqual(dayRangeFrom(bad), DEFAULT_DAY_RANGE, JSON.stringify(bad));
  }
});

test("the default equals the CIS seed and the browse Lambda's code default (2-30)", () => {
  assert.deepEqual(DEFAULT_DAY_RANGE, { min: 2, max: 30 });
  const config = read("../../backend/config.py");
  assert.match(config, /^PLANNER_DAYS_MIN = 2$/m);
  assert.match(config, /^PLANNER_DAYS_MAX = 30$/m);
});

test("typing 12 gives 12: the value is checked as a whole, never per keystroke", () => {
  const r = DEFAULT_DAY_RANGE;
  assert.deepEqual(checkDays("12", r, 7), { ok: true, days: 12 });
  assert.deepEqual(checkDays("14", r, 7), { ok: true, days: 14 });
  // the intermediate "1" while typing "12" is only a check result; the field keeps the raw text
  assert.deepEqual(checkDays("1", r, 7), { ok: false, days: 2, reason: "low" });
  assert.deepEqual(checkDays("99", r, 7), { ok: false, days: 30, reason: "high" });
  assert.deepEqual(checkDays("", r, 7), { ok: false, days: 7, reason: "empty" });
  assert.deepEqual(checkDays("abc", r, 7), { ok: false, days: 7, reason: "empty" });
  // a range from the settings
  assert.deepEqual(checkDays("40", { min: 3, max: 45 }, 7), { ok: true, days: 40 });
  assert.deepEqual(checkDays("2", { min: 3, max: 45 }, 7), { ok: false, days: 3, reason: "low" });
  assert.equal(rangeHint(r), "Choose 2–30 days");
  assert.equal(clampDays(31.4, r), 30);
});

test("a /plan link's days are brought inside the range, junk is dropped", () => {
  const r = DEFAULT_DAY_RANGE;
  assert.equal(daysFromQuery("12", r), 12);
  assert.equal(daysFromQuery("99", r), 30);
  assert.equal(daysFromQuery("1", r), 2);
  for (const bad of [undefined, "", "1e3", "-4", "7.5", "1234"]) assert.equal(daysFromQuery(bad, r), undefined, String(bad));
  assert.equal(parseIntent({ days: "45" }, { min: 2, max: 45 }).days, 45);
  assert.equal(parseIntent({ days: "45" }).days, 30);
  assert.deepEqual(parseIntent({ days: "12" }).dayRange, DEFAULT_DAY_RANGE);
  assert.equal(linkDays(20), 20);
  assert.equal(linkDays(120), 90);
});

test("no page keeps its own 2-30 constant: the planner, the home search and the tour links use the range", () => {
  for (const f of ["../components/RoutePlanner.tsx", "../components/site/HomeSearch.tsx", "./planIntent.ts",
    "./tenantTours.ts", "../components/site/TourDetailView.tsx"]) {
    const src = read(f);
    assert.doesNotMatch(src, /Math\.min\(30\b|min=\{2\}|max=\{30\}|, 2, 30\b/, f);
  }
  // the planner's days field keeps the raw text while typing (B2-1)
  const planner = read("../components/RoutePlanner.tsx");
  assert.match(planner, /onChange=\{\(e\) => daysField\.setRaw\(e\.target\.value\)\}/);
});
