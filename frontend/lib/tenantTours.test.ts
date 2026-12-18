// AA-1094: the tenant's tour list and tour pages (lib/tenantTours.ts). Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  itineraryDays,
  tenantTourDetail,
  tenantTextMark,
  tenantPlanHref,
  tenantPlanPathFromPath,
  tenantTourPath,
  tenantToursPath,
  tourHref,
} from "./tenantTours.ts";

test("a tenant's list path keeps only the list keys and refuses a reserved or malformed slug", () => {
  const q = new URLSearchParams({ country: "Laos", sort: "duration_asc", limit: "24", tenant: "x", junk: "1" });
  assert.equal(
    tenantToursPath("quillmere-voyages", q),
    "/browse/tenant/quillmere-voyages/tours?country=Laos&sort=duration_asc&limit=24",
  );
  assert.equal(tenantToursPath("quillmere-voyages", new URLSearchParams()), "/browse/tenant/quillmere-voyages/tours");
  for (const bad of ["tours", "plan", "api", "", "../x", "Quillmere", null, undefined]) {
    assert.equal(tenantToursPath(bad, q), null, String(bad));
  }
});

test("a tenant's tour path needs a tenant slug and a tour slug of the browse shape", () => {
  assert.equal(
    tenantTourPath("quillmere-voyages", "invented-ridge-walk-5f1e0c2a"),
    "/browse/tenant/quillmere-voyages/tours/invented-ridge-walk-5f1e0c2a",
  );
  for (const [tenant, tour] of [
    ["quillmere-voyages", "Bad_Slug"],
    ["quillmere-voyages", "a/b"],
    ["quillmere-voyages", ""],
    ["tours", "x-1"],
    [null, "x-1"],
  ] as const) {
    assert.equal(tenantTourPath(tenant, tour), null, `${tenant} ${tour}`);
  }
});

test("a tour of the list opens the tenant's page only for the tenant's own list", () => {
  assert.equal(tourHref("quillmere-voyages", "tenant", "x-1"), "/quillmere-voyages/tours/x-1");
  // the demo tenant's list is the AA catalogue: AA tour pages
  assert.equal(tourHref("aa-tripplanner", "aa", "x-1"), "/tours/x-1");
  // the bare planner (no tenant) and an older BFF answer without `source`
  assert.equal(tourHref(null, undefined, "x-1"), "/tours/x-1");
  assert.equal(tourHref("quillmere-voyages", undefined, "x-1"), "/tours/x-1");
  assert.equal(tourHref("tours", "tenant", "x-1"), "/tours/x-1");
});

test("plan this trip stays on the tenant's planner", () => {
  const href = tenantPlanHref("quillmere-voyages", {
    tour_id: "770a38dd-4e7b-4b55-9ded-0e9ced757301",
    source_id: "5f1e0c2a-7d3b-4c9e-8a61-2b4d6f8e0a13",
    country: "Laos",
    duration_days: 45,
  });
  assert.ok(href.startsWith("/quillmere-voyages/plan?"));
  const q = new URLSearchParams(href.split("?")[1]);
  assert.equal(q.get("tour"), "770a38dd-4e7b-4b55-9ded-0e9ced757301");
  assert.equal(q.get("source"), "5f1e0c2a-7d3b-4c9e-8a61-2b4d6f8e0a13");
  assert.equal(q.get("days"), "45");   // AA-1223: the tour's own length; the planner brings it inside its range
  assert.equal(q.get("ask"), null);
  // AA-1130: the top card's "Send to <agency>" (AA-1439; was "Ask <agency>") opens the trip view once the route is pinned
  const ask = new URLSearchParams(
    tenantPlanHref("quillmere-voyages", { tour_id: "t", source_id: "s", country: null, duration_days: null }, true)
      .split("?")[1],
  );
  assert.equal(ask.get("ask"), "1");
});

// AA-1344 (S300 UI audit C5): the agency's own "Day N" blocks become the timeline's days; any other text stays one block.
test("an itinerary written as Day N blocks becomes days; other text is not split", () => {
  const days = itineraryDays("Two invented weeks.\nDay 1 — Arrive in Pellmar\nRest.\n\nDay 2: Lake Orvin walk\nUp the ridge.\nDay 3\nHome.");
  assert.deepEqual(days.map((d) => [d.day_number, d.title]), [[1, "Arrive in Pellmar"], [2, "Lake Orvin walk"], [3, "Day 3"]]);
  assert.equal(days[0].body, "Two invented weeks.\n\nRest.");
  assert.equal(days[1].body, "Up the ridge.");
  assert.deepEqual(itineraryDays("We start in Pellmar and walk for a week."), []);
  assert.deepEqual(itineraryDays("Day 1 — Only one marker\nText."), [], "one marker is not a timeline");
  assert.deepEqual(itineraryDays("Day 2 — Out\nx\nDay 1 — of order\ny"), [], "markers out of order are not split");
  assert.deepEqual(itineraryDays("The day 1 rule\nDaylight walks"), []);
  assert.deepEqual(itineraryDays(null), []);
});

