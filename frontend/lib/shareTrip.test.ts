// AA-1041 (R7 slice 1, item 6) — the share link and the calendar file (lib/shareTrip.ts).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, statSync } from "node:fs";
import {
  decodeShare, encodeShare, mapPoints, parseStartDate, plannerHref, sharePath, shareUrl, tripIcs, tripTitle, MAX_SHARED_STOPS,
} from "./shareTrip.ts";
import { SHARED_TRIP_IMAGE, sharedTripMetadata, sharedTripWording } from "./brand.ts";
import { parseIntent } from "./planIntent.ts";

const A = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";
const B = "1b2c3d4e-5f6a-4b7c-9d8e-0f1a2b3c4d5e";

test("encode / decode round trip keeps the order and the added days", () => {
  const frag = encodeShare([{ component_id: B }, { component_id: A.toUpperCase() }], [
    { kind: "extra_night", after_component_id: A },
    { kind: "free_day", after_component_id: null },
    { kind: "extend_end", after_component_id: null },
    { kind: "extra_night", after_component_id: "not-in-the-trip" },
  ]);
  assert.match(frag, /^v=1&s=/);
  assert.deepEqual(decodeShare(frag), {
    ids: [B, A],
    added: [{ kind: "extra_night", afterIndex: 1 }, { kind: "free_day", afterIndex: null },
      { kind: "extend_end", afterIndex: null }],
  });
  assert.deepEqual(decodeShare(`#${frag}`).ids, [B, A]);
});

test("a link carries ids only: text, bad ids, other versions and out-of-range nights are dropped", () => {
  assert.deepEqual(decodeShare("v=1&s=hello.<b>x</b>." + A + "&d=n5,zz,f"), {
    ids: [A], added: [{ kind: "free_day", afterIndex: null }],
  });
  assert.deepEqual(decodeShare("v=2&s=" + A), { ids: [], added: [] });
  assert.deepEqual(decodeShare(""), { ids: [], added: [] });
  assert.deepEqual(decodeShare(`v=1&s=${A}.${A}`).ids, [A]);
});

test("at most 50 stops", () => {
  const ids = Array.from({ length: 60 }, (_, i) => `${String(i).padStart(8, "0")}-0000-4000-8000-000000000000`);
  assert.equal(decodeShare(`v=1&s=${ids.join(".")}`).ids.length, MAX_SHARED_STOPS);
  assert.equal(decodeShare(encodeShare(ids.map((component_id) => ({ component_id })))).ids.length, MAX_SHARED_STOPS);
});

test("the share path follows the planner's tenant", () => {
  assert.equal(sharePath(null), "/plan/shared");
  assert.equal(sharePath("dravin-travel"), "/dravin-travel/plan/shared");
  assert.equal(shareUrl("https://tp.example/", "dravin-travel", "v=1&s="), "https://tp.example/dravin-travel/plan/shared#v=1&s=");
});

test("parseStartDate takes an <input type=date> value only", () => {
  assert.equal(parseStartDate("2027-03-14")?.toISOString(), "2027-03-14T00:00:00.000Z");
  assert.equal(parseStartDate("14/03/2027"), null);
  assert.equal(parseStartDate(""), null);
});

test("tripIcs: one all-day event per day, escaped, CRLF, folded", () => {
  const ics = tripIcs(
    [{ day: 1, title: "Dravin, market; walk", description: "Line one\nline two" },
      { day: 2, title: "A".repeat(100) }],
    parseStartDate("2027-12-31")!,
    "My trip",
    new Date("2027-01-02T03:04:05.678Z"),
  );
  const lines = ics.split("\r\n");
  assert.equal(lines[0], "BEGIN:VCALENDAR");
  assert.ok(ics.endsWith("END:VCALENDAR\r\n"));
  assert.ok(lines.includes("DTSTART;VALUE=DATE:20271231"));
  assert.ok(lines.includes("DTEND;VALUE=DATE:20280101"));
  assert.ok(lines.includes("DTSTART;VALUE=DATE:20280101"));       // day 2 crosses the year
  assert.ok(lines.includes("SUMMARY:Day 1: Dravin\\, market\\; walk"));
  assert.ok(lines.includes("DESCRIPTION:Line one\\nline two"));
  assert.ok(lines.includes("DTSTAMP:20270102T030405Z"));
  assert.ok(lines.every((l) => l.length <= 75), "folded at 75 octets");
  assert.equal(lines.filter((l) => l === "BEGIN:VEVENT").length, 2);
});

// --- AA-1347: the page's name, map, way on and link preview -------------------------------------------------------

