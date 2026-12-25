// AA-1343 — what an agency's planner opens on (lib/agencyStart.ts), and the wiring of its start page. Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { agencyOpening, mapAsked, opensATrip } from "./agencyStart.ts";
import type { TourCard, TourList } from "./catalogTypes.ts";

const src = (f: string) => readFileSync(new URL(`../${f}`, import.meta.url), "utf8");
const TOUR = { tour_id: "t1", source_id: "s1", slug: "fern-walk", title: "Invented fern walk", country: "Laos" } as TourCard;
const list = (over: Partial<TourList> = {}): TourList => ({
  total: 1, limit: 24, offset: 0, tours: [TOUR], source: "tenant", countries: ["Laos"], ...over,
});

test("the bare address opens on the agency and its tours", () => {
  const l = list();
  assert.deepEqual(agencyOpening({}, l, false).start, { list: l, missingCountry: null });
});

test("a tour, a shared trip or a request opens the planner as before", () => {
  for (const intent of [{ tourId: "x" }, { sourceId: "x" }, { shared: true }, { ask: true }]) {
    assert.equal(opensATrip(intent), true);
    assert.deepEqual(agencyOpening({ ...intent, country: "Norland" }, list(), false), {
      start: null, intent: { ...intent, country: "Norland" },
    });
  }
  for (const intent of [{ days: 7 }, { travellers: 2 }]) assert.equal(agencyOpening(intent, list(), false).start, null);
  assert.equal(agencyOpening({}, list(), true).start, null, "?view=map");
});

test("a link to a country the agency sells opens the planner there, whatever its case", () => {
  assert.deepEqual(agencyOpening({ country: "laos" }, list(), false), { start: null, intent: { country: "Laos" } });
});

test("a link to a country the agency does not sell opens on its tours and says so", () => {
  const l = list();
  const o = agencyOpening({ country: "Norland" }, l, true);
  assert.deepEqual(o.start, { list: l, missingCountry: "Norland" });
  assert.equal(o.intent.country, undefined, "the planner behind it is not narrowed to an empty country");
});

test("an agency with no tour always opens on its start page, never on an empty map", () => {
  const none = list({ total: 0, tours: [], countries: [] });
  for (const [intent, map] of [[{}, false], [{}, true], [{ country: "Laos" }, false]] as const) {
    assert.deepEqual(agencyOpening(intent, none, map).start, { list: none, missingCountry: null });
  }
});

test("tours that could not be read: a retry on the bare address, the planner for a country link", () => {
  assert.deepEqual(agencyOpening({}, null, false).start, { list: null, missingCountry: null });
  assert.equal(agencyOpening({ country: "Laos" }, null, false).start, null);
  // an older browse answer names no countries: the country is kept, as before
  assert.deepEqual(agencyOpening({ country: "Norland" }, list({ countries: undefined }), false), {
    start: null, intent: { country: "Norland" },
  });
});

test("?view=map only", () => {
  assert.equal(mapAsked("map"), true);
  for (const v of [undefined, "", "list", ["map"]]) assert.equal(mapAsked(v), false);
});

test("only an agency's planner has a start page: not the bare /plan, not the AA-hosted tenant", () => {
  assert.doesNotMatch(src("app/plan/page.tsx"), /start=/);
  assert.match(src("app/[tenant]/plan/page.tsx"), /!isAgencyPlanner\(site\.slug\) \|\| opensATrip\(intent\)\) return \{ start: null, intent \}/);
  const app = src("app/plan/PlannerApp.tsx");
  assert.match(app, /<StartOrPlanner start=\{start\} agencySlug=\{brandSlug\}/);
  assert.match(app, /useState<"start" \| "planner">\(start && agencySlug \? "start" : "planner"\)/);
});

test("the map's reads name the page's agency", () => {
  const api = src("lib/api.ts");
  for (const read of [/mapParams\(\{ resource: "tiles", tile_id: tileId \}, filters\)/, /mapParams\(\{ resource: "by-country", country \}\)/,
    /\$\{SEARCH_PATH\}\?\$\{mapParams\(\{ q, lang \}, filters\)\}/]) assert.match(api, read);
  assert.match(api, /return withTenant\(p, plannerTenant\(\)\)/);
});
