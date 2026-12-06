// AA-1342 (S300 UI audit T4): a country page lists every tour, filters by length / activity / month, sorts and pages.
// Invented tours only.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import type { CountryTourEntry, TourCard } from "./catalogTypes.ts";
import {
  NO_FILTERS,
  TOURS_PER_PAGE,
  filterOptions,
  filterTours,
  hasFacets,
  listTours,
  pageCount,
  pageOf,
  showingText,
  sortTours,
} from "./countryTours.ts";

function card(i: number, days: number | null, extra: Partial<CountryTourEntry> = {}): CountryTourEntry {
  return {
    source_id: `src-${i}`, tour_id: `tour-${i}`, slug: `invented-tour-${i}`, title: `Invented Ridge Walk ${String(i).padStart(2, "0")}`,
    subtitle: null, summary: "A long invented summary ".repeat(20), country: "Veloria", country_slug: "veloria",
    duration_days: days, duration_raw: days ? `${days} days` : null, best_time_to_go: null,
    highlights: ["Invented view", "Invented lake"], cover_url: null, cover_url_small: null, cover_source: null,
    cover_place: null, photo_count: 0, lifecycle_stage: "active", published_at: null, updated_at: "2026-11-01T00:00:00Z",
    activity_types: [], months: null, ...extra,
  };
}

// 30 invented tours: lengths 3..32 days; every third one trekking; even ones name Oct-Mar, every fifth names no month.
const TOURS = Array.from({ length: 30 }, (_, i) =>
  card(i, i + 3, {
    activity_types: i % 3 === 0 ? ["trekking", "culinary"] : ["cultural_heritage"],
    months: i % 5 === 0 ? null : i % 2 === 0 ? [1, 2, 3, 10, 11, 12] : [4, 5, 6, 7, 8, 9],
  }),
);

test("every tour of the country is listed, trimmed for the browser, in the featured order", () => {
  const list = listTours({ tours: TOURS.slice(0, 12), tour_list: TOURS });
  assert.equal(list.length, 30, "the full list, not the featured first page");
  assert.deepEqual(list.map((t) => t.rank), [...Array(30).keys()]);
  assert.ok((list[0].summary ?? "").length <= 160);
  assert.deepEqual(list[0].highlights, ["", ""], "the card shows the count only");
  assert.equal(hasFacets({ tour_list: TOURS }), true);
  // An older Lambda without tour_list: the featured page, no facets (the page shows no chips).
  const plain: TourCard[] = TOURS.slice(0, 12).map(({ activity_types: _a, months: _m, ...rest }) => rest);
  const old = listTours({ tours: plain });
  assert.equal(old.length, 12);
  assert.deepEqual(old[0].activity_types, []);
  assert.equal(hasFacets({}), false);
});

test("length, activity and month filter; a tour that names no month stays under every month", () => {
  const list = listTours({ tours: [], tour_list: TOURS });
  assert.equal(filterTours(list, { ...NO_FILTERS, length: "week" }).length, 5); // 3..7 days
  assert.equal(filterTours(list, { ...NO_FILTERS, length: "fortnight" }).length, 7); // 8..14
  assert.equal(filterTours(list, { ...NO_FILTERS, length: "long" }).length, 18); // 15..32
  assert.equal(filterTours(list, { ...NO_FILTERS, activity: "trekking" }).length, 10);
  const jan = filterTours(list, { ...NO_FILTERS, month: 1 });
  assert.ok(jan.every((t) => t.months === null || t.months.includes(1)));
  assert.equal(jan.length, 18, "12 even tours naming January + 6 naming no month");
  const both = filterTours(list, { ...NO_FILTERS, activity: "trekking", length: "long" });
  assert.ok(both.every((t) => (t.duration_days ?? 0) >= 15 && t.activity_types.includes("trekking")));
});