test("AA-1347 the trip is named from its days and countries", () => {
  assert.equal(tripTitle(9, ["Laos", "Laos", "Vietnam", null]), "9 days in Laos and Vietnam");
  assert.equal(tripTitle(1, ["Laos"]), "1 day in Laos");
  assert.equal(tripTitle(12, ["Laos", "Vietnam", "Nepal"]), "12 days in Laos, Vietnam and Nepal");
  assert.equal(tripTitle(20, ["Laos", "Vietnam", "Nepal", "Bhutan", "Japan"]), "20 days in Laos, Vietnam and 3 more countries");
  assert.equal(tripTitle(4, [null, undefined, " "]), "4-day trip");
  assert.equal(tripTitle(0, []), "Trip plan");
});

test("AA-1347 the map has one pin per place in trip order; a stop without a point is left out", () => {
  const stop = (name: string, lat: number | null | undefined, lng: number | null | undefined, extra = {}) =>
    ({ name: `Walk in ${name}`, destination_name: name, lat, lng, precision: "point", located_by: "geoapify", ...extra });
  const points = mapPoints([stop("Pell", 18, 102), stop("Pell", 18, 102), stop("Hidden", null, null), stop("Older answer", undefined, undefined),
    stop("Miren", 17, 103, { precision: "area" }), stop("Pell", 18, 102)]);
  assert.deepEqual(points.map((p) => p.name), ["Pell", "Miren", "Pell"]);
  assert.equal(points[1].precision, "area");
  assert.equal(points[0].located_by, "geoapify");
});

test("AA-1347 the next step opens the planner with the served stops and the added days only", () => {
  const C = "2c3d4e5f-6a7b-4c8d-8e9f-1a2b3c4d5e6f";
  const shared = decodeShare(`v=1&s=${A}.${B}.${C}&d=n1,n2,f`);
  const href = plannerHref("/quillmere/plan", shared, (id) => id !== B);
  const [page, fragment] = href.split("#");
  assert.equal(page, "/quillmere/plan?shared=1");
  assert.deepEqual(decodeShare(fragment), {
    ids: [A, C], added: [{ kind: "extra_night", afterIndex: 1 }, { kind: "free_day", afterIndex: null }],
  });
  assert.equal(parseIntent({ shared: "1" }).shared, true);
  assert.equal(parseIntent({ shared: "yes" }).shared, false);
});

test("AA-1347 the link preview names the planner, holds nothing of a trip, and the page stays noindex", () => {
  const aa = sharedTripMetadata(null, undefined);
  const agency = sharedTripMetadata({ name: "Quillmere Voyages", locale: "vi" }, undefined);
  assert.equal(aa.openGraph.title, "Shared trip plan · Adventure Asia");
  assert.equal(agency.openGraph.title, "Shared trip plan · Quillmere Voyages");
  assert.equal(agency.openGraph.siteName, "Quillmere Voyages");
  assert.equal((agency.openGraph as { locale?: string }).locale, "vi_VN");
  assert.doesNotMatch(JSON.stringify(agency), /adventure ?asia/i);
  for (const m of [aa, agency]) {
    assert.deepEqual(m.robots, { index: false, follow: false });
    assert.deepEqual(m.openGraph.images, [SHARED_TRIP_IMAGE]);
    // Fixed words only: no id, e-mail, price or token could be in it (the function is given the agency, never a trip).
    assert.doesNotMatch(JSON.stringify(m), /@|\$|USD|token|[0-9a-f]{8}-/i);
  }
  assert.ok(statSync(new URL(`../public${SHARED_TRIP_IMAGE.url}`, import.meta.url)).size < 300 * 1024);
});

test("AA-1347 the wording is the served setting, with the agency's name filled in and the fallback per line", () => {
  const served = { agency_action: "Ask {agency}, {agency} replies {stops}", agency_note: " ", own_action: "Pass it on", agency_preview_title: "Trip · {agency}" };
  const agency = sharedTripWording(served, "Quill $& Voyages");
  assert.equal(agency.action, "Ask Quill $& Voyages, Quill $& Voyages replies {stops}", "only {agency} is filled in");
  assert.equal(agency.note, "Opens this trip in the planner, where you send it to Quill $& Voyages with your contact details.");
  assert.equal(sharedTripWording(served, null).action, "Pass it on");
  assert.equal(sharedTripWording("broken", null).action, "Send to your agency");
  assert.equal(sharedTripMetadata({ name: "Quillmere Voyages", locale: "en" }, served).openGraph.title, "Trip · Quillmere Voyages");
});

test("AA-1347 both routes take the preview from brand.ts, and the page offers one next step", () => {
  const read = (p: string) => readFileSync(new URL(p, import.meta.url), "utf8");
  assert.match(read("../app/plan/shared/page.tsx"), /sharedTripMetadata\(null, \(await getPlannerSettings\(\)\)\.sharedTrip\)/);
  assert.match(read("../app/[tenant]/plan/shared/page.tsx"), /sharedTripMetadata\(agencyOf\(site\), served\)/);
  const view = read("../components/SharedTripView.tsx");
  assert.equal(view.match(/<NextStep /g)?.length, 1);
  assert.equal(view.match(/size="lg"/g)?.length, 1, "one primary action; print and calendar are small tools");
});