// Review S306: the agency writes this text and the page renders it on the server, so the day split must stay linear on
// a long line with a character "." does not match (a lone \r, U+2028, U+2029); the old one-regex form took seconds.
test("a long line with a lone carriage return or a line separator splits fast and on that break", () => {
  for (const brk of ["\r", "\u2028", "\u2029"]) {
    const line = `Day 1${" ".repeat(10_000)}a${brk}b`;
    const started = performance.now();
    itineraryDays(`${line}\nDay 2 — Invented ridge\nx`);
    assert.ok(performance.now() - started < 50, `split took over 50 ms with ${JSON.stringify(brk)}`);
  }
  const days = itineraryDays("Day 1 — Arrive in Pellmar\rRest.\u2028Day 2 — Lake Orvin walk\u2029Up the ridge.");
  assert.deepEqual(days.map((d) => [d.day_number, d.title, d.body]), [[1, "Arrive in Pellmar", "Rest."], [2, "Lake Orvin walk", "Up the ridge."]]);
  assert.deepEqual(itineraryDays("Day 12a odd\nDay 1_x\nDay 1234"), [], "a marker is a whole number of at most three digits");
  assert.deepEqual(itineraryDays("Day 1 -- Two dashes\nDay 2.Dot\nDay 3 ) paren").map((d) => d.title), ["- Two dashes", "Dot", "paren"]);
});

test("the agency tour takes the AA tour page's shape with nothing AA-only", () => {
  const d = tenantTourDetail({
    contract: "catalog.tenant_tour", version: 1, tenant: { slug: "quillmere-voyages", name: "Quillmere Voyages" },
    source_system: "cis", source_id: "s", tour_id: "t", slug: "invented-ridge-veloria-5f1e0c2a", title: "Invented Ridge",
    subtitle: null, summary: "An invented week.", highlights: ["Invented lake"], seo_title: null, seo_meta: null,
    itinerary_text: "Day 1 — A\nx\nDay 2 — B\ny", country: "Veloria", country_slug: "veloria", duration_raw: "2 days",
    duration_days: 2, best_time_to_go: null, cover_url: null, cover_source: null, cover_place: null, photo_count: 1,
    content_hash: "h", photos: [{ photo_id: "p", place_label: null, width: null, height: null, url: "https://photos.invalid/p.png", url_small: null }],
  });
  assert.equal(d.days.length, 2);
  assert.equal(d.from_price, null);
  assert.deepEqual([d.activities, d.inclusions, d.exclusions, d.places], [[], null, null, []]);
  assert.equal(d.photos[0].position, 1);
});

test("the tenant text mark says AI, when, and whether the agency edited it", () => {
  assert.deepEqual(tenantTextMark({ generated_at: "2031-03-04T05:06:00+00:00", human_edited: false }), {
    "data-ai-generated": "true",
    "data-ai-source": "tenant",
    "data-ai-human-edited": "false",
    "data-ai-generated-at": "2031-03-04T05:06:00+00:00",
  });
  assert.deepEqual(tenantTextMark({ generated_at: null, human_edited: true }), {
    "data-ai-generated": "true",
    "data-ai-source": "tenant",
    "data-ai-human-edited": "true",
  });
  assert.equal(tenantTextMark(undefined)["data-ai-generated"], "true");
});

test("AA-1115: an agency page's 404 offers the agency's planner, on our host and on the agency's own domain", () => {
  assert.equal(tenantPlanPathFromPath("/quillmere-voyages/tours/invented-ridge-5f1e0c2a"), "/quillmere-voyages/plan");
  // the agency's own domain shows /tours/{tour} in the address bar; /plan there is the agency's planner
  assert.equal(tenantPlanPathFromPath("/tours/invented-ridge-5f1e0c2a"), "/plan");
  assert.equal(tenantPlanPathFromPath("/quillmere-voyages/plan/shared"), "/quillmere-voyages/plan");
  assert.equal(tenantPlanPathFromPath("/quillmere-voyages/no-such-page/x"), "/quillmere-voyages/plan");
  // the agency's own domain: the unprefixed paths (a reserved first segment is never a slug)
  for (const own of ["/plan/shared", "/privacy", "/terms"]) assert.equal(tenantPlanPathFromPath(own), "/plan", own);
  for (const odd of ["", null, undefined, "/", "/Bad Slug/tours/x"]) assert.equal(tenantPlanPathFromPath(odd), "/plan");
});

// AA-1344 (S300 UI audit C5): the agency tour page is the AA tour page's body (no one-off layout, no invalid <dl>).
test("the agency tour page renders the shared tour body with the agency's card, bar, mark and legal links", () => {
  const read = (rel: string) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
  const page = read("app/[tenant]/tours/[tour]/page.tsx");
  assert.match(page, /<AgencyTourView t=\{tenantTourDetail\(t\)\} agency=\{agency\} \/>/);
  assert.doesNotMatch(page, /<dl className/, "the facts come from the shared body's valid <dl>");
  const view = read("components/site/AgencyTourView.tsx");
  assert.match(view, /<TourBody\b/);
  assert.match(view, /<AgencyFromPrice slug=\{agency\.slug\} sourceId=\{t\.source_id\} agency=\{agency\.name\} onRequest \/>/);
  assert.match(view, /<TripActionsBar plan=\{agency\.planHref\} ask=\{agency\.askHref\} askLabel=\{`Send to \$\{agency\.name\}`\} \/>/);
  assert.match(view, /termsAi=\{agency\.legal\.termsAi\}/);
  // The shared body's facts list holds only dt / dd in each group (axe definition-list / dlitem).
  const body = read("components/site/TourBody.tsx");
  assert.match(body, /<dt className="col-start-2 row-start-1/);
  assert.match(body, /<dd aria-hidden className="col-start-1 row-span-2/);
  assert.match(read("components/site/TourDetailView.tsx"), /<TourBody\b/);
});