test("sorts keep the featured order on ties and put unknown lengths last", () => {
  const list = listTours({ tours: [], tour_list: [card(1, 10), card(2, null), card(3, 4), card(4, 10)] });
  assert.deepEqual(sortTours(list, "duration_asc").map((t) => t.source_id), ["src-3", "src-1", "src-4", "src-2"]);
  assert.deepEqual(sortTours(list, "duration_desc").map((t) => t.source_id), ["src-1", "src-4", "src-3", "src-2"]);
  assert.deepEqual(sortTours(list, "title").map((t) => t.source_id), ["src-1", "src-2", "src-3", "src-4"]);
  assert.deepEqual(sortTours([...list].reverse(), "featured").map((t) => t.source_id), ["src-1", "src-2", "src-3", "src-4"]);
});

test("paging shows every tour, 12 per page", () => {
  const list = listTours({ tours: [], tour_list: TOURS });
  assert.equal(TOURS_PER_PAGE, 12);
  assert.equal(pageCount(30), 3);
  assert.equal(pageCount(0), 1);
  const seen = [1, 2, 3].flatMap((p) => pageOf(list, p).map((t) => t.source_id));
  assert.equal(new Set(seen).size, 30, "the pages together hold every tour once");
  assert.equal(pageOf(list, 9).length, 6, "a page past the end is the last page");
  assert.equal(showingText(30, 2), "Showing 13 to 24 of 30 tours");
  assert.equal(showingText(1, 1), "Showing 1 to 1 of 1 tour");
  assert.equal(showingText(0, 1), "No tours match these filters.");
});

test("filter options keep only what matches a tour, activities most common first", () => {
  const { lengths, activities } = filterOptions(listTours({ tours: [], tour_list: TOURS }));
  assert.deepEqual(lengths.map((l) => [l.key, l.count]), [["week", 5], ["fortnight", 7], ["long", 18]]);
  assert.deepEqual(activities.map((a) => [a.key, a.count]), [["cultural_heritage", 20], ["culinary", 10], ["trekking", 10]]);
  assert.deepEqual(filterOptions(listTours({ tours: [], tour_list: [card(1, 20)] })).lengths.map((l) => l.key), ["long"]);
});

// S306 review: the bands are an input (a merchandising choice, an admin setting later), LENGTH_BANDS only the default.
test("other length bands regroup the same tours", () => {
  const bands = [
    { key: "short", label: "Up to 5 days", min: 1, max: 5 },
    { key: "mid", label: "6 to 10 days", min: 6, max: 10 },
    { key: "longer", label: "11 days or more", min: 11, max: null },
  ];
  const list = listTours({ tours: [], tour_list: [card(1, 4), card(2, 6), card(3, 10), card(4, 11), card(5, 30)] });
  assert.deepEqual(filterOptions(list, bands).lengths.map((l) => [l.key, l.label, l.count]),
    [["short", "Up to 5 days", 1], ["mid", "6 to 10 days", 2], ["longer", "11 days or more", 2]]);
  assert.equal(filterTours(list, { ...NO_FILTERS, length: "mid" }, bands).length, 2);
  assert.equal(filterTours(list, { ...NO_FILTERS, length: "week" }, bands).length, 0, "a key the bands lack keeps nothing");
  const comp = readFileSync(new URL("../components/site/CountryTourList.tsx", import.meta.url), "utf8");
  assert.match(comp, /filterOptions\(all, lengthBands\)/);
  assert.match(comp, /filterTours\(all, filters, lengthBands\)/);
});

test("the country page renders the full list component, not the 12-card carousel", () => {
  const page = readFileSync(new URL("../app/destinations/[country]/page.tsx", import.meta.url), "utf8");
  assert.match(page, /<CountryTourList country=\{d\.country\} cards=\{tourCards\} facets=\{hasFacets\(d\)\}/);
  assert.doesNotMatch(page, /TourCarousel|Showing \$\{d\.tours\.length\} of/);
  const list = readFileSync(new URL("../components/site/CountryTourList.tsx", import.meta.url), "utf8");
  assert.match(list, /aria-pressed=\{filters\.length === b\.key\}/);
  assert.match(list, /aria-pressed=\{filters\.activity === a\.key\}/);
  assert.match(list, /role="status" aria-live="polite"/);
  assert.match(list, /aria-current=\{p === current \? "page" : undefined\}/);
});
